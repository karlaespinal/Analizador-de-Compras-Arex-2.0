"""Prueba de transición C → D con el PostgREST del laboratorio local ya en servicio."""
import json
import time
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from postgrest import SyncPostgrestClient

from backend.tests.reconciliation_lab import apply_group, checked_plan


def activate(db, migrations, http, rest, pending, accepted):
    if not __debug__ or db.info.host != "127.0.0.1" or urlsplit(rest).hostname != "127.0.0.1":
        raise RuntimeError("Usa los contenedores locales con aserciones activadas.")
    plan = checked_plan(migrations)
    assert [m["file"][:14] for m in plan if m["group"] == "privacy"] == ["20261222000200", "20261223000100"]
    assert db.execute("select to_regnamespace('arex_privacy') is null").fetchone()[0]
    rpc = rest + "/rpc/obtener_contexto_usuario"
    receipt = rest + "/user_privacy_acceptances"
    block_rpc = rest + "/rpc/arex_usuario_actual_bloqueado"
    assert http.post(block_rpc, headers=pending, json={}).status_code == 200
    assert http.post(rpc, headers=pending, json={}).status_code == 200
    assert http.post(rest + "/rpc/accept_arex_privacy", headers=accepted, json={"p_version": "1.0"}).status_code == 200
    original = http.get(receipt, headers=accepted).json()
    assert len(original) == 1 and original[0]["policy_version"] == "1.0"
    apply_group(db, plan, "privacy")
    started = time.monotonic()
    while time.monotonic() - started < 15:
        if http.get(rest + "/empresas", headers=pending).status_code == 403:
            break
        time.sleep(0.1)
    else:
        raise AssertionError("PostgREST no recargó el control de privacidad.")
    assert http.post(block_rpc, headers=pending, json={}).status_code == 403
    assert http.post(block_rpc, headers=accepted, json={}).status_code == 200
    assert http.post(rpc, headers=pending, json={}).status_code == 403
    print("OK RPC de bloqueo y contexto de Streamlit, sin recibo 403 y con recibo 200")
    assert http.get(receipt, headers=pending).json() == []
    assert http.get(receipt, headers=accepted).json() == original
    assert http.post(rpc, headers=accepted, json={}).status_code == 200
    print("OK transición sin reiniciar PostgREST, RPC pendiente 200 a 403, recibo previo conservado")


def browser_flow(stack, db, client, rest, transport, pending_id, pending, accepted):
    from backend.services import appearance, companies, projected_settings

    def adapter(token):
        return SyncPostgrestClient(rest, headers={"Authorization": "Bearer " + token}, http_client=transport)

    for module in (appearance, companies, projected_settings):
        stack.enter_context(patch.object(module, "_client_for_user", side_effect=adapter))
    status = "/api/v1/privacy/status"
    context = "/api/v1/companies/context"
    projects = "/api/v1/consolidation/projects"
    assert client.get(status, headers=accepted).json()["accepted"]
    assert client.get(context, headers=accepted).status_code == 200
    pending_status = client.get(status, headers=pending)
    assert pending_status.status_code == 200 and not pending_status.json()["accepted"]
    denied = client.get(projects, headers=pending)
    assert denied.status_code == 403 and denied.headers.get("X-AREX-Privacy") == "pending"
    calls, errors = [], []

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname == "esm.sh":
            # El SDK de navegador se sustituye solo para entregar la sesión emitida por Auth local.
            return route.fulfill(content_type="text/javascript", headers={"Access-Control-Allow-Origin": "*"},
                body="""export const createClient = () => ({auth:{
                  getSession:async()=>({data:{session:window.localIdentity}}),
                  onAuthStateChange:()=>({data:{subscription:{}}})
                }})""")
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/config.js":
            return route.fulfill(content_type="text/javascript",
                body="window.AREX_CONFIG={supabaseUrl:'https://arex.test',supabaseAnonKey:'local'}")
        headers = {k: v for k, v in request.headers.items()
                   if k in ("authorization", "x-arex-company", "content-type")}
        response = client.request(request.method, url.path, headers=headers, content=request.post_data_buffer)
        if url.path.startswith("/api/"):
            calls.append((request.method, url.path, response.status_code))
        outgoing = {k: v for k, v in response.headers.items()
                    if k in ("content-type", "cache-control", "x-arex-privacy", "x-arex-request-id")}
        return route.fulfill(status=response.status_code, headers=outgoing, body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page(service_workers="block")
            page.set_default_timeout(12000)
            page.route("**/*", serve)
            page.on("pageerror", lambda _: errors.append("js"))
            page.add_init_script("window.localIdentity=" + json.dumps({
                "user": {"id": pending_id}, "access_token": pending["Authorization"].split()[1]}))
            page.goto("https://arex.test/#/consolidacion-datos")
            box = page.locator(".privacy-dialog input")
            box.wait_for()
            assert calls == [("GET", status, 200)] and not page.locator(".app-shell").count()
            assert page.locator(".privacy-submit").is_disabled()
            box.check()
            page.locator(".privacy-submit").click()
            page.locator(".app-shell").wait_for()
            page.wait_for_function("document.querySelector('.consolidation-panel') !== null")
            for _ in range(100):
                if ("GET", context, 200) in calls and ("GET", projects, 200) in calls:
                    break
                page.wait_for_timeout(100)
            assert calls[1] == ("POST", "/api/v1/privacy/accept", 200)
            for url in (context, projects, "/api/v1/preferences/appearance"):
                assert ("GET", url, 200) in calls, url
            page.reload()
            page.locator(".app-shell").wait_for()
            assert not box.count() and not errors
            assert calls.count(("POST", "/api/v1/privacy/accept", 200)) == 1
            assert all(code < 400 for _, _, code in calls)
        finally:
            browser.close()
    assert db.execute("select count(*) from public.user_privacy_acceptances").fetchone()[0] == 2
    db.execute("update auth.users set banned_until=now()+interval '1 hour' where id=%s", (pending_id,))
    assert client.get(status, headers=pending).status_code in (401, 403)
    assert client.get(projects, headers=pending).status_code in (401, 403)
    assert client.get(context, headers=accepted).status_code == 200
    print("OK Chromium, sesión local, aceptación única, preferencias, empresa, proyectos, recarga y bloqueo")
