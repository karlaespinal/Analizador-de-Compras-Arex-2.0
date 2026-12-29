"""Publicación asistida de un agregado de ventas, exclusivamente en el laboratorio F4/F5."""
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import os
from uuid import NAMESPACE_URL, uuid4, uuid5

import pandas as pd
from psycopg.types.json import Jsonb

from backend.schemas.dashboard_intelligence import DashboardDefinition
from backend.services import dashboard_intelligence as dashboards, model_registry as registry
from backend.services.consolidation import storage as snapshots
from backend.services.consolidation.analytics import engine
from backend.services.consolidation.analytics.catalog import validate_catalog
from backend.services.consolidation.analytics.indicators import compile_indicator
from . import policy, project_runs as runs


def enabled():
    return runs.enabled() and os.getenv("AREX_F5_LOCAL") == "1"


def _require(test, code=409):
    if not test:
        raise runs.RunError(code)


@dataclass
class Proposal:
    report: dict
    source: dict
    frame: pd.DataFrame
    catalog: dict
    definition: dict
    plan: dict
    model_id: str


def _catalog(source, code, costs):
    sid = source["source_id"]
    measures = [
        dict(measure_id="sales", name="Ventas", expression="SUM(net)", source_id=sid,
             unit="currency", currency=code, active=True, aggregation_type="additive"),
        dict(measure_id="lines", name="Líneas", expression="SUM(lines)", source_id=sid,
             unit="filas", active=True, aggregation_type="additive"),
    ]
    catalog = dict(tables=[dict(source_id=sid, classification="fact", name="Ventas", grain="Familia y artículo")],
                   dimensions=[dict(dimension_id=k, source_id=sid, column=k, name=label, data_type="string")
                               for k, label in (("family", "Familia"), ("article", "Artículo"))],
                   measures=measures, hierarchies=[], calendar=None)
    if costs:
        measures.append(dict(measure_id="cost", name="Costo", expression="SUM(expense)", source_id=sid,
                             unit="currency", currency=code, active=True, aggregation_type="additive"))
        measures.append(compile_indicator("finance.gross_margin", {"sales": "sales", "cogs": "cost"}, catalog,
                                          measure_id="profit", name="Beneficio"))
        measures.append(dict(measure_id="margin", name="Margen (%)", source_id=sid, active=True,
                             expression='DIVIDE(MEASURE("profit"), MEASURE("sales")) * 100',
                             unit="%", aggregation_type="non_additive", null_policy="ignore", decimals=6))
    return validate_catalog(catalog, [source])


def _definition(sid, catalog, currency):
    ids = [m["measure_id"] for m in catalog["measures"]]
    widgets = []
    for key, title, kind, dimensions, scope in [
        ("summary", "Indicadores", "kpi", [], None),
        ("sales", "Ventas por familia", "column", ["family"], None),
        ("families", "Participación en la selección", "table", ["family"], "filtered"),
        ("products", "Artículos y participación en su familia", "table", ["family", "article"], "parent"),
    ]:
        view = dict(type=kind)
        if kind == "column":
            view.update(dimension_id="family", measure_id="sales")
        query = dict(fact_source_id=sid, dimension_ids=dimensions, measure_ids=["sales"] if kind == "column" else ids,
                     visualization=view, limit=200)
        if scope:
            query.update(share_scope=scope, share_measure_id="sales")
        widgets.append(dict(widget_id=key, title=title + " · " + currency, query=query))
    layout = [dict(widget_id=w["widget_id"], x=0, y=i*3, width=12, height=3) for i, w in enumerate(widgets)]
    return DashboardDefinition(widgets=widgets, layout=layout).model_dump(mode="json")


def _compose(task, owner, company):
    report = task["result"]["analysis"]
    _require(report["version"] == "F3.1" and 0 < len(report["articles"]) <= 200, 422)
    costs = report["total"]["cost"] is not None
    rows = []
    for item in report["articles"]:
        row = dict(family=item["family"], article=item["article"], lines=item["lines"], net=Decimal(item["sales"]))
        if costs:
            row["expense"] = Decimal(item["cost"])
        rows.append(row)
    frame = pd.DataFrame(rows)
    _require(not frame.duplicated(["family", "article"]).any())
    # Dos ejecuciones idénticas pueden reutilizar el mismo modelo sin compartir el recibo del tablero.
    origin = dict(version="F5.1", actor=owner, company=company, project=task["project_id"],
                  revision=task["revision"], result=task["result_hash"], data=snapshots.semantic_fingerprint(frame))
    model_id = str(uuid5(NAMESPACE_URL, "arex/aggregate/" + runs.digest(origin)))
    sid = str(uuid5(NAMESPACE_URL, "arex/sales/" + model_id))
    source = dict(source_id=sid, logical_name="Ventas agregadas", rows=len(frame), columns=list(frame.columns))
    catalog = _catalog(source, report["currency"], costs)
    definition = _definition(sid, catalog, report["currency"])
    plan = dict(**origin, run_id=task["id"], audience="company" if company else "personal",
                model_id=model_id, model_version=1, name=f"Ventas {report['currency']} · {report['period']} · {task['id'][:8]}",
                model_name=f"Ventas agregadas · {report['currency']} · {report['period']} · {model_id[:8]}",
                catalog=runs.digest(catalog), definition=runs.digest(definition))
    return Proposal(report, source, frame, catalog, definition, plan, model_id)


def _verify_values(record, expected, measures):
    for key, name in measures.items():
        value = record[name]
        if key == "margin":
            actual = format(Decimal(str(value)), ".6f") if value is not None else None
            _require(actual == expected["margin_pct"])
        else:
            _require(value is not None and Decimal(str(value)) == Decimal(str(expected[key])))


def _verify_widget(proposal, widget, output):
    query, report = widget["query"], proposal.report
    dimensions = query["dimension_ids"]
    measures = {m["measure_id"]: m["name"] for m in proposal.catalog["measures"]
                if m["measure_id"] in query["measure_ids"]}
    groups = {0: [report["total"]], 1: report["families"], 2: report["articles"]}[len(dimensions)]
    expected = {tuple(item[k] for k in dimensions): item for item in groups}
    _require(len(expected) == len(groups) == len(output["records"]) == output["total_rows"])
    _verify_values(output["totals"], report["total"], measures)
    for row in output["records"]:
        key = tuple(row["dimension_keys"][d] for d in dimensions)
        item = expected.pop(key, None)
        _require(item is not None)
        for dimension, label in zip(dimensions, ["Familia", "Artículo"]):
            _require(row[label] == item[dimension])
        _verify_values(row, item, measures)
        if scope := query["share_scope"]:
            share = output["share"]
            _require(share["scope"] == scope and share["measure_id"] == "sales")
            _require(row[share["column"]] == item[scope + "_pct"])
    _require(not expected)


def _preview_queries(proposal):
    with engine.query_slot():
        for widget in proposal.definition["widgets"]:
            output = engine.run_query(catalog=proposal.catalog, sources=[proposal.source], relationships=[],
                                      source_loader=lambda _: proposal.frame, request=widget["query"],
                                      owner_id=proposal.plan["actor"], company_id=proposal.plan["company"],
                                      project_id=proposal.plan["project"], revision=proposal.plan["revision"],
                                      use_cache=False)
            _verify_widget(proposal, widget, output)


def _load(owner, company, rid):
    _require(enabled(), 404)
    task = runs.inspect_run(owner, company, rid)
    _require(task["status"] == "completed" and task["result"])
    task["project_id"] = str(task["project_id"])
    caps = policy.settings(owner, company)
    _require(caps.add and caps.query, 403)
    return _compose(task, owner, company)


def _lock(cur, owner, company, proposal):
    p = proposal.plan
    row = runs._row(cur, p["run_id"])
    plan = runs._plan(row, company)
    _require(runs._authorized(owner, company, plan) and policy.settings(owner, company).add, 403)
    _require(row["status"] == "completed" and row["result_hash"] == p["result"] == runs.digest(row["result"]))
    _require(runs._revision(cur, p["project"]) == p["revision"] == row["revision"])


def _receipt(cur, proposal, approval=None):
    row = cur.execute("""select *, expires_at > clock_timestamp() as live
        from arex_agent.project_dashboards where run_id=%s for update""", (proposal.plan["run_id"],)).fetchone()
    _require(row and row["plan_hash"] == runs.digest(proposal.plan))
    if approval:
        _require(str(row["decision"]) == approval.decision and row["plan_hash"] == approval.plan_hash
                 and approval.audience == proposal.plan["audience"] and approval.model_id == proposal.model_id
                 and approval.revision == proposal.plan["revision"] and approval.company_id == proposal.plan["company"])
        _require(row["live"] or row["dashboard_id"])
    return row


def _saved(owner, company, proposal, receipt):
    saved = dashboards.get_saved_dashboard(str(receipt["dashboard_id"]), owner, company)
    _require(saved["model_id"] == proposal.model_id and saved["revision"] == 1 and saved["model_version"] == 1
             and saved["owner_id"] == owner and saved["snapshot_sha256"] == receipt["snapshot_hash"]
             and saved["definition"] == proposal.definition and saved["name"] == proposal.plan["name"])
    return dict(dashboard_id=saved["dashboard_id"], revision=1, model_id=proposal.model_id, version=1,
                snapshot_sha256=saved["snapshot_sha256"], company=company)


def _existing(db, owner, company, proposal):
    model = registry._model_row(db, proposal.model_id)
    if not model:
        return None
    _require(model["owner_id"] == owner and model["status"] == "published" and model["current_version"] == 1
             and model["source_project_id"] == proposal.plan["project"]
             and model["source_revision"] == proposal.plan["revision"])
    version = registry.get_version(proposal.model_id, 1, owner, company)
    snapshot = version["snapshot"]
    _require(snapshot["semantic_catalog"] == proposal.catalog and len(snapshot["sources"]) == 1
             and snapshot["sources"][0]["semantic_sha256"] == proposal.plan["data"]
             and snapshot["sources"][0]["source_id"] == proposal.source["source_id"]
             and version["validation"]["origin"] == "arex_sales_aggregate")
    return version["snapshot_sha256"]


def preview(owner, company, rid):
    proposal = _load(owner, company, rid)
    _preview_queries(proposal)
    p = proposal.plan
    with runs._session(owner, company, exclusive=True) as (cur, _):
        _lock(cur, owner, company, proposal)
        existing = _existing(cur.connection, owner, company, proposal)
        cur.execute("""insert into arex_agent.project_dashboards(run_id,decision,plan_hash,expires_at)
            values(%s,%s,%s,clock_timestamp()+interval '10 minutes')
            on conflict(run_id) do update set decision=excluded.decision, expires_at=excluded.expires_at
            where project_dashboards.expires_at<=clock_timestamp() and project_dashboards.dashboard_id is null""",
                    (rid, uuid4(), runs.digest(p)))
        row = _receipt(cur, proposal)
        if row["dashboard_id"]:
            _require(existing == row["snapshot_hash"])
            return {"saved": _saved(owner, company, proposal, row)}
        return dict(name=p["name"], audience=p["audience"], company_id=company, model_id=p["model_id"],
                    revision=p["revision"], model_name=p["model_name"], version=1, reuse=bool(existing),
                    decision=str(row["decision"]), expires_at=row["expires_at"], plan_hash=row["plan_hash"],
                    groups=len(proposal.frame), period=proposal.report["period"],
                    metrics=[m["name"] for m in proposal.catalog["measures"]],
                    widgets=[w["title"] for w in proposal.definition["widgets"]])


def _artifact(proposal):
    data, dtypes, fmt = snapshots._snapshot_artifact(proposal.frame, prefer_parquet=True)
    checksum = hashlib.sha256(data).hexdigest()
    metadata = dict(**proposal.source, filename="Ventas agregadas", source_kind="transformed", version=1,
                    project_revision=proposal.plan["revision"], dataset_id=None, dataset_version=None,
                    dataset_sha256=checksum, artifact_sha256=checksum, dtype_manifest=dtypes, artifact_format=fmt,
                    semantic_sha256=proposal.plan["data"], snapshot_created_at=registry._now())
    return checksum, data, metadata


def _register(cur, scope, owner, company, proposal, artifact):
    # Se valida y publica la proyección cerrada. Nunca materializar el proyecto completo en el registro.
    p, sid = proposal.plan, proposal.source["source_id"]
    created = registry._now()
    validation = dict(origin="arex_sales_aggregate", project_id=p["project"], project_revision=p["revision"],
                      valid=True, blockers=[], warnings=[], mdm_references=[], module_contracts=["dashboard"],
                      counts=dict(sources=1, model_tables=1, measures=len(proposal.catalog["measures"]),
                                  relationships=0, dimensions=2, blockers=0, warnings=0))
    registration = dict(model_id=proposal.model_id, version=1, name=p["model_name"], category="Ventas",
                        published_at=created, published_by=owner, description="Agregados por familia y artículo.")
    snapshot = dict(schema_version=1, model_registry=registration, validation=validation,
                    project=dict(project_id=p["project"], revision=p["revision"], name=p["model_name"],
                                 description=registration["description"], created_at=created, updated_at=created),
                    model=dict(tables=[dict(source_id=sid, classification="fact")]),
                    semantic_catalog=proposal.catalog, relationships=[], pipelines=[], quality_rules=[],
                    sources=[artifact[2]])
    cur.execute("""insert into arex_agent.published_models
        (model_id,scope,owner_id,company_id,source_project_id,name,description,category,status,
         source_revision,created_by,validation)
        values (%s,%s,%s,%s,%s,%s,%s,'Ventas','validated',%s,%s,%s)""",
                (proposal.model_id, scope, owner, company, p["project"], registration["name"],
                 registration["description"], p["revision"], owner, Jsonb(validation)))
    signature = hashlib.sha256(registry._canonical_json(snapshot)).hexdigest()
    registry._store_version(cur.connection, scope, model_id=proposal.model_id, owner_id=owner,
                            actor_id=owner, project_id=p["project"], project_revision=p["revision"],
                            version_id=1, snapshot=snapshot, snapshot_hash=signature, validation=validation,
                            artifacts=[artifact], expected_revision=1, accept_warnings=False)
    return signature


def publish(owner, company, rid, approval):
    proposal = _load(owner, company, rid)
    _require(runs.digest(proposal.plan) == approval.plan_hash)
    _preview_queries(proposal)
    artifact = _artifact(proposal)
    # Primer efecto y recibo. Una interrupción posterior deja una versión exacta recuperable.
    with runs._session(owner, company, exclusive=True) as (cur, scope):
        _lock(cur, owner, company, proposal)
        row = _receipt(cur, proposal, approval)
        signature = _existing(cur.connection, owner, company, proposal)
        if row["model_id"]:
            _require(str(row["model_id"]) == proposal.model_id and row["snapshot_hash"] == signature)
            if row["dashboard_id"]:
                return _saved(owner, company, proposal, row)
        else:
            if not signature:
                signature = _register(cur, scope, owner, company, proposal, artifact)
            cur.execute("""update arex_agent.project_dashboards set model_id=%s,snapshot_hash=%s,
                approved_at=clock_timestamp() where run_id=%s""", (proposal.model_id, signature, rid))
            runs._event(cur, rid, "model_ready")

    # Sin transacción abierta durante pandas. Nunca guardar solo porque el plan sea válido.
    definition = dashboards._validated_definition(proposal.model_id, 1, owner, company, signature, proposal.definition)
    _require(definition == proposal.definition)
    for widget in definition["widgets"]:
        response = dashboards.execute_published_query(proposal.model_id, 1, owner, company, signature, widget["query"])
        _require(response["model"]["snapshot_sha256"] == signature and response["model"]["is_latest"])
        _verify_widget(proposal, widget, response["result"])

    with runs._session(owner, company, exclusive=True) as (cur, scope):
        _lock(cur, owner, company, proposal)
        row = _receipt(cur, proposal, approval)
        _require(_existing(cur.connection, owner, company, proposal) == signature == row["snapshot_hash"])
        if not row["dashboard_id"]:
            saved = dashboards._insert_saved(cur.connection, scope, owner, company, {"model_id": proposal.model_id,
                "owner_id": owner}, proposal.plan["name"], 1, signature, definition)
            cur.execute("""update arex_agent.project_dashboards set dashboard_id=%s,completed_at=clock_timestamp()
                           where run_id=%s""", (saved["dashboard_id"], rid))
            runs._event(cur, rid, "dashboard_ready")
            row = _receipt(cur, proposal)
        return _saved(owner, company, proposal, row)
