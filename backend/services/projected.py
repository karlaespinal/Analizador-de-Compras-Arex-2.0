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
    # El contrato tradicional de Dashboard solo admite los roles comunes de carga.
    # Los campos exclusivos de publicaciones se crean en _explicit_mapping_for.
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")
    return mapping


def _explicit_mapping_for(columns: list[str], supplied: dict[str, str | None]) -> dict[str, str | None]:
    """Published models require an explicit user-confirmed mapping; no guessed role is applied."""
    mapping = {role: None for role in PROJECTED_MAPPING_ROLES}
    mapping.update(supplied)
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la versión publicada seleccionada.")
    assigned = [column for column in mapping.values() if column]
    if len(assigned) != len(set(assigned)):
        raise ValueError("Una columna no puede asignarse a varios campos de Proyectado.")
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


def validate_projected_source(request: ProjectedCalculateRequest, owner_id: str, *, prepared_source=None) -> dict:
    """Valida la fuente y el mapeo sin ejecutar cálculos ni leer las filas SQL."""
    published_model = None
    warnings: list[str] = []
    if request.source_type == "dataset":
        session = get_data_session(request.dataset_id or "", owner_id)
        if session.company_id != request.company_id:
            raise ValueError("La fuente pertenece a otro ámbito.")
        columns = [str(column) for column in session.dataframe.columns]
        source = session.filename
        source_rows = len(session.dataframe)
        source_version = session.edit_version
    elif request.source_type == "published_model":
        if prepared_source is None:
            from backend.services.projected_procurement import prepare_published_frame

            prepared_source = prepare_published_frame(request, owner_id)
        dataframe, source, mapping, published_model, warnings = prepared_source
        columns = [str(column) for column in dataframe.columns]
        source_rows = len(dataframe)
        source_version = request.model_version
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

    if request.source_type != "published_model":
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
    if (not sales_columns and not mapping.get("venta_prom") and not mapping.get("prediccion")
            and not (published_model or {}).get("forecast")):
        missing.append({"role": "demanda", "label": "Ventas históricas, venta promedio o predicción"})
    invalid_sales_periods = [
        column for column in (request.config.ventas_ultimo, request.config.ventas_actual)
        if column is not None and column not in columns
    ]
    if invalid_sales_periods:
        warnings.append("Los extremos seleccionados del histórico no pertenecen a la fuente actual.")
    if not columns:
        warnings.append("La fuente no contiene columnas disponibles.")
    if source_rows == 0:
        warnings.append("La fuente no contiene registros para calcular Proyectado.")
    confirmation_required = any(
        warning.startswith("Se requiere confirmación") or warning.startswith("Falta confirmar")
        for warning in warnings
    )
    if confirmation_required:
        missing.append({"role": "confirmation", "label": "Confirmación explícita de granularidad y valores nulos"})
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
        "model": published_model,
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
    prepared_source = None
    if request.source_type == "published_model":
        from backend.services.projected_procurement import prepare_published_frame

        prepared_source = prepare_published_frame(request, owner_id)
    validation = validate_projected_source(request, owner_id, prepared_source=prepared_source)
    if not validation["valid"]:
        missing = ", ".join(item["label"] for item in validation["missing_required"])
        detail = f"Completa los mapeos obligatorios para calcular Proyectado: {missing}." if missing else (
            validation["warnings"][0] if validation["warnings"] else "La fuente no está preparada para Proyectado."
        )
        raise ValueError(detail)
    warnings: list[str] = list(validation["warnings"])
    provenance = None
    if request.source_type == "dataset":
        session = get_data_session(request.dataset_id or "", owner_id)
        dataframe = session.dataframe.copy()
        source = session.filename
        source_rows = len(dataframe)
        source_version = session.edit_version
        more_rows = False
        mapping = _mapping_for([str(column) for column in dataframe.columns], request.mapping)
    elif request.source_type == "published_model":
        dataframe, source, mapping, provenance, source_warnings = prepared_source
        warnings = list(dict.fromkeys([*warnings, *source_warnings]))
        source_rows = len(dataframe)
        more_rows = False
        source_version = request.model_version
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

    config = request.config.model_dump(mode="json")
    if provenance and provenance.get("forecast") and not request.confirmar_pronostico:
        raise ValueError("Confirma explícitamente la sustitución de demanda por el pronóstico.")
    if provenance and warnings and not request.confirmar_diagnostico:
        raise ValueError("Revisa y confirma las advertencias del diagnóstico.")
    engine_config = {**config, "explicar_abastecimiento": True} if provenance else config
    if provenance and provenance.get("forecast"):
        engine_config["demanda_publicada"] = True
    result = calcular_proyectado(dataframe, mapping, engine_config)
    if provenance:
        result["Sugerido original"] = result["Sugerido de compra"]
        demand = result["Venta promedio mensual"].where(result["Venta promedio mensual"] > 0)
        result["Cobertura actual (meses)"] = result["Stock actual"] / demand
        result["Cobertura proyectada (meses)"] = result["Disponibilidad proyectada"] / demand
        result["Riesgo potencial durante plazo"] = (
            result["Cobertura proyectada (meses)"] * 30 < result["Lead time (días)"]
        ).astype("boolean").where(demand.notna())
        result["Exceso potencial"] = (
            result["Disponibilidad proyectada"] > result["Stock máximo"]
        ).astype("boolean").where(result["Stock máximo"].gt(0))
        if config["moneda"] and config["unidad"] and result["Costo unitario"].gt(0).all():
            result[f"Inversión sugerida ({config['moneda']})"] = result["Costo unitario"] * result["Sugerido de compra"]
    if result.empty:
        raise ValueError("La fuente no produjo registros para la planificación.")

    summary = projected_summary(result, config)
    if provenance:
        summary["suggested_units"] = float(result["Sugerido de compra"].sum())
        summary["concentration"] = {
            key: suggested_groups(result, key)
            for key in ("proveedor", "Marca", "familia") if key in result
        }
    result_session = create_projected_result(
        owner_id=owner_id,
        source=source,
        source_rows=source_rows,
        more_rows_available=more_rows,
        dataframe=result,
        company_id=request.company_id,
    )
    result_session.provenance = provenance
    result_session.source_dataset = request.dataset_id if request.source_type == "dataset" else None
    if request.source_type == "dataset":
        result_session.space_input = (session.provenance or {}).get("space")
        result_session.google_data = bool((session.provenance or {}).get("google_data") or (session.provenance or {}).get("drive"))
    elif provenance:
        result_session.space_input = {"model_id": str(request.model_id), "version": source_version, "source_id": str(request.source_id)}
    result_session.source_version = source_version
    result_session.mapping = mapping
    result_session.config = engine_config
    from core.carga import resolver_columnas_venta
    result_session.input_columns = tuple(dataframe.columns)
    result_session.sales_columns = tuple(resolver_columnas_venta(
        list(dataframe.columns), config.get("ventas_ultimo"), config.get("ventas_actual")
    )[:config["hist"]])
    result_session.calculated_columns = tuple(result.columns)
    return {
        "result_id": result_session.result_id,
        **({"google_data": True} if result_session.google_data else {}),
        "source": result_session.source,
        "source_type": request.source_type,
        "source_id": request.dataset_id if request.source_type == "dataset" else (
            str(request.source_id) if request.source_type == "published_model" else request.connection_id
        ),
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
        "model": {
            "model_id": provenance.get("model_id"),
            "name": provenance.get("model_name"),
            "version": provenance.get("model_version"),
            "snapshot_sha256": provenance.get("snapshot_sha256"),
            "source_revision": provenance.get("source_revision"),
            "source_id": provenance.get("source_id"),
            "source_sha256": provenance.get("artifact_sha256"),
            "read_only_origin": True,
        } if provenance else None,
        "forecast": (provenance or {}).get("forecast"),
        "planning_diagnostics": (provenance or {}).get("planning_diagnostics", {}),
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
            published.provenance = {"google_data":True} if result.google_data else result.provenance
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
                published.provenance = {"google_data":True} if result.google_data else result.provenance
        except DataSessionError:
            result.published_dataset_id = None
    if not result.published_dataset_id:
        dataset_id = create_data_session(owner_id, filename, result.dataframe, result.company_id,
                                         allow_eviction=not result.google_data)
        result.published_dataset_id = dataset_id
        with access_data_session(dataset_id, owner_id) as published:
            published.projected_id = result_id
            published.provenance = {"google_data":True} if result.google_data else result.provenance
        dataframe = result.dataframe
        version = 0
    return {
        "dataset_id": dataset_id, "version": version,
        "filename": "Proyectado_AREX.csv",
        "rows": len(dataframe),
        "columns": [str(column) for column in dataframe.columns],
        "mapping": detectar_mapeo([str(column) for column in dataframe.columns]),
        "provenance": {"google_data": True} if result.google_data else result.provenance,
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


def suggested_groups(result, key):
    totals = result.groupby(key)["Sugerido de compra"].sum().nlargest(10)
    return [{"name": str(name), "units": float(value)} for name, value in totals.items()]


def projected_summary(result, config):
    suggested = pd.to_numeric(result["Sugerido de compra"], errors="coerce").fillna(0)
    effectiveness = pd.to_numeric(result["Efectividad de ventas (%)"], errors="coerce").fillna(0)
    summary = {
        "items_analyzed": int(len(result)),
        "items_to_buy": int(suggested.gt(0).sum()),
        "suggested_units": int(suggested.sum()),
        "final_units": float(result.get("Cantidad ajustada", suggested).fillna(suggested).sum()),
        "low_effectiveness": int(effectiveness.lt(config["efectividad_min"]).sum()),
        "sales_up": int(result["Tendencia"].eq("A Alza").sum()) if "Tendencia" in result else 0,
        "sales_down": int(result["Tendencia"].eq("Ventas Bajas").sum()) if "Tendencia" in result else 0,
        "out_of_stock": int(pd.to_numeric(result["Stock considerado"], errors="coerce").fillna(0).le(0).sum())
        if "Stock considerado" in result else 0,
    }
    return summary
