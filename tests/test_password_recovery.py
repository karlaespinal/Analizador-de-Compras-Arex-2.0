"""Chromium, native AREX and the pinned Supabase SDK, without external requests.

npm install --prefix node_modules/arex-auth-tests --ignore-scripts --no-save @supabase/supabase-js@2.49.1
"""
import base64
import hashlib
import json
import secrets
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

pw = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "frontend/native"
SDK = ROOT / "node_modules/arex-auth-tests/node_modules/@supabase/supabase-js/dist/umd/supabase.js"
LOCAL = "http://127.0.0.1:8010"
PROD = "https://arexanalytics.com"


@pytest.fixture(scope="module")
def browser():
    if not SDK.exists():
        pytest.skip("Install the pinned browser SDK as described in the test header")
    with pw.sync_playwright() as api:
        instance = api.chromium.launch()
        yield instance
        instance.close()


def encoded(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


@pytest.fixture
def site(browser):
    context = browser.new_context()
    page = context.new_page()
    context.set_default_timeout(5000)
    user = {"id": "user-a", "email": "user@example.invalid", "user_metadata": {}}
    payload = encoded(json.dumps({"exp": int(time.time()) + 3600, "sub": user["id"]}).encode())
    session = {"access_token": "e30." + payload + ".demo", "refresh_token": secrets.token_hex(),
               "user": user, "token_type": "bearer", "expires_in": 3600}
    password = secrets.token_urlsafe(20)
    calls = []
    state = {"updated": False}
    issues = []

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        query = parse_qs(url.query)
        path = url.path
        if url.hostname == "esm.sh":
            module = "const module={exports:{}},exports=module.exports;\n" + SDK.read_text("utf8")
            return route.fulfill(body=module + "\nexport const createClient=module.exports.createClient;",
                                 content_type="text/javascript")
        if url.hostname == "fixture.supabase.co":
            headers = {"Access-Control-Allow-Origin": request.headers.get("origin", "*"),
                       "Access-Control-Allow-Headers": "* , authorization",
                       "Access-Control-Allow-Methods": "POST, GET, PUT, OPTIONS"}
            if request.method == "OPTIONS":
                return route.fulfill(status=204, headers=headers)
            data = request.post_data_json or {}
            calls.append(path)
            if path.endswith("/recover"):
                state.update(redirect=query["redirect_to"][0], challenge=data["code_challenge"])
                return route.fulfill(json={}, headers=headers)
            if path.endswith("/token") and query.get("grant_type") == ["pkce"]:
                challenge = encoded(hashlib.sha256(data["code_verifier"].encode()).digest())
                if challenge == state.get("challenge") and data["auth_code"] == "valid":
                    return route.fulfill(json=session, headers=headers)
            if path.endswith("/verify") and data.get("token_hash") == "valid" and data.get("type") == "recovery":
                return route.fulfill(json=session, headers=headers)
            if path.endswith("/user") and request.headers.get("authorization") == "Bearer " + session["access_token"]:
                if request.method == "PUT":
                    state["updated"] = data["password"] == password
                return route.fulfill(json=user, headers=headers)
            if path.endswith("/logout"):
                if state.get("logout_error"):
                    return route.fulfill(status=400, json={"msg": "Sign out unavailable"}, headers=headers)
                return route.fulfill(status=204, headers=headers)
            if path.endswith("/token") and query.get("grant_type") == ["password"]:
                if state["updated"] and data["password"] == password:
                    state["login"] = True
                    return route.fulfill(json=session, headers=headers)
            return route.fulfill(status=400, json={"error_code": "otp_expired", "msg": "Expired"}, headers=headers)
        if url.hostname not in ("127.0.0.1", "arexanalytics.com"):
            return route.abort()
        if path == "/config.js":
            return route.fulfill(content_type="text/javascript", body="""window.AREX_CONFIG={
              supabaseUrl:'https://fixture.supabase.co',supabaseAnonKey:'sb_publishable_test',
              authRedirectUrl:'http://127.0.0.1:8010/'}""")
        if path.startswith("/api/"):
            calls.append(path)
            return route.fulfill(json={})
        file = (NATIVE / (path.strip("/") or "index.html")).resolve()
        if not file.is_relative_to(NATIVE) or not file.is_file():
            return route.abort()
        return route.fulfill(path=file, content_type="text/javascript" if file.suffix == ".js" else None)

    context.route("**/*", handle)
    context.on("weberror", lambda err: issues.append(type(err.error).__name__))
    context.on("console", lambda msg: issues.append("sensitive output") if any(
        value in msg.text for value in (password, session["access_token"], session["refresh_token"])) else None)
    yield page, calls, state, password, session
    context.close()
    assert not issues


def request_link(page, origin):
    page.goto(origin + "/#/recover")
    page.fill('[name=email]', "user@example.invalid")
    page.click(".auth-submit")
    page.wait_for_selector(".auth-feedback--success")


@pytest.mark.parametrize("origin", [LOCAL, PROD])
def test_pkce_password_change(site, origin):
    page, calls, state, password, _ = site
    request_link(page, origin)
    assert state["redirect"] == origin + "/#/reset-password"
    callback = page.context.new_page()
    callback.set_viewport_size({"width": 375 if origin == PROD else 1280, "height": 850})
    callback.goto(origin + "/?code=valid#/reset-password")
    callback.wait_for_selector("[name=confirmPassword]")
    assert callback.url == state["redirect"]
    assert callback.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not callback.evaluate("Boolean(localStorage.getItem('sb-fixture-auth-token'))")
    callback.evaluate("location.hash = '#/dashboard'")
    callback.wait_for_url("**/#/reset-password")
    callback.reload()
    callback.wait_for_selector("[name=confirmPassword]")
    assert not any(path.startswith("/api/") for path in calls)
    assert page.url == origin + "/#/recover"
    callback.fill("[name=password]", "short")
    assert callback.locator("[name=password]").evaluate("el => el.validity.tooShort")
    callback.fill("[name=password]", password)
    callback.fill("[name=confirmPassword]", password + "x")
    callback.get_by_text("Mostrar contraseñas").click()
    assert callback.locator("input[type=text]").count() == 2
    callback.get_by_text("Ocultar contraseñas").click()
    callback.click(".auth-submit")
    callback.get_by_text("Las contraseñas no coinciden.").wait_for()
    assert "/auth/v1/user" not in calls
    callback.fill("[name=confirmPassword]", password)
    callback.click(".auth-submit")
    callback.wait_for_selector(".auth-feedback--success")
    assert callback.url == origin + "/#/login"
    assert state["updated"] and calls[-1] == "/auth/v1/logout"
    assert not callback.evaluate("Boolean(sessionStorage.getItem('sb-fixture-auth-token-arex-recovery'))")
    callback.fill("[name=email]", "user@example.invalid")
    callback.fill("[name=password]", password)
    callback.click(".auth-submit")
    callback.wait_for_url("**/#/dashboard")
    assert state["login"]


@pytest.mark.parametrize("suffix", [
    "?token_hash=expired&type=recovery", "#error=access_denied&error_code=otp_expired",
    "?code=reused#/reset-password", "#/reset-password", "?type=recovery",
])
def test_invalid_or_used_link(site, suffix):
    page, calls, *_ = site
    page.goto(LOCAL + "/" + suffix)
    page.wait_for_selector(".auth-feedback--error")
    assert page.url == LOCAL + "/#/login"
    assert page.locator("[name=confirmPassword]").count() == 0
    assert not any(path.startswith("/api/") for path in calls)


@pytest.mark.parametrize("mode", ["otp", "implicit", "legacy", "fragment"])
def test_callback_formats_and_cancel(site, mode):
    page, calls, _, _, session = site
    if mode == "otp":
        suffix = "?token_hash=valid&type=recovery"
    elif mode == "implicit":
        suffix = "#type=recovery&access_token=" + session["access_token"] + "&refresh_token=" + session["refresh_token"]
    else:
        request_link(page, LOCAL)
        suffix = "?code=valid" if mode == "legacy" else "#/reset-password?code=valid"
    page.goto(LOCAL + "/" + suffix)
    page.wait_for_selector("[name=confirmPassword]")
    assert page.url == LOCAL + "/#/reset-password"
    page.get_by_text("Volver al inicio de sesión").click()
    page.wait_for_url("**/#/login")
    assert calls[-1] == "/auth/v1/logout"
    assert not any(path.startswith("/api/") for path in calls)


def test_reused_pkce_code(site):
    page, calls, *_ = site
    request_link(page, LOCAL)
    page.goto(LOCAL + "/?code=used#/reset-password")
    page.get_by_text("ya fue utilizado", exact=False).wait_for()
    assert "/auth/v1/token" in calls
    assert page.url == LOCAL + "/#/login"
    assert not any(path.startswith("/api/") for path in calls)


def test_logout_failure_still_drops_recovery_locally(site):
    page, calls, state, password, _ = site
    state["logout_error"] = True
    page.goto(LOCAL + "/?token_hash=valid&type=recovery")
    page.fill("[name=password]", password)
    page.fill("[name=confirmPassword]", password)
    page.click(".auth-submit")
    page.get_by_text("no pudimos confirmar", exact=False).wait_for()
    assert page.url == LOCAL + "/#/login"
    assert state["updated"] and calls.count("/auth/v1/user") == 1
    assert not page.evaluate("Boolean(sessionStorage.getItem('sb-fixture-auth-token-arex-recovery'))")
