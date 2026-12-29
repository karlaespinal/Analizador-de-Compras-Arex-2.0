"""Verificación del frontend real con identidad y respuestas simuladas, sin tráfico externo."""
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

NATIVE = Path(__file__).resolve().parents[2] / "frontend/native"


def test_gate_browser(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    accepted = set()
    errors = []
    state = {"fail": "status"}
    calls = []
    held = {}

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.hostname == "esm.sh":
            return route.fulfill(content_type="text/javascript", headers={"Access-Control-Allow-Origin": "*"}, body="""
              export function createClient() {
                let changed
                const session = id => id ? {user:{id}, access_token:id} : null
                window.switchUser = id => changed('SIGNED_IN',session(id))
                return {auth:{
                  getSession: async()=>{
                    if (sessionStorage.getItem('delayAuth')) {
                      sessionStorage.removeItem('delayAuth')
                      await new Promise(resolve=>{window.resumeSession=resolve})
                    }
                    return {data:{session:session(window.identity)}}
                  },
                  onAuthStateChange(fn){changed=fn;return {data:{subscription:{}}}},
                  signOut:async()=>{changed('SIGNED_OUT',null);return {}}
                }}
              }
            """)
        if url.hostname != "arex.test":
            return route.abort()
        if path == "/config.js":
            if state.get("missing_config"):
                return route.fulfill(status=503, body="Service Unavailable")
            return route.fulfill(content_type="text/javascript", body="window.AREX_CONFIG={supabaseUrl:'https://arex.test',supabaseAnonKey:'fake'}")
        if path.startswith("/api/"):
            user = request.headers.get("authorization", "").removeprefix("Bearer ")
            calls.append((user, path))
            if path in held:
                held[path] = route
                return
            if path == "/api/v1/data/sources" and state["fail"] in ("role", "pending"):
                headers = {"X-AREX-Privacy": "pending"} if state["fail"] == "pending" else {}
                return route.fulfill(status=403, headers=headers, json={"detail": "Acceso denegado"})
            if path.startswith("/api/v1/privacy/"):
                if state["fail"] == path.split("/")[-1]:
                    return route.fulfill(status=503, headers={"X-AREX-Request-ID": "a" * 32}, json={"detail": "offline"})
                if state["fail"] in (401, 403):
                    return route.fulfill(status=state["fail"], json={"detail": "private-example"})
                if request.method == "POST":
                    assert request.post_data_json == {"accepted": True, "policy_version": "1.0"}
                    accepted.add(user)
                return route.fulfill(json={"accepted": user in accepted, "policy_version": "1.0",
                    "accepted_at": "2026-12-22T12:00:00Z" if user in accepted else None})
            return route.fulfill(json={"companies": [], "status": "ok"})
        file = (NATIVE / (path.lstrip("/") or "index.html")).resolve()
        if file.is_relative_to(NATIVE) and file.is_file() and file.suffix in (".html", ".js", ".css"):
            return route.fulfill(path=file, content_type={".html": "text/html", ".js": "text/javascript", ".css": "text/css"}[file.suffix])
        return route.abort()

    with pw.sync_playwright() as engine:
        browser = engine.chromium.launch()
        def open_page(identity, width, height, dark):
            page = browser.new_page(viewport={"width": width, "height": height})
            page.set_default_timeout(6000)
            page.route("**/*", serve)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.add_init_script("window.identity=" + json.dumps(identity) +
                                 (";localStorage.setItem('arex-native-theme','dark')" if dark else ""))
            page.goto("https://arex.test/#/dashboard")
            return page

        state["missing_config"] = True
        guest = open_page(None, 1280, 940, True)
        retry = guest.get_by_role("button", name="Reintentar")
        retry.wait_for()
        assert not guest.locator(".auth-form, .app-shell").count()
        assert "config.js" not in guest.locator(".auth-feedback").inner_text()
        state["missing_config"] = False
        retry.click()
        guest.locator(".auth-form .auth-submit").wait_for()
        guest.close()

        page = open_page("first", 1280, 940, True)
        page.locator(".privacy-error").wait_for()
        assert not page.locator(".app-shell").count()
        assert "a" * 32 in page.locator(".privacy-error").inner_text()
        for status, text in [(401, "sesión ha caducado"), (403, "autorizar el acceso")]:
            state["fail"] = status
            page.get_by_text("Reintentar", exact=True).click()
            page.locator(".privacy-error").filter(has_text=text).wait_for()
            assert "private-example" not in page.locator(".privacy-error").inner_text()
            assert not page.locator(".app-shell").count()
        state["fail"] = "accept"
        page.get_by_text("Reintentar", exact=True).click()
        box = page.locator(".privacy-dialog input")
        box.wait_for()
        button = page.locator(".privacy-submit")
        assert button.is_disabled()
        page.keyboard.press("Escape")
        page.mouse.click(2, 2)
        page.evaluate("location.hash='#/usuarios'")
        page.wait_for_timeout(300)
        assert box.is_visible() and not page.locator(".app-shell").count()
        assert all(path.startswith("/api/v1/privacy/") for _, path in calls)
        assert page.evaluate("document.activeElement.closest('dialog') !== null")
        page.screenshot(path=tmp_path / "privacidad-oscuro.png")
        box.focus()
        page.keyboard.press("Space")
        button.click()
        page.locator(".privacy-error").wait_for()
        assert box.is_visible() and not accepted
        state["fail"] = ""
        button.click()
        page.locator(".app-shell").wait_for()
        assert accepted == {"first"} and not box.count()
        # Simulate a slow startup. No protected content before privacy approval,
        # then open the dashboard even while appearance is still in flight.
        privacy = "/api/v1/privacy/status"
        appearance = "/api/v1/preferences/appearance"
        held.update({privacy: None, appearance: None})
        page.evaluate("sessionStorage.setItem('delayAuth','1')")
        page.reload()
        page.wait_for_function("typeof window.resumeSession === 'function'")
        assert not page.locator("#app > *").count()
        assert page.locator("#app").get_attribute("aria-busy") == "true"
        assert held[privacy] is None and held[appearance] is None
        with page.expect_request("**" + privacy):
            page.evaluate("window.resumeSession()")
        assert not page.locator(".startup-state, .auth-page, .privacy-screen, .app-shell").count()
        assert held[appearance] is None
        with page.expect_request("**" + appearance):
            held.pop(privacy).fulfill(json={"accepted": True, "policy_version": "1.0",
                                           "accepted_at": "2026-12-22T12:00:00Z"})
        page.locator(".app-shell").wait_for(timeout=2500)
        assert not page.locator(".startup-state, .privacy-screen").count()
        page.evaluate("async () => (await import('/js/services/appearance.js')).setAppearanceDraft({base_size_px: 18})")
        with page.expect_response("**" + appearance):
            held.pop(appearance).fulfill(json={"base_size_px": 12})
        assert page.evaluate("document.documentElement.style.getPropertyValue('--arex-font-base')") == "18px"
        page.context.clear_cookies()
        page.evaluate("localStorage.clear();sessionStorage.clear()")
        page.reload()
        page.locator(".app-shell").wait_for()
        assert not box.count()
        second = open_page("first", 390, 844, False)
        second.locator(".app-shell").wait_for()
        assert not second.locator("dialog[open]").count()
        probe = """async token => {
          const {requestApi} = await import('/js/services/api-client.js')
          try { await requestApi('/api/v1/data/sources', {token}) }
          catch (error) { return error.status }
        }"""
        state["fail"] = "role"
        assert second.evaluate(probe, "first") == 403
        assert second.locator(".app-shell").count() == 1
        state["fail"] = "pending"
        assert second.evaluate(probe, "stale-session") == 403
        assert second.locator(".app-shell").count() == 1
        accepted.clear()  # Simula un estado pendiente con la pestaña abierta.
        assert second.evaluate(probe, "first") == 403
        second.locator(".privacy-dialog input").wait_for()
        assert not second.locator(".app-shell").count()
        state["fail"] = ""
        second.locator(".privacy-dialog input").check()
        second.locator(".privacy-submit").click()
        second.locator(".app-shell").wait_for()
        second.evaluate("window.switchUser('second')")
        second.locator(".privacy-dialog input").wait_for()
        assert not second.locator(".app-shell").count()
        for name, width, height in [("movil", 390, 844), ("claro", 1200, 930), ("tableta", 768, 1024), ("estrecho", 320, 568)]:
            second.set_viewport_size({"width": width, "height": height})
            second.wait_for_timeout(270)
            assert second.locator(".privacy-dialog").evaluate("d=>d.scrollWidth<=d.clientWidth+1")
            assert second.locator(".privacy-copy").evaluate("d=>d.scrollHeight>d.clientHeight")
            second.screenshot(path=tmp_path / ("privacidad-" + name + ".png"))
        second.locator(".privacy-exit").click()
        second.locator(".auth-form").wait_for()
        assert accepted == {"first"} and not errors, errors
        browser.close()
