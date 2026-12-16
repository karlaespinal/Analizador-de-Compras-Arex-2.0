"""Priorización por cobertura y compra con la fuente verificada del cálculo."""
from dataclasses import replace
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import Field

from core.carga import resolver_columnas_venta
from .changes import ADJUSTED, DELTA, REASON, SUGGESTED
from .registry import Args, Filter, register
from .selection import mask_for, resolve_filters


class Risk(Args):
    months: int = Field(6, ge=1, le=24)
    limit: int = Field(8, ge=1, le=8)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    previous: bool = False
    current_view: bool = False


class RiskPurchase(Risk):
    horizon: Literal[1, 2, 3] = 3


def original_context(ctx, result):
    if not result.source_dataset or ctx.dataset_id not in {
        result.source_dataset, result.published_dataset_id, None
    }:
        raise ValueError("Selecciona la fuente original del cálculo.")
    mapping = dict(result.mapping or {})
    for key in ("ventas_ultimo", "ventas_actual"):
        if (result.config or {}).get(key):
            mapping[key] = result.config[key]
    original = replace(ctx, dataset_id=result.source_dataset,
                       dataset_version=result.source_version, mapping=mapping)
    source = original.dataset()
    if ctx.dataset_id == result.published_dataset_id and ctx.dataset_id and ctx.dataset().projected_id != result.result_id:
        raise ValueError("La publicación ya corresponde a otro resultado.")
    from .orchestrator import public_frame
    if len(public_frame(source.dataframe).columns) != len(source.dataframe.columns):
        raise ValueError("Retira las columnas reservadas antes de analizar la fuente.")
    return original


def risk(ctx, args):
    result = ctx.projected()
    config = result.config or {}
    frame = result.dataframe
    required = ["Código", "Disponibilidad proyectada", "Lead time (días)", SUGGESTED]
    months = args.get("months", 6)
    periods = resolver_columnas_venta(list(result.calculated_columns), config.get("ventas_ultimo"),
                                     config.get("ventas_actual"))[-months:]
    if len(periods) < months or not set(required).issubset(frame):
        raise ValueError("Falta histórico mensual o un cálculo completo de Proyectado.")
    filters = resolve_filters(ctx, "proyectado", args)
    selected = frame.loc[mask_for(frame, filters)]
    sales = selected[periods].apply(pd.to_numeric, errors="coerce")
    demand = sales.sum(axis=1, min_count=months) / months
    available = selected["Disponibilidad proyectada"]
    lead = selected["Lead time (días)"]
    coverage = 30 * available.clip(lower=0) / demand.where(demand.gt(0))
    shortage = (lead - coverage).where(demand.gt(0))
    priority = shortage[shortage.gt(0)].nlargest(args.get("limit", 8))
    rows = selected.loc[priority.index, required].copy()
    rows["Media mensual"] = demand.loc[rows.index].round(2)
    rows["Cobertura días"] = coverage.loc[rows.index].round(2)
    rows["Días sin cobertura"] = priority.round(2)
    sample = rows.to_dict("records")
    return dict(periods=periods, analyzed=len(selected), at_risk=len(shortage[shortage.gt(0)]),
                no_demand=int(demand.eq(0).sum()), partial=result.more_rows_available,
                method="Cobertura de disponibilidad proyectada inferior al lead time. Meses de 30 días. "
                       "Las ventas proceden del cálculo de Proyectado, con vacíos tratados como cero.",
                priority=sample, ui=dict(type="table", source="proyectado", rows=sample, total=int(shortage.gt(0).sum())))


def plan_purchase(ctx, args):
    from .modules import purchase
    analysis = risk(ctx, args)
    if analysis["partial"]:
        raise ValueError("No se puede priorizar una fuente parcial.")
    codes = [row["Código"] for row in analysis["priority"]]
    if not codes:
        raise ValueError("Sin artículos con cobertura inferior al plazo de entrega.")
    proposal = purchase(ctx, dict(codes=codes, horizon=args.get("horizon", 3)))
    proposal["warnings"].insert(0, f'{analysis["analyzed"]} artículos analizados, {analysis["at_risk"]} en riesgo. '
                                f'Se incluyen {len(codes)} por días sin cobertura. ' + analysis["method"])
    proposal["priority"] = analysis["priority"]
    return proposal


def adjustments(result):
    frame = result.dataframe
    if REASON not in frame:
        raise ValueError("No hay ajustes manuales en este resultado.")
    columns = [c for c in ("Código", "Descripción", SUGGESTED, ADJUSTED, DELTA, REASON) if c in frame]
    rows = frame.loc[frame[REASON].notna(), columns].copy()
    if rows.empty:
        raise ValueError("No hay ajustes manuales.")
    if (result.mapping or {}).get("costo") and "Costo unitario" in frame:
        rows["Variación de inversión"] = rows[DELTA] * frame.loc[rows.index, "Costo unitario"]
    return rows


def review(ctx, args):
    rows = adjustments(ctx.projected())
    sample = rows.head(10).to_dict("records")
    impact = rows.get("Variación de inversión")
    return dict(rows=len(rows), units=float(rows[DELTA].sum()),
                impact=float(impact.sum()) if impact is not None and np.isfinite(impact).all() else None,
                sample=sample, ui=dict(type="table", source="proyectado", total=len(rows), rows=sample))


def install():
    register("priorizar_quiebres", "Riesgo por cobertura frente a lead time con los últimos months períodos M. "
             "Devuelve hasta ocho prioridades por días sin cobertura.", "projected", Risk, risk, response="table")
    register("proponer_compra_por_riesgo", "Prioriza quiebres, pronostica y aplica reglas de compra en una propuesta. "
             "months define el histórico de riesgo y horizon los meses de pronóstico. Hasta ocho códigos.",
             "projected", RiskPurchase, plan_purchase, "WRITE", True, "arex:projected-updated")
    register("resumir_ajustes", "Compara cantidades manuales contra el algoritmo, motivos y variación económica.",
             "projected", Args, review, response="table")
