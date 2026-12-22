"""Adaptadores a servicios analíticos y descargas de la aplicación."""
from typing import Literal
import pandas as pd
from pydantic import Field

from backend.schemas.forecasting import ForecastLevel, ForecastMethod, ForecastAnalysisRequest, FORECAST_MAPPING_ROLES
from backend.schemas.projected import ProjectedConfig
from .reporting import prepare as report
from .registry import Args, register
from .changes import SUGGESTED


class Forecast(Args):
    level: ForecastLevel
    selection: str
    method: ForecastMethod = "auto"
    window: Literal[3, 6, 12] = 12
    horizon: Literal[1, 2, 3] = 3


class Purchase(Args):
    codes: list[str] = Field(min_length=1, max_length=8)
    horizon: Literal[1, 2, 3] = 3


class Scenario(Args):
    leadtime: float | None = Field(None, ge=0, le=365)
    seguridad: float | None = Field(None, ge=0, le=100)
    hist: Literal[3, 6, 12, 18, 24] | None = None


class Sellers(Args):
    filters: dict[str, str] = Field(default_factory=dict, max_length=10)
    zone: str | None = Field(None, min_length=1, max_length=128)
    block: Literal["comercial", "proveedores"] = "comercial"
    mapping: dict[str, str] = Field(default_factory=dict)


class Live(Args):
    date_column: str | None = None
    article_column: str | None = None
    quantity_column: str | None = None
    ventana_dias: Literal[7, 14, 30, 60, 90] = 30


class Report(Args):
    topic: Literal["fuente", "ventas", "inventario", "ajustes"] = "fuente"
    depth: Literal["Ejecutiva", "Analítica", "Detallada"] = "Ejecutiva"
    company: str
    project: str
    objective: str


class Export(Args):
    format: Literal["xlsx", "csv"] = "xlsx"


def transfer(ctx, args):
    from .proposals import save
    from backend.schemas.projected import ProjectedCalculateRequest, PROJECTED_MAPPING_ROLES
    from backend.services.projected import validate_projected_source
    source = ctx.dataset()
    if source.projected_id:
        raise ValueError("Usa la fuente original.")
    mapping = {k: v for k, v in ctx.mapping.items() if k in PROJECTED_MAPPING_ROLES}
    validation = validate_projected_source(ProjectedCalculateRequest(source_type="dataset", dataset_id=ctx.dataset_id,
                                           company_id=ctx.company, mapping=mapping), ctx.owner)
    warnings = list(validation["warnings"])
    warnings.extend("Falta " + item["label"] for item in validation["missing_required"])
    return save(ctx.owner, ctx.company, "transfer", ctx.dataset_id, ctx.dataset_version,
                mapping, [dict(op="send_to_projected")], len(source.dataframe), [],
                [dict(source=source.filename, columns=list(source.dataframe.columns))],
                ["Se cambiará la fuente activa. Revisa los parámetros antes del cálculo.", *warnings], ctx=ctx)


def forecast(ctx, args):
    from backend.services.forecasting import analizar_pronostico
    ctx.dataset()
    mapping = {k: v for k, v in ctx.mapping.items() if k in FORECAST_MAPPING_ROLES}
    return analizar_pronostico(ForecastAnalysisRequest(dataset_id=ctx.dataset_id, mapping=mapping, **args), ctx.owner)


def purchase(ctx, args):
    from core.proyectado import calcular_sugerido
    from .proposals import propose_projected_changes
    result = ctx.projected()
    from .planning import original_context
    ctx = original_context(ctx, result)
    operations, warnings, evidence = [], [], []
    for code in dict.fromkeys(args["codes"]):
        rows = result.dataframe.loc[result.dataframe["Código"].eq(code)].copy()
        if len(rows) != 1 or rows.get("Cantidad de códigos equivalentes", pd.Series([1])).iloc[0] != 1:
            raise ValueError("Código ambiguo.")
        horizon = args.get("horizon", 3)
        prediction = forecast(ctx, dict(level="codigo", selection=code, horizon=horizon))
        values = [x["value"] for x in prediction["forecast"]]
        if prediction["forecast_error"] or len(values) != horizon or None in values:
            raise ValueError("Historial insuficiente.")
        rows["Venta promedio mensual"] = sum(values) / horizon
        simulation = calcular_sugerido(rows, result.config, rows["Stock actual"], rows["Stock considerado"])
        operations.append(dict(op="update_row", column=SUGGESTED, value=float(simulation[SUGGESTED].iloc[0]),
                               where_column="Código", where_value=code,
                               reason=f'Promedio pronosticado {sum(values)/horizon:.2f} · {horizon} meses · {prediction["selected_method"]}'))
        evidence.append({"Código": code, "Demanda pronosticada": round(sum(values), 2),
                         "Meses": horizon, "Método": prediction["selected_method_label"],
                         "WAPE": prediction["kpis"]["precision_wape"]})
        warnings.extend(prediction["warnings"])
    ctx.dataset()
    proposal = propose_projected_changes(ctx.owner, ctx.company, operations, result, ctx)
    proposal["forecast"] = evidence
    proposal["warnings"].extend(list(dict.fromkeys(warnings))[:8])
    return proposal


def simulate(ctx, args):
    from core.proyectado import calcular_proyectado
    from backend.services.projected import projected_summary
    result = ctx.projected()
    from .planning import original_context
    source = original_context(ctx, result).dataset()
    config = ProjectedConfig(**{**result.config, **args}).model_dump()
    scenario = calcular_proyectado(source.dataframe.copy(), result.mapping, config)
    response = dict(simulation=projected_summary(scenario, config), current=projected_summary(result.dataframe, result.config))
    if result.mapping.get("costo"):
        response["investment"] = float((scenario[SUGGESTED] * scenario["Costo unitario"]).sum())
        response["current_investment"] = float((result.dataframe[SUGGESTED] * result.dataframe["Costo unitario"]).sum())
    return response


def sellers(ctx, args):
    from backend.schemas.sellers import SellersAnalyzeRequest, SellersMappingRequest
    from backend.services.sellers import analyze_sellers, suggest_sellers_mapping
    block = args.get("block", ctx.tab if ctx.section == "vendedores" and ctx.tab in {"proveedores", "comercial"} else "comercial")
    columns = list(ctx.dataset().dataframe.columns)
    mapping = suggest_sellers_mapping(SellersMappingRequest(block=block, columns=columns))["mapping"]
    mapping.update({k: v for k, v in ctx.mapping.items() if k in mapping})
    mapping.update(args.get("mapping", {}))
    history = {k: v for k, v in ctx.mapping.items()
               if k.startswith("historical_") and k in SellersAnalyzeRequest.model_fields}
    if block != "comercial" and args.get("zone"):
        raise ValueError("Zona solo está disponible para el bloque comercial.")
    request = SellersAnalyzeRequest(block=block, source_type="dataset", dataset_id=ctx.dataset_id,
                                    mapping=mapping, **history)
    return analyze_sellers(request, ctx.owner, filters=args.get("filters"), zone=args.get("zone"), include_share=True)


def live(ctx, args):
    from backend.schemas.live import LiveAnalysisRequest
    from backend.services.live import analyze_live
    ctx.dataset()
    if ctx.section == "en-vivo" and not any(k.endswith("_column") for k in args):
        fields = {k: v for k, v in ctx.mapping.items() if k in {"date_column", "article_column", "quantity_column"}}
        args = {**fields, **args}
    data = analyze_live(LiveAnalysisRequest(source_type="dataset", dataset_id=ctx.dataset_id, **args), ctx.owner)
    from .selection import repeated_live
    return {"repeated": repeated_live(ctx, data["signature"], args), "last_date": (data["daily_series"] or [{}])[-1].get("date"), **data}


def export(ctx, args):
    result = ctx.projected()
    return {"status": "Exportación disponible al pulsar", "ui": dict(type="export", result_id=result.result_id,
            version=result.edit_version, format=args.get("format", "xlsx"))}


def install():
    register("enviar_a_proyectado", "Propone usar la fuente del editor o Datos Lineal como origen en Proyectado.", "transfer", Args, transfer, "WRITE", False, "arex:navigate")
    register("pronosticar", "Pronóstico estadístico, precisión por modelo, tendencia y limitaciones.", "forecasting", Forecast, forecast)
    register("simular_compra", "Recalcula con parámetros temporales y compara inversión.", "projected", Scenario, simulate, "SUGGEST")
    register("proponer_compra_pronosticada", "Usa el promedio mensual del pronóstico y las reglas de Proyectado para hasta ocho códigos únicos.", "projected", Purchase, purchase, "WRITE", True, "arex:projected-updated")
    register("analizar_vendedores", "Indicadores comerciales o de proveedores, participación, filtros de igualdad y agrupación por columna zone.", "sellers", Sellers, sellers)
    register("analizar_en_vivo", "Picos, tendencias, baja rotación y zona de compra de la fuente.", "live", Live, live)
    register("preparar_reporte", "Prepara botón para generar el PDF ejecutivo sobre la fuente completa, Dashboard de ventas o inventario, o ajustes vigentes en Proyectado. Pide nombre de empresa si falta.", "reports", Report, report, response="pdf")
    register("exportar_proyectado", "Prepara descarga del resultado completo.", "projected", Export, export, response="export")
