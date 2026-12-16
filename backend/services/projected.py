"""Adaptación autenticada de Proyectado al motor analítico heredado."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd

from backend.schemas.projected import (
    PROJECTED_MAPPING_ROLES,
    ProjectedCalculateRequest,
    ProjectedSqlInspectRequest,
)
from backend.services.data_sessions import (
    DataSessionError,
    access_data_session,
    create_data_session,
    get_data_session,
    update_data_session_frames,
)
from backend.services.projected_sessions import ProjectedResultError, create_projected_result, get_projected_result
from backend.services.related_tables import (
    RelatedConnectionError,
    get_table_columns,
    query_table_for_analysis,
)
from core.carga import columnas_venta, detectar_mapeo, resolver_columnas_venta
from core.proyectado import calcular_proyectado

MAX_SQL_ANALYSIS_ROWS = 5_000
MAX_SQL_COLUMNS = 100


def _mapping_for(columns: list[str], supplied: dict[str, str | None]) -> dict[str, str | None]:
    mapping = detectar_mapeo(columns)
    mapping.update(supplied)
    for role in PROJECTED_MAPPING_ROLES:
        mapping.setdefault(role, None)
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")
    return mapping


def inspect_projected_sql(request: ProjectedSqlInspectRequest, owner_id: str) -> dict:
    details = get_table_columns(
        request.connection_id,
        owner_id,
        request.table,
        request.schema_name,
    )
    columns = [str(column["Columna"]) for column in details["columns"]]
    return {
        "table": details["table"],
        "schema": details["schema"],
        "columns": columns,
        "mapping": detectar_mapeo(columns),
    }


def validate_projected_source(request: ProjectedCalculateRequest, owner_id: str) -> dict:
    """Valida la fuente y el mapeo sin ejecutar cálculos ni leer las filas SQL."""
    if request.source_type == "dataset":
        session = get_data_session(request.dataset_id or "", owner_id)
        if session.company_id != request.company_id:
            raise ValueError("La fuente pertenece a otro ámbito.")
        columns = [str(column) for column in session.dataframe.columns]
        source = session.filename
        source_rows = len(session.dataframe)
        source_version = session.edit_version
    else:
        from backend.services.related_tables import access_connection
        with access_connection(request.connection_id or "", owner_id) as connection:
            if connection.company_id != request.company_id:
                raise ValueError("La conexión pertenece a otro ámbito.")
        details = get_table_columns(
            request.connection_id or "",
            owner_id,
            request.table or "",
            request.schema_name,
        )
        columns = [str(column["Columna"]) for column in details["columns"]]
        source = details["table"]
        source_rows = None
        source_version = None

    mapping = _mapping_for(columns, request.mapping)
    missing = []
    if not mapping.get("codigo"):
        missing.append({"role": "codigo", "label": "Código del artículo"})
    if not mapping.get("stock"):
        missing.append({"role": "stock", "label": "Stock actual"})
    sales_columns = resolver_columnas_venta(
        columns,
        request.config.ventas_ultimo,
        request.config.ventas_actual,
    )[:request.config.hist]
    if not sales_columns and not mapping.get("venta_prom") and not mapping.get("prediccion"):
        missing.append({"role": "demanda", "label": "Ventas históricas, venta promedio o predicción"})
    invalid_sales_periods = [
        column for column in (request.config.ventas_ultimo, request.config.ventas_actual)
        if column is not None and column not in columns
    ]
    warnings = []
    if invalid_sales_periods:
        warnings.append("Los extremos seleccionados del histórico no pertenecen a la fuente actual.")
    if not columns:
        warnings.append("La fuente no contiene columnas disponibles.")
    if source_rows == 0:
        warnings.append("La fuente no contiene registros para calcular Proyectado.")
    mapped_fields = sum(mapping.get(role) is not None for role in PROJECTED_MAPPING_ROLES)
    return {
        "valid": not missing and not invalid_sales_periods and bool(columns) and source_rows != 0,
        "source": source,
        "source_type": request.source_type,
        "source_rows": source_rows,
        "source_version": source_version,
        "columns": columns,
        "mapping": mapping,
        "mapping_completion": round(mapped_fields * 100 / len(PROJECTED_MAPPING_ROLES)),
        "mapped_fields": mapped_fields,
        "total_fields": len(PROJECTED_MAPPING_ROLES),
        "sales_columns": sales_columns,
        "missing_required": missing,
        "warnings": warnings,
    }


def _sql_source(request: ProjectedCalculateRequest, owner_id: str) -> tuple[pd.DataFrame, str, int, bool, list[str]]:
    connection_id = request.connection_id or ""
    table = request.table or ""
    details = get_table_columns(connection_id, owner_id, table, request.schema_name)
    available_columns = [str(column["Columna"]) for column in details["columns"]]
    mapping = _mapping_for(available_columns, request.mapping)
    if len(available_columns) <= MAX_SQL_COLUMNS:
        selected_columns = available_columns
    else:
        selected_columns = list(dict.fromkeys(
            [column for column in mapping.values() if column is not None]
            + columnas_venta(available_columns)
            + [column for column in (request.config.ventas_ultimo, request.config.ventas_actual) if column]
        ))
        if not selected_columns:
            raise ValueError(
                f"La tabla tiene más de {MAX_SQL_COLUMNS} columnas. Asigna los campos relevantes antes de calcular."
            )
        if len(selected_columns) > MAX_SQL_COLUMNS:
            raise ValueError(f"La consulta admite como máximo {MAX_SQL_COLUMNS} columnas seleccionadas.")

    dataframe, more_rows, source = query_table_for_analysis(
        connection_id,
        owner_id,
        table,
        request.schema_name,
        columns=selected_columns,
        limit=MAX_SQL_ANALYSIS_ROWS,
    )
    warnings = []
    if more_rows:
        warnings.append(f"Se analizaron como máximo {MAX_SQL_ANALYSIS_ROWS:,} filas de la tabla SQL.")
    if len(available_columns) > len(selected_columns):
        warnings.append(
            f"La tabla tiene {len(available_columns)} columnas; el resultado conserva las {len(selected_columns)} columnas relevantes seleccionadas."
        )
    return dataframe, source, len(dataframe), more_rows, warnings


def calculate_projected(request: ProjectedCalculateRequest, owner_id: str) -> dict:
    if request.source_type == "dataset":
        with access_data_session(request.dataset_id or "", owner_id):
            return _calculate_projected(request, owner_id)
    return _calculate_projected(request, owner_id)


def _calculate_projected(request: ProjectedCalculateRequest, owner_id: str) -> dict:
    """Calcula sugeridos con ``core.proyectado`` sin cambiar sus fórmulas heredadas."""
    validation = validate_projected_source(request, owner_id)
    if not validation["valid"]:
        missing = ", ".join(item["label"] for item in validation["missing_required"])
        detail = f"Completa los mapeos obligatorios para calcular Proyectado: {missing}." if missing else (
            validation["warnings"][0] if validation["warnings"] else "La fuente no está preparada para Proyectado."
        )
        raise ValueError(detail)
    warnings: list[str] = []
    if request.source_type == "dataset":
        session = get_data_session(request.dataset_id or "", owner_id)
        dataframe = session.dataframe.copy()
        source = session.filename
        source_rows = len(dataframe)
        source_version = session.edit_version
        more_rows = False
        mapping = _mapping_for([str(column) for column in dataframe.columns], request.mapping)
    else:
        dataframe, source, source_rows, more_rows, warnings = _sql_source(request, owner_id)
        source_version = None
        mapping = _mapping_for([str(column) for column in dataframe.columns], request.mapping)

    for config_field in ("ventas_ultimo", "ventas_actual"):
        selected_column = getattr(request.config, config_field)
        if selected_column is not None and selected_column not in dataframe.columns:
            raise ValueError(f"La columna seleccionada para {config_field} no pertenece a la fuente actual.")

    if dataframe.empty:
        raise ValueError("La fuente no contiene filas para calcular Proyectado.")

    config = request.config.model_dump()
    result = calcular_proyectado(dataframe, mapping, config)
    if result.empty:
        raise ValueError("La fuente no produjo registros para la planificación.")

    summary = projected_summary(result, config)
    result_session = create_projected_result(
        owner_id=owner_id,
        source=source,
        source_rows=source_rows,
        more_rows_available=more_rows,
        dataframe=result,
        company_id=request.company_id,
    )
    result_session.source_dataset = request.dataset_id if request.source_type == "dataset" else None
    result_session.source_version = source_version
    result_session.mapping = mapping
    result_session.config = config
    result_session.calculated_columns = tuple(result.columns)
    return {
        "result_id": result_session.result_id,
        "source": result_session.source,
        "source_type": request.source_type,
        "source_id": request.dataset_id if request.source_type == "dataset" else request.connection_id,
        "source_version": source_version,
        "company_id": request.company_id,
        "calculated_at": datetime.now(timezone.utc).isoformat(),
        "mapping": mapping,
        "config": config,
        "source_rows": source_rows,
        "more_rows_available": more_rows,
        "columns": [str(column) for column in result.columns],
        "summary": summary,
        "warnings": warnings,
    }


def publish_projected_result(result_id: str, owner_id: str, replace_dataset_id: str | None = None, *, refresh=False) -> dict:
    """Expone el resultado ya calculado como fuente temporal, sin recalcular sugerencias."""
    result = get_projected_result(result_id, owner_id)
    filename = "Proyectado_AREX.csv"
    if replace_dataset_id:
        with access_data_session(replace_dataset_id, owner_id) as published:
            if (published.company_id != result.company_id or published.filename != filename
                    or published.projected_id is None or published.edit_history
                    or (refresh and published.projected_id != result_id)):
                raise ProjectedResultError("Solo se puede actualizar una publicación anterior de Proyectado.", 409)
            if published.projected_id != result_id:
                published.charts.clear()
                published.chart_version += 1
            update_data_session_frames(published, result.dataframe, None, None)
            published.filename = filename
            published.edit_version += 1
            published.edit_history.clear()
            published.projected_id = result_id
            dataset_id = published.dataset_id
            dataframe = published.dataframe
            version = published.edit_version
        result.published_dataset_id = dataset_id
    elif result.published_dataset_id:
        try:
            with access_data_session(result.published_dataset_id, owner_id) as published:
                if published.projected_id != result_id or published.company_id != result.company_id:
                    raise ProjectedResultError("La publicación cambió.", 409)
                version = published.edit_version
                dataframe = published.dataframe
                dataset_id = published.dataset_id
        except DataSessionError:
            result.published_dataset_id = None
    if not result.published_dataset_id:
        dataset_id = create_data_session(owner_id, filename, result.dataframe, result.company_id)
        result.published_dataset_id = dataset_id
        with access_data_session(dataset_id, owner_id) as published:
            published.projected_id = result_id
        dataframe = result.dataframe
        version = 0
    return {
        "dataset_id": dataset_id, "version": version,
        "filename": "Proyectado_AREX.csv",
        "rows": len(dataframe),
        "columns": [str(column) for column in dataframe.columns],
        "mapping": detectar_mapeo([str(column) for column in dataframe.columns]),
        "preview": json.loads(dataframe.head(100).to_json(orient="records", date_format="iso", force_ascii=False)),
        "sheets": [],
        "selected_sheet": None,
        "header_row": 1,
        "preview_limit": 100,
    }


__all__ = [
    "DataSessionError",
    "MAX_SQL_ANALYSIS_ROWS",
    "RelatedConnectionError",
    "calculate_projected",
    "inspect_projected_sql",
    "publish_projected_result",
    "validate_projected_source",
]


def projected_summary(result, config):
    suggested = pd.to_numeric(result["Sugerido de compra"], errors="coerce").fillna(0)
    effectiveness = pd.to_numeric(result["Efectividad de ventas (%)"], errors="coerce").fillna(0)
    summary = {
        "items_analyzed": int(len(result)),
        "items_to_buy": int(suggested.gt(0).sum()),
        "suggested_units": int(suggested.sum()),
        "low_effectiveness": int(effectiveness.lt(config["efectividad_min"]).sum()),
        "sales_up": int(result["Tendencia"].eq("A Alza").sum()) if "Tendencia" in result else 0,
        "sales_down": int(result["Tendencia"].eq("Ventas Bajas").sum()) if "Tendencia" in result else 0,
        "out_of_stock": int(pd.to_numeric(result["Stock considerado"], errors="coerce").fillna(0).le(0).sum())
        if "Stock considerado" in result else 0,
    }
    return summary
