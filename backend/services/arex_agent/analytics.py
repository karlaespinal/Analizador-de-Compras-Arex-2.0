from functools import partial
from typing import Literal
from pydantic import Field

from backend.schemas.dashboard import DashboardAnalysisRequest, DASHBOARD_MAPPING_ROLES
from backend.services.dashboard import analizar_sesion_dashboard, filter_dashboard
from .registry import Args, Column, register
from .selection import Filter, mask_for, selection, resolve_filters
from backend.schemas.arex import ProjectionView as ProjectedFilters
from .orchestrator import public_frame

Category = Literal["resumen", "inventario", "compras", "ventas", "finanzas", "proveedores", "vendedores"]


class CategoryArgs(Args):
    categoria: Category = "resumen"


class ChartArgs(CategoryArgs):
    grafico: str


class Search(Args):
    source: Literal["datos", "proyectado"] = "datos"
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    previous: bool = False
    current_view: bool = False
    order: str | None = None
    descending: bool = True
    columns: list[str] = Field(default_factory=list, max_length=12)
    page: int = Field(default=1, ge=1)


class Series(Args):
    group: str
    metric: str
    aggregate: Literal["sum", "mean", "count", "min", "max"] = "sum"
    monthly: bool = False
    filters: list[Filter] = Field(default_factory=list, max_length=10)


class Navigate(Args):
    route: Literal["dashboard", "datos-lineal", "tablas-relacionadas", "en-vivo", "proyectado",
                   "vendedores", "edicion-datos", "integracion-datos", "reportes", "configuraciones"]
    tab: Category | None = None


class ForecastView(Args):
    level: Literal["marca", "codigo", "familia"]
    selection: str = Field(min_length=1, max_length=256)


class Visual(CategoryArgs):
    filters: dict[str, str] = Field(max_length=10)


def dashboard(ctx, filters=None):
    source = ctx.dataset()
    if len(source.dataframe.columns) != len(public_frame(source.dataframe).columns):
        raise ValueError("Retira las columnas reservadas antes de analizar Dashboard.")
    return analizar_sesion_dashboard(DashboardAnalysisRequest(
        dataset_id=ctx.dataset_id, filters=filters if filters is not None else ctx.filters,
        granularity=ctx.granularity, include_transit=ctx.include_transit,
        mapping={k: v for k, v in ctx.mapping.items() if k in DASHBOARD_MAPPING_ROLES}), ctx.owner)


def category(ctx, args, fixed=None):
    result = dashboard(ctx)
    data = result["categories"][fixed or args.get("categoria", "resumen")]
    if "grafico" in args:
        chart_data = data["charts"].get(args["grafico"])
        if not chart_data:
            raise ValueError("Gráfico no disponible en esta categoría.")
        points = chart_data.get("data", [])
        if points and all("label" in row and "value" in row for row in points):
            points = points[-24:] if chart_data.get("type") == "line" else points[:24]
            return {**chart_data, "ui": dict(type="chart", title=chart_data["title"], rows=points)}
        return chart_data
    response = {"currency": result["currency"], "rows": result["rows"], **data}
    metrics = [{"Indicador": key, "Valor": value} for key, value in data["kpis"].items()
               if isinstance(value, (float, int)) and not isinstance(value, bool)][:8]
    if metrics:
        response["ui"] = dict(type="table", source="dashboard", rows=metrics, total=len(metrics))
    return response


def search(ctx, args):
    source = args.get("source", "datos")
    frame = public_frame((ctx.projected() if source == "proyectado" else ctx.dataset()).dataframe)
    filters = resolve_filters(ctx, source, args)
    selected = frame.loc[mask_for(frame, filters)]
    if args.get("order"):
        selected = selected.sort_values(args["order"], ascending=not args.get("descending", True))
    start = 10 * (args.get("page", 1) - 1)
    cols = args.get("columns") or list(frame.columns[:8])
    rows = selected.iloc[start:start+10][cols].to_dict("records")
    selection(ctx, source, filters)
    return {"total": len(selected), "sample": rows,
            "ui": {"type": "table", "rows": rows, "total": len(selected), "source": source}}


def chart(ctx, args):
    df = public_frame(ctx.dataset().dataframe)
    from backend.services.series import grouped_points
    rows = grouped_points(df, args)
    return {"series": rows, "ui": {"type": "chart", "rows": rows, "title": args["metric"]}}


def pin(ctx, args):
    from .proposals import save
    session = ctx.dataset()
    data = chart(ctx, args)
    if not data["series"]:
        raise ValueError("Sin datos para el gráfico.")
    return save(ctx.owner, ctx.company, "dashboard", ctx.dataset_id, ctx.dataset_version,
                (session.chart_version, args), [dict(op="add_chart", **args)], len(session.dataframe),
                [], data["series"][:5], ["Se guardará en Resumen mientras exista la fuente temporal."])


def projected_filters(ctx, args):
    from backend.services.projected_sessions import matching_positions
    result = ctx.projected()
    filters = {k: args.get(k, "") for k in ("marca", "familia", "categoria_abc")}
    positions = matching_positions(result.dataframe, args.get("search", ""), args.get("only_purchase", False), filters)
    if args.get("order") and args["order"] not in public_frame(result.dataframe):
        raise ValueError("Columna de orden desconocida.")
    ctx.projection_view = args
    return {"total": len(positions), "ui": dict(type="projection", result_id=result.result_id, **args)}


def forecast_view(ctx, args):
    from .modules import forecast
    result = forecast(ctx, args)
    result["ui"] = dict(type="forecast", dataset_id=ctx.dataset_id, **args)
    return result


def navigate(ctx, args):
    return {"requested": args, "ui": {"type": "navigate", **args}}


def visual(ctx, args):
    result = dashboard(ctx, args["filters"])
    ctx.filters = args["filters"]
    return {"rows": result["rows"], "ui": dict(type="navigate", route="dashboard",
            tab=args.get("categoria", "resumen"), filters=ctx.filters, dataset_id=ctx.dataset_id)}


def anomalies(ctx, args):
    from .values import _column_stats
    return _column_stats(filter_dashboard(public_frame(ctx.dataset().dataframe), ctx.filters), args["columna"])


def install():
    for key in ("ventas", "compras", "inventario"):
        register("analizar_" + key, "Indicadores, gráficos y alertas de " + key, "dashboard", Args, partial(category, fixed=key))
    register("consultar_kpi", "Indicadores y gráficos por categoría.", "dashboard", CategoryArgs, category)
    register("consultar_grafico", "Datos del gráfico identificado por su clave y categoría.", "dashboard", ChartArgs, category, response="chart")
    register("detectar_anomalias", "Vacíos y valores atípicos según rango intercuartílico.", "dashboard", Column, anomalies)
    register("buscar_articulos", "Filtra por código, descripción u otras columnas. current_view limita Proyectado a los filtros activos. Recuerda criterios. previous refina el conjunto anterior. Página de 10.", "dashboard", Search, search, response="table")
    register("generar_grafico", "Agrupa una métrica por dimensión o mes, máximo 24 grupos.", "dashboard", Series, chart, response="chart")
    register("proponer_grafico_dashboard", "Añadir un gráfico a Resumen solo tras confirmación explícita.", "dashboard", Series, pin, "WRITE", False, "arex:dashboard-invalidated")
    register("comparar_periodos", "Serie mensual de los últimos 24 periodos disponibles.", "dashboard", Series,
             lambda c, p: chart(c, dict(p, monthly=True)), response="chart")
    register("filtrar_proyectado", "Filtra Proyectado y ordena todas las páginas por order (columna exacta). Repite los filtros activos para conservarlos.", "projected", ProjectedFilters, projected_filters, "NAVIGATE", True, "arex:filters-changed")
    register("abrir_pronostico", "Abre Forecasting en Ventas y selecciona una marca, familia o código verificado.", "dashboard", ForecastView, forecast_view, "NAVIGATE", True, "arex:navigate")
    register("navegar", "Abre módulo y pestaña. Forecasting está en dashboard, ventas.", "navigation", Navigate, navigate, "NAVIGATE", True, "arex:navigate")
    register("aplicar_filtros_dashboard", "Igualdad exacta por columna. Diccionario vacío quita filtros.", "dashboard", Visual, visual, "NAVIGATE", True, "arex:filters-changed")
