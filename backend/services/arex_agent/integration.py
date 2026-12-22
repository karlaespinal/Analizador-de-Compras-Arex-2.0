from backend.schemas.integration import IntegrationOperationRequest
from backend.services import integration
from .registry import Args, register
from .proposals import save


def check(session, company):
    if session.company_id != company:
        raise ValueError("Ámbito de empresa incorrecto.")


def sources(ctx, args):
    with integration._access(ctx.integration_id, ctx.owner) as session:
        check(session, ctx.company)
        return {"sources": [dict(source_id=s.source_id, filename=s.filename, rows=len(s.dataframe),
                                 columns=list(s.dataframe.columns)) for s in session.sources]}


def diagnose(ctx, args):
    request = IntegrationOperationRequest(**args)
    with integration._access(ctx.integration_id, ctx.owner) as session:
        check(session, ctx.company)
        return {"diagnostics": integration.diagnose_integration(ctx.integration_id, ctx.owner, request)}


def propose(ctx, args):
    request = IntegrationOperationRequest(**args)
    with integration._access(ctx.integration_id, ctx.owner) as session:
        check(session, ctx.company)
        diagnostics = integration.diagnose_integration(ctx.integration_id, ctx.owner, request)
        before = sources(ctx, {})["sources"]
        return save(ctx.owner, ctx.company, "integration", ctx.integration_id, session.version, request,
                    [dict(op="join", **args)], diagnostics[-1]["filas_estimadas"], before, diagnostics,
                    ["Estimación por unión respecto a la principal. Reemplaza el resultado temporal sin deshacer."], ctx=ctx)


def commit(p):
    with integration._access(p["target"], p["owner_id"]) as session:
        check(session, p["company_id"])
        if session.version != p["expected_version"]:
            raise ValueError("Cambió la integración.")
        result = integration.execute_integration(session.integration_id, session.owner_id, p["payload"])
        return dict(integration_id=session.integration_id, version=session.version, result=result, undo_available=False)


def relations(ctx, args):
    from backend.services import related_tables as tables
    with tables.access_connection(ctx.connection_id, ctx.owner) as connection:
        check(connection, ctx.company)
    catalog = tables.get_catalog(ctx.connection_id, ctx.owner)
    return dict(tables=catalog.get("tables"), relations=catalog.get("relations"),
                suggestions=tables.get_suggestions(ctx.connection_id, ctx.owner))


def install():
    register("consultar_fuentes", "Lista archivos de la integración abierta, identificadores y columnas.", "integration", Args, sources)
    register("diagnosticar_integracion", "Consulta cardinalidad, coincidencias, duplicados y multiplicación de filas sin unir datos.", "integration", IntegrationOperationRequest, diagnose)
    register("proponer_integracion", "Diagnostica coincidencias y duplicados antes de preparar una unión de archivos.", "integration", IntegrationOperationRequest, propose, "WRITE", False, "arex:integration-updated")
    register("consultar_relaciones", "Catálogo y sugerencias de claves de la conexión seleccionada.", "related", Args, relations)
