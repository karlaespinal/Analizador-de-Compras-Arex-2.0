"""Descargas diferidas. El navegador no proporciona cifras ni registros."""
from backend.schemas.arex import AgentReportRequest
from backend.schemas.reports import ExecutiveReportRequest
from .context import Context
from .orchestrator import public_frame


def prepare(ctx, args):
    if args.get("topic") == "ajustes":
        from .planning import adjustments
        adjustments(ctx.projected())
        target, version = ctx.result_id, ctx.result_version
    else:
        ctx.dataset()
        target, version = ctx.dataset_id, ctx.dataset_version
    request = AgentReportRequest(target=target, version=version, company_id=ctx.company, **args)
    return {"status": "Solicitud preparada. La generación se verifica al pulsar.",
            "ui": dict(type="pdf", body=request.model_dump(), version=version)}


def generate(body, owner):
    import pandas as pd
    import altair as alt
    from backend.services.reports import render_report
    from .planning import adjustments
    from .analytics import category

    projected = body.topic == "ajustes"
    ctx = Context(owner, None if projected else body.target, body.company_id,
                  result_id=body.target if projected else None, result_version=body.version,
                  dataset_version=body.version)
    template = {"ajustes": "procurement_strategy", "inventario": "inventory_intelligence"}.get(
        body.topic, "executive_board")
    request = ExecutiveReportRequest(dataset_id=body.target, template_id=template,
                                     **body.model_dump(include={"company", "project", "objective", "depth"}))
    if projected:
        result = ctx.projected()
        frame = adjustments(result)
        delta = frame["Diferencia de compra"].sum()
        detail = f"{len(frame)} artículos ajustados. Variación neta de {delta:g} unidades."
        impact = frame.get("Variación de inversión")
        if impact is not None and impact.notna().all():
            detail += f" Variación de inversión a costo unitario de {impact.sum():,.2f}."
        points = frame.iloc[frame["Diferencia de compra"].abs().argsort()[::-1][:12]].reset_index(drop=True)
        points = points[["Código", "Diferencia de compra"]]
        visual = alt.Chart(points).mark_bar().encode(
            x=alt.X("Diferencia de compra:Q"), y=alt.Y("Código:N", sort=None))
        chart = dict(titulo="Variación frente a la compra sugerida", subtitulo="Hasta doce mayores ajustes absolutos",
                     datos=points, chart=visual, orientacion="landscape")
        return render_report(request, frame, result.source, category="Ajustes de Proyectado",
                             description=detail + " Revisar motivos y lotes antes de emitir pedidos.", charts=[chart])
    source = ctx.dataset()
    if body.topic == "fuente":
        return render_report(request, public_frame(source.dataframe), source.filename)
    data = category(ctx, {"categoria": body.topic})
    ctx.dataset()
    tables, charts = [], []
    for name, value in data["kpis"].items():
        if isinstance(value, (float, int)):
            tables.append(dict(Indicador=name, Valor=value))
    for item in data["charts"].values():
        if not item.get("available") or not item.get("data"):
            continue
        points = pd.DataFrame(item["data"])
        if not {"label", "value"}.issubset(points):
            continue
        points = points.tail(12) if item["type"] == "line" else points.head(12)
        visual = alt.Chart(points)
        visual = visual.mark_line(point=True) if item["type"] == "line" else visual.mark_bar()
        visual = visual.encode(x=alt.X("label:N", sort=None, title=None), y=alt.Y("value:Q", title=None))
        charts.append(dict(titulo=item["title"], subtitulo="Hasta doce puntos del Dashboard",
                           datos=points, chart=visual, orientacion="landscape"))
    if not tables and not charts:
        raise ValueError("Sin indicadores disponibles para la categoría.")
    if not charts and body.depth == "Ejecutiva":
        request = request.model_copy(update={"depth": "Analítica"})
    table = pd.DataFrame(tables) if tables else charts[0]["datos"]
    limitations = " ".join(str(x.get("reason", "")) for x in data["unavailable"][:3])
    return render_report(request, table, source.filename, category=body.topic.capitalize(), charts=charts,
                         description=f'{data["rows"]} registros de la fuente completa. {limitations}')
