from functools import partial
from typing import Literal
from pydantic import Field

from backend.schemas.dashboard import DashboardAnalysisRequest, DASHBOARD_MAPPING_ROLES
from backend.services.dashboard import analizar_sesion_dashboard, filter_dashboard
from .registry import Args, Column, register
from .modules import Forecast
from .selection import Filter, mask_for, selection, resolve_filters
from backend.schemas.arex import ProjectionView as ProjectedFilters
from .orchestrator import public_frame

Category = Literal["resumen", "inventario", "compras", "ventas", "finanzas", "proveedores", "vendedores"]


class CategoryArgs(Args):
    categoria: Category = "resumen"


class ChartArgs(CategoryArgs):
    grafico: str


class Undo(Args):
    marca: str | None = Field(None, min_length=1, max_length=150)


class Search(Args):
    source: Literal["datos", "proyectado"] = "datos"
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    selected_rows: bool = False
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


class ForecastView(Forecast):
    selection: str = Field(min_length=1, max_length=256)


class Visual(CategoryArgs):
    sales_months: int | None = Field(None, ge=1, le=120, strict=True)
    filters: dict[str, str | list[str]] = Field(max_length=10)


def dashboard(ctx, filters=None):
    source = ctx.dataset()
    if len(source.dataframe.columns) != len(public_frame(source.dataframe).columns):
        raise ValueError("Retira las columnas reservadas antes de analizar Dashboard.")
    return analizar_sesion_dashboard(DashboardAnalysisRequest(
        dataset_id=ctx.dataset_id, filters=filters if filters is not None else ctx.filters,
        sales_months=ctx.sales_months, granularity=ctx.granularity, include_transit=ctx.include_transit,
        mapping={k: v for k, v in ctx.mapping.items() if k in DASHBOARD_MAPPING_ROLES}), ctx.owner)


def category(ctx, args, fixed=None):
    result = dashboard(ctx)
    data = result["categories"][fixed or args.get("categoria", "resumen")]
    if "grafico" in args:
        chart_data = data["charts"].get(args["grafico"])
        if not chart_data or not chart_data.get("available") or not chart_data.get("data"):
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
    defaults = list(frame.columns[:8])
    if source == "proyectado":
        defaults = list(dict.fromkeys([k for k in ("Código", "Descripción", "Sugerido de compra",
                                                    "Cantidad manual", "Cantidad ajustada") if k in frame] + defaults))
    cols = args.get("columns") or defaults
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
                [], data["series"][:5], ["Se guardará en Resumen mientras exista la fuente temporal."], ctx=ctx)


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
    ctx.dataset()
    result = dict(result)
    result["ui"] = dict(type="forecast", dataset_id=ctx.dataset_id, version=ctx.dataset_version,
                        result=dict(result), **ForecastView.model_validate(args).model_dump())
    return result


def catalogue(ctx, args):
    categories = dashboard(ctx)["categories"]
    return {"secciones": {tab: {key: c.get("title", key) for key, c in section["charts"].items()
                                if c.get("available") and c.get("data")}
                          for tab, section in categories.items()}}


def show_chart(ctx, args):
    result = dict(category(ctx, args))
    ctx.dataset()
    result["ui"] = dict(type="navigate", route="dashboard", tab=args.get("categoria", "resumen"),
                        chart=args["grafico"], dataset_id=ctx.dataset_id, version=ctx.dataset_version,
                        filters=ctx.filters, sales_months=ctx.sales_months, granularity=ctx.granularity, include_transit=ctx.include_transit)
    return result


def navigate(ctx, args):
    return {"requested": args, "ui": {"type": "navigate", **args}}


def visual(ctx, args):
    frame = public_frame(ctx.dataset().dataframe)
    filters = {}
    for column, value in args["filters"].items():
        choices = value if isinstance(value, list) else [value]
        if column not in frame or not 1 <= len(choices) <= 10 or any(
                not item.strip() or len(item) > 256 for item in choices):
            raise ValueError("Especifica una columna y valores disponibles.")
        values = frame[column].dropna().astype("string").drop_duplicates()
        normalized = values.str.strip().str.casefold()
        selected = []
        for item in choices:
            matches = values[normalized == item.strip().casefold()]
            if len(matches) != 1:
                raise ValueError("Filtro inexistente o ambiguo. Solicita el valor exacto.")
            selected.append(str(matches.iloc[0]))
        filters[column] = selected if isinstance(value, list) else selected[0]
    ctx.sales_months = args.get("sales_months")
    if ctx.sales_months:
        ctx.granularity = "Mensual"
    result = dashboard(ctx, filters)
    ctx.dataset()
    ctx.filters = filters
    return {"rows": result["rows"], "ui": dict(type="navigate", route="dashboard",
            tab=args.get("categoria", "resumen"), filters=ctx.filters, dataset_id=ctx.dataset_id,
            sales_months=ctx.sales_months, granularity=ctx.granularity, include_transit=ctx.include_transit)}


def anomalies(ctx, args):
    from .values import _column_stats
    return _column_stats(filter_dashboard(public_frame(ctx.dataset().dataframe), ctx.filters), args["columna"])


def recent_changes(ctx, args):
    from .audit import history
    result = ctx.projected()
    rows = [{"fecha": item["at"], "estado": item["status"], "canal": item.get("channel"),
             "operaciones": item.get("operations", ["deshacer"]), "filas": item.get("rows"),
             "unidades": item.get("units"), "impacto": item.get("impact"), "versión": item.get("after")}
            for item in history(ctx.owner, ctx.company) if item.get("target") == result.result_id
            and item["status"] in {"applied", "completed"}][:20]
    return {"changes": rows, "ui": dict(type="table", source="proyectado", total=len(rows), rows=rows)}


def install():
    from .proposals import propose_undo
    register("deshacer_proyectado", "Propone deshacer el último cambio vigente. Verifica marca si se pide.",
             "projected", Undo, propose_undo, "WRITE", False, "arex:projected-updated")
    register("historial_proyectado", "Últimos cambios aplicados al resultado en esta sesión, fechas UTC.",
             "projected", Args, recent_changes, response="table")
    for key in ("ventas", "compras", "inventario"):
        register("analizar_" + key, "Indicadores, gráficos y alertas de " + key, "dashboard", Args, partial(category, fixed=key))
    register("consultar_kpi", "Indicadores y gráficos por categoría.", "dashboard", CategoryArgs, category)
    register("listar_graficos", "Pestañas y claves de gráficos disponibles con los filtros actuales.", "dashboard", Args, catalogue)
    register("mostrar_grafico", "Navega y destaca el gráfico real usando la clave de listar_graficos. Devuelve datos para explicarlo.", "dashboard", ChartArgs, show_chart, "NAVIGATE", True, "arex:navigate")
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
    register("aplicar_filtros_dashboard", "Igualdad por columna, lista de hasta 10 valores para comparar. sales_months limita series de ventas a últimos meses disponibles. Diccionario vacío sin período quita filtros.", "dashboard", Visual, visual, "NAVIGATE", True, "arex:filters-changed")
