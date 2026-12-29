"""Validación exclusiva del contenedor efímero creado por privacy_local_lab --f4."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import json
import os
import subprocess
import sys
from time import sleep
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.arex import ProjectRunRequest
from backend.security import get_current_user
from backend.services.arex_agent import policy, project_runs as runs, providers, storage
from backend.services.consolidation import projects
from backend.services.consolidation.storage import semantic_fingerprint
from backend.tests.test_arex_project_preview import setup_project
from backend.tests.test_arex_sales_analysis import transactions


@contextmanager
def rejected(code):
    try:
        yield
    except (runs.RunError, storage.StorageError) as exc:
        assert exc.status_code == code, exc.status_code
    else:
        raise AssertionError("Se esperaba rechazo")


def exercise_semantic_measure_governance(db, owner, other, first, second, pid, source_id):
    def reload_catalog(actor=owner, company=first):
        with projects._lock:
            projects._projects.pop(pid, None)
        return projects.get_semantic_catalog(pid, actor, company)

    root = {
        "temporary_measure_id": "arex_ephemeral_root",
        "name": "Ventas netas aprobadas",
        "description": "Suma de ventas netas.",
        "business_definition": "Suma de ventas netas registrada en la fuente autorizada.",
        "source_id": source_id,
        "expression": 'SUM(COL("Venta_Neta"))',
        "unit": "USD",
        "currency": "USD",
        "aggregation_type": "additive",
    }
    initial_revision = reload_catalog()["revision"]
    child = """from backend.services.consolidation import projects
import sys
pid, owner, company, revision, source_id = sys.argv[1:]
item = {"temporary_measure_id":"arex_ephemeral_root", "name":"Ventas netas aprobadas",
        "description":"Suma de ventas netas.",
        "business_definition":"Suma de ventas netas registrada en la fuente autorizada.",
        "source_id":source_id, "expression":"SUM(COL(\\\"Venta_Neta\\\"))",
        "unit":"USD", "currency":"USD", "aggregation_type":"additive"}
try:
    result = projects.approve_semantic_measures(pid, owner, company, [item], int(revision))
    print("saved:" + str(result["revision"]))
except projects.ConsolidationError as exc:
    print("rejected:" + str(exc.status_code))"""

    def approve_in_process(_):
        result = subprocess.run(
            [sys.executable, "-B", "-c", child, pid, owner, first, str(initial_revision), source_id],
            capture_output=True, text=True, timeout=60, check=True,
        )
        return result.stdout.strip()

    with ThreadPoolExecutor(2) as workers:
        outcomes = list(workers.map(approve_in_process, range(2)))
    assert sum(value.startswith("saved:") for value in outcomes) == 1, outcomes
    assert sum(value == "rejected:409" for value in outcomes) == 1, outcomes

    saved = reload_catalog()
    assert saved["revision"] == initial_revision + 1
    parent, = [item for item in saved["catalog"]["measures"] if item["name"] == root["name"]]
    assert parent["measure_id"] != root["temporary_measure_id"]
    assert parent["governance"]["approval_status"] == "approved"
    assert parent["governance"]["certification_status"] == "not_certified"
    assert parent["governance"]["version"] == 1

    revision = saved["revision"]
    updated_item = {
        "measure_id": parent["measure_id"],
        "expected_measure_version": 1,
        **{key: value for key, value in root.items() if key != "temporary_measure_id"},
        "description": "Versión revisada de ventas netas.",
        "business_definition": "Suma revisada de ventas netas de la fuente autorizada.",
    }
    stale = False
    try:
        projects.approve_semantic_measures(pid, owner, first, [updated_item], revision - 1)
    except projects.ConsolidationError as exc:
        stale = exc.status_code == 409
    assert stale

    invalid_item = {**updated_item, "expression": 'SUM(COL("No existe"))'}
    try:
        projects.approve_semantic_measures(pid, owner, first, [invalid_item], revision)
    except projects.ConsolidationError as exc:
        assert exc.status_code == 422
    else:
        raise AssertionError("Una fórmula inválida se guardó parcialmente")
    unchanged = reload_catalog()
    assert unchanged["revision"] == revision
    assert next(item for item in unchanged["catalog"]["measures"]
                if item["measure_id"] == parent["measure_id"])["governance"]["version"] == 1

    updated = projects.approve_semantic_measures(pid, owner, first, [updated_item], revision)
    revised = next(item for item in updated["catalog"]["measures"]
                   if item["measure_id"] == parent["measure_id"])
    assert revised["governance"]["version"] == 2
    assert [item["version"] for item in revised["governance"]["history"]] == [1]

    dependent = {
        "temporary_measure_id": "arex_ephemeral_dependent",
        "name": "Ventas vinculadas",
        "description": "Referencia gobernada a ventas netas.",
        "business_definition": "Indicador dependiente para verificar el ciclo de vida.",
        "source_id": source_id,
        "expression": f'MEASURE("{parent["measure_id"]}")',
        "unit": "USD",
        "currency": "USD",
        "aggregation_type": "additive",
    }
    dependent_saved = projects.approve_semantic_measures(
        pid, owner, first, [dependent], updated["revision"],
    )
    child_measure, = [item for item in dependent_saved["catalog"]["measures"]
                      if item["name"] == dependent["name"]]
    assert child_measure["dependencies"] == [parent["measure_id"]]
    try:
        projects.archive_approved_semantic_measure(
            pid, owner, first, parent["measure_id"], 2, dependent_saved["revision"],
        )
    except projects.ConsolidationError as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("Se archivó una medida con una dependencia activa")

    archived_child = projects.archive_approved_semantic_measure(
        pid, owner, first, child_measure["measure_id"], 1, dependent_saved["revision"],
    )
    archived_parent = projects.archive_approved_semantic_measure(
        pid, owner, first, parent["measure_id"], 2, archived_child["revision"],
    )
    catalog = reload_catalog()
    archived = {item["measure_id"]: item for item in catalog["catalog"]["measures"]}
    assert archived[parent["measure_id"]]["governance"]["lifecycle_status"] == "archived"
    assert archived[parent["measure_id"]]["governance"]["version"] == 3
    assert archived[child_measure["measure_id"]]["governance"]["lifecycle_status"] == "archived"
    assert catalog["revision"] == archived_parent["revision"]

    inspector = """import json, sys
from backend.services.consolidation import projects
catalog = projects.get_semantic_catalog(*sys.argv[1:])
measure = next(item for item in catalog["catalog"]["measures"] if item["name"] == "Ventas netas aprobadas")
print(json.dumps({"revision":catalog["revision"], "status":measure["governance"]["lifecycle_status"],
                  "version":measure["governance"]["version"]}))"""
    reopened = subprocess.run(
        [sys.executable, "-B", "-c", inspector, pid, owner, first],
        capture_output=True, text=True, timeout=60, check=True,
    )
    assert json.loads(reopened.stdout) == {
        "revision": archived_parent["revision"], "status": "archived", "version": 3,
    }

    for actor, company in ((other, first), (owner, second)):
        reload_catalog()
        with storage.transaction(actor, company) as (conn, _):
            assert not conn.execute(
                "select id from arex_agent.consolidation_projects where id=%s", (pid,),
            ).fetchall()
        try:
            projects.get_semantic_catalog(pid, actor, company)
        except projects.ConsolidationError as exc:
            assert exc.status_code == 404
        else:
            raise AssertionError("El catálogo gobernado quedó visible fuera de su empresa/propietario")

    reload_catalog()
    membership = db.execute(
        "select eu.rol_id, r.id from public.empresa_usuarios eu join public.roles r on r.id=eu.rol_id "
        "where eu.usuario_id=%s and eu.empresa_id=%s", (owner, first),
    ).fetchone()
    standard_role = db.execute("select id from public.roles where codigo='usuario_estandar'").fetchone()[0]
    db.execute("update public.empresa_usuarios set rol_id=%s where usuario_id=%s and empresa_id=%s",
               (standard_role, owner, first))
    with storage.transaction(owner, first) as (conn, _):
        try:
            changed = conn.execute(
                "update arex_agent.consolidation_projects set metadata=metadata where id=%s returning id",
                (pid,),
            ).fetchall()
        except psycopg.errors.InsufficientPrivilege:
            changed = []
        assert not changed
    db.execute("update public.empresa_usuarios set rol_id=%s where usuario_id=%s and empresa_id=%s",
               (membership[0], owner, first))
    assert reload_catalog()["revision"] == archived_parent["revision"]
    print("OK medidas gobernadas: CAS concurrente, rollback, recuperación, versiones, dependencias, archivo y RLS", flush=True)


def exercise(db, owner, other):
    assert runs.enabled() and db.info.host == "127.0.0.1"
    db.execute(Path(__file__).with_name("arex_f4_local.sql").read_text(encoding="utf8"))
    draft_migration = (Path(__file__).resolve().parents[2] / "supabase" / "migrations"
                       / "20261228000100_consolidation_indicator_drafts.sql")
    db.execute(draft_migration.read_text(encoding="utf8"))
    def company(uid):
        return str(db.execute("select empresa_id from public.empresa_usuarios where usuario_id=%s", (uid,)).fetchone()[0])
    first, second = company(owner), company(other)
    assert first != second
    for cid, user in [(first, other), (second, owner)]:
        db.execute("insert into public.empresa_usuarios(empresa_id,usuario_id,rol_id) "
                   "select %s,%s,id from public.roles where codigo='analista'", (cid, user))
    ctx = owner, first
    frames = transactions()
    old = [semantic_fingerprint(frame) for frame in frames]
    ref = setup_project(*ctx, *frames)
    pid = ref["project_id"]
    saved = projects.persist_project(pid, *ctx)
    ref.update(storage_mode="persistent", revision=saved["version"])
    def plan(**kw):
        return ProjectRunRequest(project=ref, company_id=first, request_id=str(uuid4()), **kw)

    def new(**kwargs):
        return runs.create(*ctx, plan(**kwargs))[0]

    def snapshots():
        with storage.transaction(*ctx) as (conn, _):
            return conn.execute("select source_id,metadata,artifact from arex_agent.consolidation_sources "
                                "where project_id=%s order by source_id", (pid,)).fetchall()

    before = snapshots()
    request = plan()
    with ThreadPoolExecutor(2) as workers:
        pairs = list(workers.map(lambda _: runs.create(*ctx, request), range(2)))
        rid = pairs[0][0]
        assert pairs[1][0] == rid and sum(p[1] for p in pairs) == 1
        tickets = list(workers.map(lambda _: runs.claim(*ctx, rid), range(2)))
    assert sum(bool(t) for t in tickets) == 1
    ticket = next(t for t in tickets if t)
    with rejected(409):
        runs.create(*ctx, ProjectRunRequest(**{**request.model_dump(), "sales_options": {"family": "A"}}))
    assert runs.renew(*ctx, rid, ticket)
    assert runs.finish(*ctx, rid, ticket, *runs._work(*ctx, rid, ticket))
    # Simular caída entre reserva y confirmación del segundo paso.
    expired = runs.claim(*ctx, rid)
    assert expired["step"] == 1
    db.execute("update arex_agent.project_runs set lease_until=clock_timestamp()-interval '1 second' where id=%s", (rid,))
    assert not runs.renew(*ctx, rid, expired)
    # Un intérprete nuevo recupera el proyecto desde snapshots sin objetos Python del proceso anterior.
    child = """from backend.services.arex_agent import project_runs as r
import sys
assert r.enabled()
r.consume(*sys.argv[1:],resume=True)
print(r.inspect_run(*sys.argv[1:])['status'])"""
    with ThreadPoolExecutor(2) as workers:
        def worker(_):
            p = subprocess.run([sys.executable, "-B", "-c", child, *ctx, rid], capture_output=True, timeout=100)
            assert p.returncode == 0, p.stderr[-240:]
        list(workers.map(worker, range(2)))
    state = runs.inspect_run(*ctx, rid)
    assert state["status"] == "completed", state["events"]
    assert state["result"]["analysis"]["total"]["sales"] == "715.00"
    assert [x["code"] for x in state["events"]] == ["queued", "sources", "sources_verified", "sales", "recovering", "completed"]
    assert len(runs.inspect_run(*ctx, rid, after=4)["events"]) == 2
    assert not runs.finish(*ctx, rid, expired, "ok", {"invalid": True})
    assert runs.cancel(*ctx, rid) == "completed"
    assert runs.create(*ctx, request) == (rid, False)
    print("OK idempotencia concurrente, reservas, dos procesos nuevos, recuperación y confirmación única", flush=True)

    for actor, scope in [(owner, second), (other, first), (owner, None)]:
        with rejected(404):
            runs.inspect_run(actor, scope, rid)
        with storage.transaction(actor, scope) as (conn, _):
            assert not conn.execute("select * from arex_agent.project_run_events where run_id=%s", (rid,)).fetchall()
            assert not conn.execute("update arex_agent.project_runs set attempt=1 where id=%s returning id", (rid,)).fetchall()
        with rejected(403):
            with storage.transaction(actor, scope) as (conn, _):
                conn.execute("insert into arex_agent.project_run_events values(%s,100,1,1,'test',now())", (rid,))
    with storage.transaction(*ctx) as (conn, _):
        assert conn.execute("select current_user,rolsuper,rolbypassrls from pg_roles where rolname=current_user").fetchone() == (
            "arex_agent_runtime", False, False)
        assert not conn.execute("select has_table_privilege(current_user,'arex_agent.project_runs','delete')").fetchone()[0]
        assert conn.execute("select count(*) from arex_agent.project_runs where id=%s", (rid,)).fetchone()[0] == 1
    with rejected(403):
        with storage.transaction(*ctx) as (conn, _):
            conn.execute("update arex_agent.project_runs set revision=7 where id=%s", (rid,))
    with rejected(403):
        with storage.transaction(other, first) as (conn, scope):
            conn.execute("""insert into arex_agent.project_runs(id,actor,scope,project_id,revision,request_id,plan,digest)
                         values(%s,%s,%s,%s,1,%s,'{}','test')""", (uuid4(),other,scope,pid,uuid4()))
    print("OK RLS con dos actores y empresas, sesión personal, INSERT, SELECT, UPDATE y privilegios", flush=True)

    cancelled = new()
    token = runs.claim(*ctx, cancelled)
    assert runs.cancel(*ctx, cancelled) == "cancelled"
    assert not runs.finish(*ctx, cancelled, token, "ok", "late")
    assert not runs.claim(*ctx, cancelled, resume=True)
    voice = new(channel="voz", voice_provider="gemini")
    providers.save_key(owner, "gemini", "SYNTHETIC_PRIVATE_TEST", "")
    token = runs.claim(*ctx, voice)
    providers.remove_key(owner, "gemini")
    assert not runs.finish(*ctx, voice, token, "ok", "late")
    assert runs.inspect_run(*ctx, voice)["status"] == "waiting_key"
    providers.save_key(owner, "gemini", "SYNTHETIC_PRIVATE_TEST", "")
    runs.consume(*ctx, voice, resume=True)
    assert runs.inspect_run(*ctx, voice)["status"] == "completed"
    providers.remove_key(owner, "gemini")
    raw = db.execute("select row_to_json(r)::text from arex_agent.project_runs r").fetchall()
    assert all("SYNTHETIC_PRIVATE_TEST" not in text and "DATO_PRIVADO" not in text for text, in raw)
    denied = new()
    token = runs.claim(*ctx, denied)
    policy.configure(*ctx, policy.Capabilities(query=False), expected=0)
    assert not runs.finish(*ctx, denied, token, "ok", "late")
    with rejected(403):
        runs.inspect_run(*ctx, rid)
    policy.configure(*ctx, policy.Capabilities(), expected=1)
    assert runs.inspect_run(*ctx, denied)["status"] == "waiting_permission"
    runs.cancel(*ctx, denied)
    blocked = new()
    token = runs.claim(*ctx, blocked)
    db.execute("update public.empresa_usuarios set activo=false where usuario_id=%s and empresa_id=%s", ctx)
    with rejected(403):
        runs.finish(*ctx, blocked, token, "ok", "late")
    with rejected(403):
        runs.inspect_run(*ctx, rid)
    db.execute("update public.empresa_usuarios set activo=true where usuario_id=%s and empresa_id=%s", ctx)
    runs.cancel(*ctx, blocked)
    print("OK cancelación, pérdida y reposición de clave sintética, revocación, sin secretos ni filas", flush=True)

    transient = new()
    with patch.object(runs, "_work", side_effect=storage.StorageError("synthetic", 503)) as work:
        runs.consume(*ctx, transient)
        assert work.call_count == 3
    failure = runs.inspect_run(*ctx, transient)
    assert failure["status"] == "failed" and not failure["can_resume"]
    assert [e["code"] for e in failure["events"]].count("retry") == 2
    quota = [new() for _ in range(6)]
    with rejected(429):
        new()
    for job in quota:
        runs.cancel(*ctx, job)
    print("OK tope de seis pendientes y de dos reintentos con espera creciente", flush=True)

    base = "/api/v1/arex/project-runs"
    headers = {"X-AREX-Company": first}
    with patch.dict(app.dependency_overrides, {get_current_user: lambda: {"id": owner}}), \
            patch("backend.api.routes.arex_runs.verify_projected_company_write"), TestClient(app) as api:
        body = plan(sales_options={"articles": ["001", "002", "003"], "as_of": "2025-03-10"}).model_dump()
        assert api.post(base, json=body).status_code == 403
        start = api.post(base, json=body, headers=headers)
        assert start.status_code == 202, start.text[:140]
        url = start.headers["Location"]
        assert api.post(base, json=body, headers=headers).json()["id"] == start.json()["id"]
        for _ in range(150):
            response = api.get(url, headers=headers)
            assert response.status_code == 200, response.status_code
            if response.json()["status"] in runs.TERMINAL:
                break
            sleep(.1)
        info = response.json()
        assert info["status"] == "completed", {"start": start.json(), "state": info["status"],
                                                "step": info["step"], "events": info["events"]}
        assert "no-store" in response.headers["cache-control"]
        assert info["result"]["analysis"]["total"]["sales"] == "100.00"
        assert api.get(url + "?after=" + str(info["sequence"]), headers=headers).json()["events"] == []
        assert api.post(url+"/resume", headers=headers).status_code == 409
        assert api.get(base+"?project_id="+pid, headers=headers).json()["enabled"]
        assert api.get(url, headers={"X-AREX-Company": second}).status_code == 404
        assert api.post(base+"/"+new()+"/cancel", headers=headers).json()["status"] == "cancelled"
        recover_id = new()
        ticket = runs.claim(*ctx, recover_id)
        recovery = base + "/" + recover_id
        assert api.post(recovery+"/resume", headers=headers).status_code == 409
        db.execute("update arex_agent.project_runs set lease_until=clock_timestamp()-interval '1 second' where id=%s",
                   (recover_id,))
        assert api.post(recovery+"/resume", headers=headers).status_code == 202
        for _ in range(120):
            if runs.inspect_run(*ctx, recover_id)["status"] == "completed":
                break
            sleep(.1)
        assert runs.inspect_run(*ctx, recover_id)["status"] == "completed"
        assert not runs.finish(*ctx, recover_id, ticket, "ok", "late")
        print("OK reanudación HTTP autenticada tras vencimiento y rechazo de confirmación tardía", flush=True)
        if os.getenv("AREX_F5_LOCAL") == "1":
            from backend.tests.arex_f5_lab import publication_lab
            db.execute(Path(__file__).with_name("arex_f5_local.sql").read_text(encoding="utf8"))
            with patch("backend.api.routes.dashboard.verify_projected_company"):
                _browser(api, owner, first, pid)
            publication_lab(api, db, owner, first, other, second, pid, info, rid)
        else:
            _browser(api, owner, first, pid)
    assert before == snapshots()
    for sid, expected in zip(ref["source_ids"], old):
        with projects.access_source(pid, sid, *ctx) as (_, frame):
            assert semantic_fingerprint(frame) == expected
    print("OK FastAPI 202, seguimiento, filtros, resultado, fuentes y snapshots originales intactos", flush=True)
    changed = new()
    ticket = runs.claim(*ctx, changed)
    db.execute("update arex_agent.consolidation_projects set revision=revision+1 where id=%s", (pid,))
    assert not runs.finish(*ctx, changed, ticket, "ok", "late")
    assert runs.inspect_run(*ctx, rid)["result"] is None
    assert runs.inspect_run(*ctx, changed)["status"] == "stale"
    if os.getenv("AREX_F5_LOCAL") == "1":
        from backend.services.arex_agent import run_dashboards
        with rejected(409):
            run_dashboards.preview(*ctx, rid)
    print("OK bloqueo de resultados obsoletos", flush=True)
    env = dict(os.environ, AREX_CONSOLIDATION_INTEGRATION_TESTS="1", AREX_CONSOLIDATION_TEST_OWNER_ID=owner,
               AREX_CONSOLIDATION_TEST_COMPANY_ID=first, AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID=second,
               AREX_CONSOLIDATION_TEST_DATABASE_URL=os.environ["AREX_AGENT_DATABASE_URL"])
    subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    "backend/tests/test_consolidation_postgres_integration.py", "--tb=short"], env=env, check=True)
    exercise_semantic_measure_governance(db, owner, other, first, second, pid, ref["source_ids"][0])


def _browser(api, owner, first, pid):
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright

    root = Path(__file__).resolve().parents[2] / "frontend/native"
    requests, errors = [], []

    def intercept(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path == "/api/v1/companies/context":
            route.fulfill(json={"companies": [{"id": first, "nombre": "Empresa QA"}]})
        elif url.path.startswith(("/api/v1/arex/project-runs", "/api/v1/dashboard/")):
            assert request.headers["x-arex-company"] == first
            if request.method == "POST":
                requests.append(url.path)
            response = api.request(request.method, url.path + ("?" + url.query if url.query else ""),
                                   content=request.post_data_buffer,
                                   headers={"Content-Type": "application/json", "X-AREX-Company": first})
            route.fulfill(status=response.status_code, body=response.content, content_type="application/json")
        elif url.path.startswith("/js/"):
            target = (root / url.path.lstrip("/")).resolve()
            assert target.is_relative_to(root)
            route.fulfill(path=target, content_type="text/javascript")
        else:
            route.fulfill(content_type="text/html", body="<main></main>")

    project = projects.get_project(pid, owner, first)
    snapshot = projects.get_model_registry_project_snapshot(pid, owner, first)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", intercept)
        page.set_default_timeout(8000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        def open_panel():
            page.goto("http://localhost/")
            page.evaluate("""async ([owner, company, project, sources]) => {
              const {setActiveCompanyId} = await import('/js/services/active-company.js')
              const {setDatasetOwner} = await import('/js/services/active-dataset.js')
              const {syncPreview, previewPanel} = await import('/js/modules/consolidation-preview.js')
              setDatasetOwner(owner)
              setActiveCompanyId(company)
              const current = {companyId:company, scope:JSON.stringify([owner,company]), accessToken:'qa',
                project, sources, projectId:project.project_id, analyticsRevision:1, modelRevision:1, processingRevision:1}
              syncPreview(current)
              document.querySelector('main').append(previewPanel(current, () => {}))
            }""", [owner, first, project, snapshot["sources"]])
            page.get_by_role("button", name="Indicadores de ventas").click()

        try:
            open_panel()
            page.locator('input[name="sales-articles"]').fill("001, 002")
            page.locator('input[name="sales-as_of"]').fill("2025-03-10")
            page.get_by_role("button", name="Ejecutar en segundo plano").click()
            page.locator(".arex-runs tfoot").get_by_text("50,00", exact=True).first.wait_for()
            open_panel()
            page.locator(".arex-runs tfoot").get_by_text("50,00", exact=True).first.wait_for()
            assert requests == ["/api/v1/arex/project-runs"] and not errors
            print("OK Chromium, ejecución, cierre y reapertura de la ficha sin nueva ejecución", flush=True)
            if os.getenv("AREX_F5_LOCAL") == "1":
                from backend.tests.arex_f5_lab import browser_check
                browser_check(page, errors)
        finally:
            browser.close()
