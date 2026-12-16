"""Adaptador web para los cálculos heredados de vendedores y proveedores."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

from backend.schemas.sellers import SellersAnalyzeRequest, SellersMappingRequest
from backend.services.data_sessions import DataSessionError, access_data_session
from backend.services.related_tables import (
    RelatedConnectionError,
    get_table_columns,
    query_table_for_analysis,
)
from core.vendedores.mapeo import CAMPOS, detectar_mapeo, indicadores_disponibles, validar_mapeo
from core.vendedores.metricas import (
    construir_series_mensuales,
    resolver_columnas_historicas,
    resumir_por_entidad,
)

MAX_SQL_ANALYSIS_ROWS = 5_000
MAX_SQL_COLUMNS = 100
MAX_RANKING_ROWS = 20


def suggest_sellers_mapping(request: SellersMappingRequest) -> dict:
    """Devuelve la detección heredada y el catálogo de campos editables."""
    columns = [str(column) for column in request.columns]
    return {
        "block": request.block,
        "mapping": detectar_mapeo(request.block, columns),
        "fields": [
            {
                "key": key,
                "label": definition.etiqueta,
                "type": definition.tipo,
                "level": definition.nivel,
            }
            for key, definition in CAMPOS[request.block].items()
        ],
    }


def _mapping_for(block: str, columns: list[str], supplied: dict[str, str | None]) -> dict[str, str | None]:
    mapping = {key: None for key in CAMPOS[block]}
    mapping.update(supplied)
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")
    return mapping


def _history_for(columns: list[str], request: SellersAnalyzeRequest) -> tuple[list[str | None], list[str | None]]:
    units = resolver_columnas_historicas(
        columns,
        request.historical_units_m12,
        request.historical_units_m1,
    )
    sales = resolver_columnas_historicas(
        columns,
        request.historical_sales_m12,
        request.historical_sales_m1,
    )
    return units, sales


def _sql_source(
    request: SellersAnalyzeRequest,
    owner_id: str,
) -> tuple[pd.DataFrame, str, bool, dict[str, str | None], list[str], list[str | None], list[str | None]]:
    connection_id = request.connection_id or ""
    table = request.table or ""
    details = get_table_columns(connection_id, owner_id, table, request.schema_name)
    source_columns = [str(column["Columna"]) for column in details["columns"]]
    mapping = _mapping_for(request.block, source_columns, request.mapping)
    history_units, history_sales = _history_for(source_columns, request)

    validation = validar_mapeo(request.block, mapping, source_columns, tipos={
        str(column["Columna"]): str(column["Tipo de dato"])
        for column in details["columns"]
    })
    if validation["faltantes_obligatorios"]:
        raise ValueError("Para habilitar el análisis: " + "; ".join(validation["faltantes_obligatorios"]))

    selected_columns = list(dict.fromkeys(
        [column for column in mapping.values() if column]
        + [column for column in history_units + history_sales if column]
    ))
    if not selected_columns or len(selected_columns) > MAX_SQL_COLUMNS:
        raise ValueError(f"El análisis admite hasta {MAX_SQL_COLUMNS} columnas mapeadas.")
    dataframe, more_rows, source = query_table_for_analysis(
        connection_id,
        owner_id,
        table,
        request.schema_name,
        columns=selected_columns,
        limit=MAX_SQL_ANALYSIS_ROWS,
    )
    return dataframe, source, more_rows, mapping, source_columns, history_units, history_sales


def _number(value: Any) -> int | float | None:
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (np.integer, int)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if not math.isfinite(number):
            return None
        return number
    return value


def _records(dataframe: pd.DataFrame) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for row in dataframe.to_dict(orient="records"):
        records.append({
            str(column): _number(value) if not isinstance(value, str) else value
            for column, value in row.items()
        })
    return records


def _safe_warnings(validation: dict) -> list[str]:
    warnings = [
        f"Tipo no compatible para {item['campo']}: se esperaba {item['esperado']} en «{item['columna']}»."
        for item in validation["tipos_invalidos"]
    ]
    warnings.extend(
        f"La columna «{item['columna']}» está asignada a campos repetidos: {', '.join(item['campos'])}."
        for item in validation["conflictos_columnas"]
    )
    return warnings


def analyze_sellers(request: SellersAnalyzeRequest, owner_id: str, *, filters=None, zone=None, include_share=False) -> dict:
    """Analiza una fuente propia con las reglas originales, sin devolver filas fuente."""
    if request.source_type == "dataset":
        with access_data_session(request.dataset_id or "", owner_id) as session:
            return _analyze_sellers(request, owner_id, session, filters=filters, zone=zone, include_share=include_share)
    return _analyze_sellers(request, owner_id, None, filters=filters, zone=zone, include_share=include_share)


def _analyze_sellers(
    request: SellersAnalyzeRequest,
    owner_id: str,
    session,
    *,
    filters=None,
    zone=None,
    include_share=False,
) -> dict:
    if request.source_type == "dataset":
        dataframe = session.dataframe.copy()
        source = session.filename
        more_rows = False
        source_columns = [str(column) for column in dataframe.columns]
        mapping = _mapping_for(request.block, source_columns, request.mapping)
        history_units, history_sales = _history_for(source_columns, request)
    else:
        dataframe, source, more_rows, mapping, source_columns, history_units, history_sales = _sql_source(
            request,
            owner_id,
        )

    if filters:
        from backend.services.dashboard import filter_dashboard
        dataframe = filter_dashboard(dataframe, filters)
    if dataframe.empty:
        raise ValueError("La fuente no contiene filas para analizar.")

    validation = validar_mapeo(request.block, mapping, source_columns, datos=dataframe)
    if validation["faltantes_obligatorios"]:
        raise ValueError("Para habilitar el análisis: " + "; ".join(validation["faltantes_obligatorios"]))
    if validation["columnas_ausentes"]:
        raise ValueError("Hay campos mapeados a columnas ausentes en la fuente actual.")

    indicators = indicadores_disponibles(request.block, mapping, source_columns)
    warnings = _safe_warnings(validation)
    if more_rows:
        warnings.append(f"La fuente SQL superó el límite de {MAX_SQL_ANALYSIS_ROWS:,} filas; se analizaron las filas consultadas.")

    result: dict[str, Any] = {
        "block": request.block,
        "source_type": request.source_type,
        "source": source,
        "rows": len(dataframe),
        "more_rows_available": more_rows,
        "columns": [str(column) for column in dataframe.columns],
        "mapping": mapping,
        "validation": validation,
        "indicators": indicators,
        "warnings": warnings,
    }

    if request.block == "comercial":
        series = construir_series_mensuales(dataframe, mapping, history_units, history_sales)
        units = pd.to_numeric(series["Unidades"], errors="coerce").dropna()
        sales = pd.to_numeric(series["Ventas netas"], errors="coerce").dropna()
        ranking = resumir_por_entidad(dataframe, mapping, "vendedor", "comercial")
        if zone:
            if zone not in dataframe:
                raise ValueError("Identifica la columna de zona.")
            zones = resumir_por_entidad(dataframe, {**mapping, "zona": zone}, "zona", "comercial")
            result["zones"] = _records(zones.head(MAX_RANKING_ROWS))
        total = ranking["Ventas netas"].sum(min_count=1)
        if include_share and pd.notna(total) and total > 0:
            ranking["Participación (%)"] = (100 * ranking["Ventas netas"] / total).round(2)
        ranking = ranking.head(MAX_RANKING_ROWS)
        result["commercial"] = {
            "metrics": {
                "units_total": _number(units.sum()) if len(units) else None,
                "units_average": _number(units.mean()) if len(units) else None,
                "units_coverage": int(len(units)),
                "sales_total": _number(sales.sum()) if len(sales) else None,
                "sales_average": _number(sales.mean()) if len(sales) else None,
                "sales_coverage": int(len(sales)),
            },
            "monthly": [
                {
                    "month": str(row["Mes"]),
                    "units": _number(row["Unidades"]),
                    "net_sales": _number(row["Ventas netas"]),
                }
                for _, row in series.iterrows()
            ],
            "ranking": _records(ranking),
        }
    else:
        ranking = resumir_por_entidad(dataframe, mapping, "proveedor", "proveedores")
        purchases = pd.to_numeric(ranking["Ventas netas"], errors="coerce").dropna()
        units = pd.to_numeric(ranking["Unidades"], errors="coerce").dropna()
        result["suppliers"] = {
            "metrics": {
                "purchases_total": _number(purchases.sum()) if len(purchases) else None,
                "units_total": _number(units.sum()) if len(units) else None,
                "active_suppliers": int(ranking["Proveedor"].nunique()) if not ranking.empty else 0,
            },
            "ranking": _records(ranking.head(MAX_RANKING_ROWS).rename(columns={"Ventas netas": "Compras"})),
        }

    return result


__all__ = [
    "DataSessionError",
    "MAX_RANKING_ROWS",
    "MAX_SQL_ANALYSIS_ROWS",
    "RelatedConnectionError",
    "analyze_sellers",
    "suggest_sellers_mapping",
]