"""Prueba con RLS, roles sintéticos y registro real del entorno descartable --f5."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from unittest.mock import patch

from backend.services import dashboard_intelligence as dashboards, model_registry as registry
from backend.services.arex_agent import policy, project_runs as runs, run_dashboards as publication, storage
from backend.tests.arex_f4_lab import rejected


def approval(data):
    return {**{k: data[k] for k in ("decision", "plan_hash", "revision", "audience", "company_id", "model_id", "version")},
            "approve_model": True, "approve_dashboard": True}


def publication_lab(api, db, owner, company, other, second, pid, info, original):
    assert publication.enabled() and db.info.host == "127.0.0.1"
    base = "/api/v1/arex/project-runs/"
    ctx = owner, company

    def post(rid, body=None, cid=company, status=200):
        url = base + rid + ("/dashboard-preview" if body is None else "/dashboard")
        response = api.post(url, json=body, headers={"X-AREX-Company": cid})
        assert response.status_code == status, (status, response.status_code, response.text[:150])
        return response.json()

    def counts():
        return db.execute("""select (select count(*) from arex_agent.published_models),
                             (select count(*) from arex_agent.dashboard_saved_definitions)""").fetchone()

    initial = counts()
    preview = post(original)
    assert preview["audience"] == "company" and not preview["reuse"] and len(preview["widgets"]) == 4
    assert initial == counts()
    with storage.transaction(other, company) as (conn, _):
        assert not conn.execute("select * from arex_agent.project_dashboards where run_id=%s", (original,)).fetchall()
    body = approval(preview)
    _, cap_version = policy.configure(*ctx)
    policy.configure(*ctx, policy.Capabilities(add=False), expected=cap_version)
    post(original, body, status=403)
    policy.configure(*ctx, policy.Capabilities(), expected=cap_version+1)
    post(original, {**body, "approve_model": False}, status=422)
    post(original, {**body, "approve_dashboard": False}, status=422)
    post(original, {**body, "definition": {}}, status=422)
    post(original, {**body, "audience": "personal"}, status=409)
    post(original, {**body, "revision": 2}, status=409)
    post(original, body, cid=second, status=404)
    with rejected(404):
        publication.preview(other, company, original)
    db.execute("update arex_agent.project_dashboards set expires_at=now()-interval '1 second' where run_id=%s", (original,))
    post(original, body, status=409)
    assert initial == counts()
    body = approval(post(original))
    first = post(original, body)
    assert counts() == (initial[0]+1, initial[1]+1)
    saved = dashboards.get_saved_dashboard(first["dashboard_id"], *ctx)
    assert saved["revision"] == 1 and len(saved["definition"]["widgets"]) == 4
    assert post(original)["saved"] == first == post(original, body)
    assert dashboards.get_saved_dashboard(first["dashboard_id"], other, company) == saved
    try:
        dashboards.get_saved_dashboard(first["dashboard_id"], owner, second)
    except dashboards.DashboardIntelligenceError as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("Tablero visible en otra empresa")
    model = registry.get_version(first["model_id"], 1, *ctx)
    source, = model["snapshot"]["sources"]
    aggregate, _ = registry.get_published_source(first["model_id"], 1, source["source_id"], other, company)
    assert list(aggregate) == ["family", "article", "lines", "net", "expense"] and len(aggregate) == 4
    assert "DATO_PRIVADO" not in str(model) and "Cliente" not in str(model)
    try:
        registry.begin_validation(first["model_id"], *ctx, owner, model["model"]["revision"])
    except registry.ModelRegistryError as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("Se permitió sustituir agregados por el proyecto completo")
    print("F5 OK aprobación explícita, caducidad, visibilidad, agregados y conservación de fuentes", flush=True)

    rid = info["id"]
    proposal = post(rid)
    consent = approval(proposal)
    assert proposal["groups"] == 3
    post(rid, body, status=409)
    execute = dashboards.execute_published_query
    def discrepancy(*args, **kwargs):
        response = deepcopy(execute(*args, **kwargs))
        if args[5]["share_scope"] == "parent":
            output = response["result"]
            output["records"][0][output["share"]["column"]] = "99.123456"
        return response

    with patch.object(dashboards, "execute_published_query", side_effect=discrepancy):
        post(rid, consent, status=409)
    assert counts() == (initial[0]+2, initial[1]+1)
    assert post(rid)["reuse"]
    def interrupted(*args, **kwargs):
        insert(*args, **kwargs)
        raise storage.StorageError("Simulación de interrupción", 503)
    insert = dashboards._insert_saved
    with patch.object(dashboards, "_insert_saved", side_effect=interrupted):
        post(rid, consent, status=503)
    assert counts() == (initial[0]+2, initial[1]+1)
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda _: post(rid, consent), range(2)))
    assert results[0] == results[1] == post(rid)["saved"]
    assert counts() == (initial[0]+2, initial[1]+2)
    assert dashboards.get_saved_dashboard(first["dashboard_id"], *ctx) == saved
    final = results[0]
    reopened = dashboards.get_saved_dashboard(final["dashboard_id"], *ctx)
    expected = publication._compose(info, *ctx)
    for widget in reopened["definition"]["widgets"]:
        output = execute(final["model_id"], 1, *ctx, final["snapshot_sha256"], widget["query"])
        publication._verify_widget(expected, widget, output["result"])
    db.execute("update arex_agent.published_models set status='stale' where model_id=%s", (final["model_id"],))
    post(rid, consent, status=409)
    assert counts() == (initial[0]+2, initial[1]+2)
    assert dashboards.get_saved_dashboard(first["dashboard_id"], *ctx) == saved
    print("F5 OK discrepancia bloqueada, rollback, concurrencia, reapertura de cuatro widgets y tablero previo intacto", flush=True)


def browser_check(page, errors):
    page.get_by_role("button", name="Preparar Dashboard").click()
    confirm = page.get_by_role("button", name="Confirmar y crear Dashboard")
    confirm.wait_for()
    assert confirm.is_disabled()
    boxes = page.locator(".arex-publication input[type=checkbox]")
    boxes.nth(0).check()
    assert confirm.is_disabled()
    boxes.nth(1).check()
    confirm.click()
    page.get_by_role("button", name="Abrir Dashboard").click()
    page.evaluate("""async () => {
        const {renderDashboard} = await import('/js/modules/dashboard.js')
        renderDashboard(document.querySelector('main'), 'qa')
    }""")
    cards = page.locator(".dashboard-intelligence-result-card")
    metric = page.locator(".dashboard-intelligence-kpi-item strong").first
    metric.wait_for()
    assert len(cards.all()) == 4 and float(metric.inner_text()) == 50
    assert page.locator(".dashboard-intelligence-result-card .dashboard-intelligence-column-bar").count() >= 1
    # Resolver la respuesta 001 después de 002, incluso si el transporte ignora la cancelación.
    page.evaluate("""() => {
        const native = window.fetch
        window.fetch = async (url, options) => {
          if (String(url).endsWith('/query') && options.body.includes('"001"') && !window.held) {
            const signal = options.signal
            const response = await native(url, {...options, signal: undefined})
            await new Promise(resolve => {window.held = resolve})
            window.wasAborted = signal.aborted
            return response
          }
          return native(url, options)
        }
    }""")
    page.locator('[name="filter-dimension"]').select_option('article')
    page.locator('[name="filter-value"]').fill("001")
    page.get_by_role("button", name="Agregar filtro compartido").click()
    page.wait_for_function("typeof window.held === 'function'")
    assert not cards.count()
    page.locator('[name="filter-value"]').fill("002")
    page.get_by_role("button", name="Agregar filtro compartido").click()
    metric.wait_for()
    assert float(metric.inner_text()) == 30
    page.evaluate("window.held()")
    page.wait_for_function("window.wasAborted === true")
    assert float(metric.inner_text()) == 30 and cards.count() == 4
    page.locator("button.dashboard-intelligence-filter-chip").click()
    page.wait_for_function("Number(document.querySelector('.dashboard-intelligence-kpi-item strong')?.textContent)===50")
    assert not errors, errors[:1]
    print("F5 OK Chromium, doble consentimiento, navegación, cuatro widgets y cambios rápidos 50 > 30 > 50", flush=True)
