"""Herramientas controladas de Arex para consulta y edición confirmada de Proyectado."""

from __future__ import annotations


from backend.services.arex_agent.values import _column_stats, _json_safe
import pandas as pd

from functools import partial

from backend.schemas.data_editor import EditOperation
from backend.services.dashboard import filter_dashboard
from backend.services.arex import summarize_dataset
from backend.services.projected_sessions import get_latest_projected_result
from backend.services.arex_agent import analytics, integration, modules, sales, planning, lineal
from backend.services.arex_agent.context import Context
from backend.services.arex_agent.orchestrator import public_frame
from backend.services.arex_agent.registry import Args, Changes, ProjectedChanges, Column, TOOLS, dispatch, register
from backend.services.arex_agent.proposals import (
    propose_projected_changes, apply_projected_proposal, discard_projected_proposal,
    propose_editor, _pending,
)

_legacy = {
    'analizar_dashboard': 'Consulta todas las categorías, KPIs, alertas, tablas, gráficos y estadísticas agregadas de cada columna del Dashboard para la fuente activa.',
    'consultar_columna_dashboard': 'Calcula estadísticas y valores frecuentes de una columna exacta de la fuente completa del Dashboard.',
    'analizar_proyectado': 'Analiza los agregados de todas las filas y columnas del resultado seleccionado calculado en Proyectado.',
    'consultar_columna_proyectado': 'Calcula estadísticas y valores frecuentes de una columna exacta del resultado completo de Proyectado.',
    'proponer_cambios_proyectado': 'Propone cambios en Detalle de artículos sin tocar la fuente. Columnas: add_value_column, add_formula_column, update_formula, rename_column con new_name, delete_column, move_column con position desde 1, hide_column, show_column. Datos: update_row, update_rows, set_value, clear_value, replace_value, delete_rows filtrado, add_row con values o code para recuperar. Recalcula indicadores y fórmulas al confirmar.',
}


def analyze_projected(owner_id: str, company_id: str | None, result=None) -> dict:
    result = result or get_latest_projected_result(owner_id, company_id)
    frame = public_frame(result.detail.visible(result.dataframe))
    stats = summarize_dataset(frame)
    if result.config:
        from backend.services.projected import projected_summary
        stats["summary"] = projected_summary(result.dataframe, result.config)
    stats.update({
        "partial": result.more_rows_available,
        "source": result.source,
        "company_id": result.company_id,
        "result_id": result.result_id,
        "version": result.edit_version,
        "columns": [str(column) for column in frame.columns],
        "rows": int(len(frame)),
        "column_statistics": {str(column): _column_stats(frame, str(column)) for column in frame.columns},
    })
    return stats


def _column_overview(dataframe: pd.DataFrame) -> dict[str, dict]:
    return {
        str(column): {key: value for key, value in _column_stats(dataframe, str(column)).items()
                      if key != "frequent_values"}
        for column in dataframe.columns
    }


def _legacy_handler(name, ctx, args):
    owner_id, dataset_id, company_id = ctx.owner, ctx.dataset_id, ctx.company
    if name.endswith("dashboard"):
        ctx.dataset()
    if name == "analizar_dashboard":
        if not dataset_id:
            raise ValueError("Selecciona la fuente activa en el contexto del chat para consultar Dashboard.")
        result = analytics.dashboard(ctx)
        dataframe = filter_dashboard(public_frame(ctx.dataset().dataframe), ctx.filters)
        return {
            "source": result.get("source"), "rows": result.get("rows"), "version": result.get("version"),
            "mapping": result.get("mapping"), "currency": result.get("currency"),
            "columns": [str(column) for column in dataframe.columns],
            "column_statistics": _column_overview(dataframe), "categories": result.get("categories", {}),
        }
    if name == "consultar_columna_dashboard":
        if set(args) != {"columna"} or not isinstance(args["columna"], str):
            raise ValueError("Indica el nombre exacto de la columna.")
        if not dataset_id:
            raise ValueError("Selecciona la fuente activa en el contexto del chat para consultar Dashboard.")
        dataset = ctx.dataset()
        return {"source": dataset.filename, "column": args["columna"],
                "statistics": _column_stats(filter_dashboard(public_frame(dataset.dataframe), ctx.filters), args["columna"])}
    if name == "analizar_proyectado":
        result = analyze_projected(owner_id, company_id, ctx.projected())
        result["parameters"] = ctx.projected().config
        result["column_statistics"] = {
            column: {key: value for key, value in statistics.items() if key != "frequent_values"}
            for column, statistics in result["column_statistics"].items()
        }
        return result
    if name == "consultar_columna_proyectado":
        if set(args) != {"columna"} or not isinstance(args["columna"], str):
            raise ValueError("Indica el nombre exacto de la columna.")
        result = ctx.projected()
        return {"source": result.source, "column": args["columna"],
                "statistics": _column_stats(public_frame(result.detail.visible(result.dataframe)), args["columna"])}
    if name == "proponer_cambios_proyectado":
        if set(args) != {"operaciones"}:
            raise ValueError("La propuesta contiene argumentos no permitidos.")
        return propose_projected_changes(owner_id, company_id, args["operaciones"], ctx.projected(), ctx)
    raise ValueError("La herramienta solicitada no está disponible.")


for name, description in _legacy.items():
    module = "projected" if name.endswith("_proyectado") else name.split("_")[-1]
    change = name.startswith("proponer")
    register(name, description, module, ProjectedChanges if change else Column if "columna" in name else Args,
             partial(_legacy_handler, name), "WRITE" if change else "READ", change,
             "arex:projected-updated" if change else "")


class EditorArgs(Args):
    operation: EditOperation
    parameters: dict


register("transformar_datos", "Usa el editor con operation y parameters. Ejemplos: eliminar_duplicados con columnas, convertir_tipo con columna y tipo_destino, separar_por_delimitador con columna y delimitador, concatenar_columnas con columnas y nombre_nueva.", "data", EditorArgs, propose_editor, "WRITE", True, "arex:dataset-updated")
register("editar_datos", "Propone filas y columnas sobre Datos Lineal. add_row requiere key y values con cada campo.", "data", Changes, propose_editor, "WRITE", True, "arex:dataset-updated")

register("ranking_ventas", "Suma unidades de todo el histórico por marca y por código. Devuelve ambos rankings independientes. Admite filtrar una marca concreta.", "projected", sales.Ranking, sales.ranking)
from backend.services.arex_agent import business, intelligence
business.install()
intelligence.install()
analytics.install()
lineal.install()
modules.install()
planning.install()
integration.install()

AREX_TOOL_DECLARATIONS = [tool.declaration() for tool in TOOLS.values()]


def execute_arex_tool(name, args, owner_id, dataset_id, company_id, section="", *, context=None):
    return dispatch(context or Context(owner_id, dataset_id, company_id, section,
                                       role="usuario_estandar" if company_id else "personal"), name, args)
