"""Adaptación del motor comercial heredado para análisis web temporal."""

from __future__ import annotations

import json

import pandas as pd

from backend.schemas.live import LiveAnalysisRequest
from backend.services.data_sessions import DataSessionError, access_data_session, get_data_session
from backend.services.related_tables import (
    RelatedConnectionError,
    query_table_for_analysis,
)
from core.en_vivo import analizar_ventas, detectar_zona_compra, sugerir_campos_venta
from core.carga import detectar_mapeo, normalizar

MAX_SQL_ANALYSIS_ROWS = 5_000
MAX_RESULT_ROWS = 100
MAX_CHART_DAYS = 366


def _records(dataframe: pd.DataFrame) -> list[dict]:
    if dataframe.empty:
        return []
    return json.loads(dataframe.to_json(orient="records", date_format="iso", force_ascii=False))


def _resolve_fields(dataframe: pd.DataFrame, request: LiveAnalysisRequest) -> tuple[str, str, str]:
    supplied = (request.date_column, request.article_column, request.quantity_column)
    fields = supplied if all(supplied) else sugerir_campos_venta(dataframe)
    missing = [field for field in fields if field not in dataframe.columns]
    if missing:
        raise ValueError("No se encontraron las columnas seleccionadas: " + ", ".join(missing))
    if len(set(fields)) != 3:
        raise ValueError("Fecha, artículo y cantidad deben corresponder a columnas distintas.")
    return fields  # type: ignore[return-value]


def _dataset_source(request: LiveAnalysisRequest, owner_id: str) -> tuple[pd.DataFrame, str, int, bool]:
    session = get_data_session(request.dataset_id or "", owner_id)
    dataframe = session.dataframe
    return dataframe, session.filename, len(dataframe), False


def _sql_source(
    request: LiveAnalysisRequest,
    owner_id: str,
) -> tuple[pd.DataFrame, str, int, bool, tuple[str, str, str]]:
    connection_id = request.connection_id or ""
    table = request.table or ""
    schema = request.schema_name

    if all((request.date_column, request.article_column, request.quantity_column)):
        fields = _resolve_fields(pd.DataFrame(columns=[
            request.date_column, request.article_column, request.quantity_column,
        ]), request)
    else:
        sample, _, _ = query_table_for_analysis(
            connection_id,
            owner_id,
            table,
            schema,
            limit=100,
        )
        fields = _resolve_fields(sample, request)

    dataframe, more_rows, source_label = query_table_for_analysis(
        connection_id,
        owner_id,
        table,
        schema,
        columns=list(fields),
        order_column=fields[0],
        limit=MAX_SQL_ANALYSIS_ROWS,
    )
    return dataframe, source_label, len(dataframe), more_rows, fields


def analyze_live(request: LiveAnalysisRequest, owner_id: str) -> dict:
    """Ejecuta los cálculos heredados sobre una carga propia o una lectura SQL acotada."""
    if request.source_type == "dataset":
        with access_data_session(request.dataset_id or "", owner_id) as session:
            if (session.provenance or {}).get("drive"):
                roles = detectar_mapeo(list(session.dataframe.columns))
                date = request.date_column or roles.get("fecha_venta")
                quantity = request.quantity_column or roles.get("unidades_venta")
                article = request.article_column or roles.get("codigo") or roles.get("descripcion")
                if (not all((date, article, quantity)) or "ultima_venta" in normalizar(date)
                        or quantity == roles.get("stock") or normalizar(quantity) in {"stock", "existencias"}):
                    raise ValueError("Drive requiere ventas por operación con fecha, artículo y cantidad vendida. "
                                     "El stock y la fecha de última venta no representan transacciones.")
                request = request.model_copy(update={"date_column": date, "article_column": article,
                                                     "quantity_column": quantity})
            return _analyze_live(request, owner_id)
    return _analyze_live(request, owner_id)


def _analyze_live(request: LiveAnalysisRequest, owner_id: str) -> dict:
    if request.source_type == "dataset":
        dataframe, source, source_rows, more_rows = _dataset_source(request, owner_id)
        fields = _resolve_fields(dataframe, request)
    else:
        dataframe, source, source_rows, more_rows, fields = _sql_source(request, owner_id)

    result = analizar_ventas(
        dataframe,
        fields[0],
        fields[1],
        fields[2],
        umbral_pico=request.umbral_pico,
        ventana_dias=request.ventana_dias,
    )
    zone = detectar_zona_compra(result["datos"], dias_cobertura=request.dias_cobertura)
    daily = (
        result["datos"].assign(fecha=result["datos"]["fecha"].dt.floor("D"))
        .groupby("fecha", as_index=False)["cantidad"]
        .sum()
        .sort_values("fecha")
        .tail(MAX_CHART_DAYS)
        .rename(columns={"fecha": "date", "cantidad": "units"})
    )

    return {
        "source": source,
        "source_type": request.source_type,
        "source_rows": source_rows,
        "more_rows_available": more_rows,
        "columns": [str(column) for column in dataframe.columns],
        "fields": {"date": fields[0], "article": fields[1], "quantity": fields[2]},
        "summary": result["resumen"],
        "daily_series": _records(daily),
        "trends": _records(result["tendencias"].head(MAX_RESULT_ROWS)),
        "low_rotation": _records(result["baja_rotacion"].head(MAX_RESULT_ROWS)),
        "peaks": _records(result["picos"].head(MAX_RESULT_ROWS)),
        "purchase_zone": _records(zone.head(MAX_RESULT_ROWS)),
        "signature": result["firma"],
        "limits": {"sql_rows": MAX_SQL_ANALYSIS_ROWS, "result_rows": MAX_RESULT_ROWS, "chart_days": MAX_CHART_DAYS},
    }


__all__ = ["DataSessionError", "RelatedConnectionError", "analyze_live"]
