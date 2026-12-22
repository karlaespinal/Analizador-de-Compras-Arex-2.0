"""Operaciones sobre una publicación explícita. Ningún ID de ámbito procede del LLM."""
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from pydantic import Field

from backend.schemas.consolidation_analytics import AnalyticsQueryRequest
from backend.services import predictive_registry, procurement_plans
from . import policy
from .business import dashboard, resolve
from .registry import Args, register


class Page(Args):
    offset: int = Field(0, ge=0, le=50000)


class Analysis(Args):
    query: dict
    measure_id: str | None = Field(None, max_length=64)
    dimension_keys: dict = Field(default_factory=dict, max_length=10)
    columns: list[str] = Field(default_factory=list, max_length=12)


class Resource(Page):
    kind: Literal["dashboard", "forecast", "plan"]
    resource_id: str | None = Field(None, max_length=36)
    key: str | None = Field(None, max_length=128)
    compare: bool = False


def pick(item, *fields):
    return {key: item[key] for key in fields if key in item}


def check(ctx, source, version="model_version", digest="snapshot_sha256"):
    ref = ctx.publication
    if (source.get("model_id"), source.get(version), source.get(digest)) != (
            ref["model_id"], ref["version"], ref["snapshot_sha256"]):
        raise ValueError("Recurso de otra publicación.")


def result(ctx, title, facts, **local):
    # Los registros individuales y definiciones visuales permanecen en el cliente autorizado.
    return dict(publication=ctx.publication, calculated_at=datetime.now(timezone.utc).isoformat(),
                title=title, facts=facts, local=local)


def analyze(ctx, args):
    pub = resolve(ctx)
    ref = ctx.publication
    query = AnalyticsQueryRequest.model_validate(args["query"]).model_dump(mode="json")
    query["limit"] = min(20, query["limit"])
    if query["offset"] > 50000:
        raise ValueError("Página fuera del límite.")
    measures = [m for m in pub["catalog"]["measures"]
                if m.get("active", True) and m["measure_id"] in query["measure_ids"]]
    if len(measures) != len(query["measure_ids"]):
        raise ValueError("Medida desconocida o inactiva.")
    scope = ref["model_id"], ref["version"], ctx.owner, ctx.company, ref["snapshot_sha256"]
    if args.get("measure_id"):
        if args["measure_id"] not in query["measure_ids"]:
            raise ValueError("Indicador fuera de la consulta.")
        detail = dashboard.execute_published_drillthrough(
            *scope, query=query, measure_id=args["measure_id"], dimension_keys=args.get("dimension_keys", {}),
            columns=args.get("columns", []), offset=query["offset"], limit=query["limit"])
        return result(ctx, "Registros asociados", {"detalle": "Solo visible en pantalla"},
                      query=query, detail=detail["detail"])
    data = dashboard.execute_published_query(*scope, query=query)
    facts = pick(data["result"], "records", "totals", "comparison", "warnings", "total_rows", "offset")
    performance = data["result"].get("performance", {})
    ctx.calculation_ms += performance.get("total_ms", 0) if data["result"].get("cache") != "hit" else 0
    facts["measures"] = [pick(m, "name", "unit", "currency", "measure_id") for m in measures]
    facts["quality"] = (data.get("validation") or {}).get("warnings", [])
    return result(ctx, "Consulta analítica", facts, query=query, measures=measures, performance=performance)


def resources(ctx, args):
    resolve(ctx)
    owner, company = ctx.owner, ctx.company
    ref = ctx.publication
    model, version = ref["model_id"], ref["version"]
    offset = args.get("offset", 0)
    key = str(UUID(args["resource_id"])) if args.get("resource_id") else None
    kind = args["kind"]
    if kind == "dashboard":
        if not key:
            page = dashboard.list_saved_dashboards(owner, company, model_id=model, version=version, offset=offset)
            return result(ctx, "Dashboards", [pick(x, "dashboard_id", "name", "revision") for x in page["items"]])
        saved = dashboard.get_saved_dashboard(key, owner, company)
        check(ctx, saved)
        return result(ctx, "Dashboard guardado", pick(saved, "dashboard_id", "name", "revision"),
                      definition=saved["definition"])
    if kind == "forecast":
        policy.require(owner, company, "forecast")
        if not key:
            page = predictive_registry.catalog(model, version, owner, company, offset)
            return result(ctx, "Pronósticos", [pick(x, "run_id", "created_at", "count", "status") for x in page])
        run = predictive_registry.read(key, owner, company)
        check(ctx, run["config"], "version", "snapshot")
        series = [s for s in run["series"] if not args.get("key") or s["key"] == args["key"]]
        if not series[offset:]:
            raise ValueError("Serie no disponible.")
        facts = pick(run, "run_id", "created_at", "start", "end", "status")
        facts["config"] = pick(run["config"], "cutoff", "frequency", "days", "unit", "level")
        facts["series"] = []
        for s in series[offset:offset+5]:
            item = pick(s, "key", "classification", "warnings", "blockers")
            if not s.get("blockers"):
                item.update(pick(s, "method", "total", "holdout", "interval"))
                item["score"] = next((m for m in s.get("scores", []) if m["method"] == s.get("method")), None)
            facts["series"].append(item)
        return result(ctx, "Pronóstico registrado", facts,
                      periods=[pick(s, "key", "periods") for s in series[offset:offset+5] if not s.get("blockers")])
    if not key:
        plans = procurement_plans.plans(model, owner, company, offset)
        return result(ctx, "Planes guardados", [p for p in plans if p["version"] == version])
    compare = None
    if args.get("compare"):
        if not ctx.result_id or ctx.result_version is None:
            raise ValueError("Selecciona un escenario vigente.")
        check(ctx, ctx.projected().provenance or {})
        compare = ctx.result_id
    plan = procurement_plans.read(key, owner, company, offset, compare)
    meta = plan["metadata"]
    check(ctx, meta)
    facts = pick(meta, "revision", "items", "original_units", "final_units", "engine")
    facts["plan_id"] = key
    facts["parameters"] = pick(meta["request"]["config"], "unidad", "moneda", "fecha_corte")
    facts["records"] = [pick(row, "Código", "Stock actual", "Disponibilidad proyectada",
                            "Venta promedio mensual", "Cobertura proyectada (meses)",
                            "Necesidad antes de múltiplos", "Sugerido de compra", "Cantidad ajustada")
                        for row in plan["records"][:10]]
    if compare:
        ctx.projected()
        facts["changes"] = plan["changes"][:10]
    return result(ctx, "Plan de abastecimiento", facts, offset=offset)


class Code(Args):
    code: str = Field(min_length=1, max_length=150)


class DuplicateKeys(Args):
    columns: list[str] = Field(min_length=1, max_length=8)


def duplicates(ctx, args):
    from .orchestrator import public_frame
    frame = public_frame(ctx.dataset().dataframe)
    keys = args["columns"]
    if len(set(keys)) != len(keys) or not frame.columns.is_unique or not set(keys) <= set(frame):
        raise ValueError("Clave no disponible.")
    subset = frame[keys]
    if len(frame) > 250000 or subset.memory_usage(deep=True).sum() > 32*1024**2:
        raise ValueError("Reduce la selección antes de buscar duplicados.")
    missing = subset.isna().any(axis=1)
    complete = subset.loc[~missing]
    return dict(columns=keys, rows=len(frame), incomplete=int(missing.sum()),
                repeated_rows=int(complete.duplicated(keep=False).sum()),
                extra_rows=int(complete.duplicated().sum()), revision=ctx.dataset_version)


def explain(ctx, args):
    from .orchestrator import public_frame
    active = ctx.projected()
    origin = active.provenance or {}
    frame = public_frame(active.detail.visible(active.dataframe))
    if "Código" not in frame or "Sugerido de compra" not in frame:
        raise ValueError("El detalle no contiene la referencia o sugerencia.")
    matches = frame.loc[frame["Código"].astype("string").eq(args["code"])]
    if len(matches) != 1:
        raise ValueError("La referencia debe identificar exactamente una fila.")
    row = matches.iloc[0].to_dict()
    fields = ("Código", "Venta promedio mensual", "Stock actual", "Stock en tránsito", "Compras abiertas",
              "Pendiente de despacho", "Disponibilidad proyectada", "Lead time (días)", "Demanda durante plazo",
              "Seguridad porcentual (unidades)", "Seguridad estadística (unidades)", "Objetivo de inventario",
              "Stock mínimo", "Stock máximo", "Cobertura proyectada (meses)", "Necesidad antes de múltiplos",
              "Mínimo proveedor origen", "Múltiplo proveedor origen", "Sugerido de compra", "Cantidad ajustada")
    values = pick(row, *fields)
    return dict(result_id=active.result_id, revision=ctx.result_version, engine="core.proyectado",
                publication=pick(origin, "model_id", "model_version", "snapshot_sha256"),
                parameters=pick(active.config or {}, "unidad", "moneda", "seguridad", "servicio", "fecha_corte",
                                "min_pedido_proveedor", "multiplo_proveedor"),
                values=values, ui=dict(type="table", source="proyectado", total=len(values),
                    rows=[{"Concepto":k, "Valor":v} for k,v in values.items()]))


def install():
    register("explicar_sugerido", "Desglose calculado de Proyectado por código exacto, sin recalcular.",
             "projected", Code, explain, response="table")
    register("duplicados_lineal", "Cuenta filas con claves completas repetidas y claves incompletas en Datos Lineal.",
             "data", DuplicateKeys, duplicates, "CALCULATE")
    register("analizar_publicacion", "Consulta semántica. query JSON con measure_ids, dimension_ids, filters, "
             "time_context, sort_by, include_subtotals, drill_context, offset y limit. Usa los IDs del catálogo. "
             "Añade measure_id y dimension_keys solo para ver registros asociados en pantalla.",
             "business", Analysis, analyze, "CALCULATE")
    register("recursos_publicados", "Lista o consulta dashboard, forecast o plan. Usa resource_id listado, "
             "key de serie o compare para contrastar el plan con Proyectado activo.",
             "business", Resource, resources)
