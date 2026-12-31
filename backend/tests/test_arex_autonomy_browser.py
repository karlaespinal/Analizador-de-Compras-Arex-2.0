"""Prueba Chromium de la configuración persistente y revocable de autonomía AREX."""

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "frontend" / "native"
COMPANY = "1b7b9405-6d3e-4e51-9692-09f5df7b7fb1"
OTHER_COMPANY = "2c8c0516-7e4f-4f62-a703-1a60e08c8fc2"

HARNESS = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/base/tokens.css"><link rel="stylesheet" href="/css/base/base.css">
<link rel="stylesheet" href="/css/modules/arex.css"></head><body>
<main id="settings-host"></main>
<script type="module">
import {{ renderConfigurations }} from '/js/modules/configurations.js'
import {{ setCompanyOwner, setActiveCompanyId }} from '/js/services/active-company.js'
import {{ loadCompanyContext }} from '/js/services/company-context.js'
import {{ primeAppearanceForUser }} from '/js/services/appearance.js'
setCompanyOwner('browser-user')
await loadCompanyContext('browser-user', 'test-token')
setActiveCompanyId('{COMPANY}')
primeAppearanceForUser('browser-user')
renderConfigurations(document.querySelector('#settings-host'), 'test-token')
window.reloadMembership = () => loadCompanyContext('browser-user', 'test-token', {{force: true}})
</script></body></html>"""


def test_autonomy_settings_grant_revoke_and_company_scope(tmp_path):
    active_company = COMPANY
    playwright = pytest.importorskip("playwright.sync_api")
    requests = []
    api_calls = []
    page_errors = []
    accepted = set()
    appearance = {"font_family": "Inter", "base_size_px": 14, "advanced_analysis_visible": False}
    appearance_requests = []
    config = {
        "provider": "openai", "model": "gpt-test", "configured": True,
        "fallback": None, "voice": None,
        "providers": {
            "gemini": {"label": "Google Gemini", "configured": False, "user_key": False,
                       "model": "gemini-test", "models": ["gemini-test"]},
            "openai": {"label": "OpenAI", "configured": True, "user_key": True,
                       "model": "gpt-test", "models": ["gpt-test"]},
            "claude": {"label": "Claude", "configured": False, "user_key": False,
                       "model": "claude-test", "models": ["claude-test"]},
        },
    }

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        if url.path.startswith("/api/"):
            api_calls.append((request.method, url.path, request.url))
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/tests/arex-autonomy.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in {".js", ".css"}:
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(content_type=content_type, body=target.read_text(encoding="utf-8"))
            return route.abort()
        if url.path == "/api/v1/arex/configuration":
            return route.fulfill(json=config)
        if url.path == "/api/v1/arex/configuration/autonomy":
            company = request.url.split("company_id=")[-1] if request.method == "GET" else json.loads(request.post_data or "{}")["company_id"]
            if request.method == "GET":
                requests.append({"method": "GET", "company_id": company})
                active = company in accepted
                return route.fulfill(json={
                    "enabled": active, "authorized": active,
                    "status": "authorized" if active else "not_authorized",
                    "provider": "openai" if active else None, "model": "gpt-test" if active else None,
                    "personal_key_configured": True, "gate_enabled": True,
                    "granted_at": "2026-12-27T18:00:00+00:00" if active else None,
                    "tool_scope": ["semantic_analytics_query"],
                    "data_categories": ["user_prompt", "schema_metadata", "structured_conversation_context"],
                    "excluded_categories": ["source_rows", "cell_values", "api_keys", "audio"],
                })
            payload = json.loads(request.post_data or "{}")
            requests.append({"method": "PUT", **payload})
            if payload["enabled"]:
                accepted.add(company)
            else:
                accepted.discard(company)
            active = company in accepted
            return route.fulfill(json={
                "enabled": active, "authorized": active,
                "status": "authorized" if active else "revoked",
                "provider": "openai", "model": "gpt-test", "personal_key_configured": True,
                "gate_enabled": True, "granted_at": "2026-12-27T18:00:00+00:00" if active else None,
                "revoked_at": None if active else "2026-12-27T18:01:00+00:00",
                "tool_scope": ["semantic_analytics_query"],
                "data_categories": ["user_prompt", "schema_metadata", "structured_conversation_context"],
                "excluded_categories": ["source_rows", "cell_values", "api_keys", "audio"],
            })
        if url.path == "/api/v1/companies/context":
            return route.fulfill(json={"companies": [
                {"id": active_company, "nombre_comercial": "Empresa de prueba"},
            ], "global_role": "member"})
        if url.path == "/api/v1/preferences/appearance":
            if request.method == "PUT":
                appearance_requests.append(json.loads(request.post_data or "{}"))
                appearance.update(appearance_requests[-1])
            return route.fulfill(json=appearance)
        if url.path.startswith("/api/v1/projected/settings"):
            return route.fulfill(json={"has_saved_mapping": False, "mapping": {}, "config": {}, "last_run": None})
        return route.fulfill(json={})

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 980, "height": 760})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.route("**/*", serve)
        page.goto("http://arex.test/tests/arex-autonomy.html")
        panel = page.locator(".arex-autonomy")
        panel.wait_for()
        page.get_by_text("Autonomía del asistente", exact=True).wait_for()
        page.wait_for_timeout(500)
        assert "Proveedor: OpenAI" in panel.inner_text(), (
            f"Panel: {panel.inner_text()}\nAPI: {api_calls}\nJS: {page_errors}"
        )
        panel.locator("details summary").click()
        page.get_by_text("No se envían filas, valores de celdas, API Keys ni audio", exact=False).wait_for()
        assert not page.locator(".arex-project-external-consent").count()

        page.get_by_role("switch", name="Activar planificación inteligente").check()
        consent = page.get_by_label("Acepto el alcance de planificación de AREX")
        assert not consent.is_checked()
        save = page.get_by_role("button", name="Guardar autorización")
        assert save.is_disabled()
        consent.check()
        save.click()
        page.get_by_text("Autorización vigente desde", exact=False).wait_for()
        assert len([item for item in requests if item["method"] == "PUT"]) == 1
        assert requests[-1]["explicit_consent"] is True
        assert "api_key" not in requests[-1] and "sk-user" not in json.dumps(requests)

        advanced_toggle = page.get_by_role("checkbox", name="Mostrar Consolidación de Datos y módulos avanzados")
        assert not advanced_toggle.is_checked()
        advanced_toggle.check()
        page.get_by_role("button", name="Guardar preferencias").click()
        page.get_by_text("Preferencias de apariencia guardadas en tu perfil.", exact=False).wait_for()
        assert appearance_requests[-1]["advanced_analysis_visible"] is True

        page.once("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Revocar autorización").click()
        page.get_by_text("Planificación inteligente desactivada", exact=False).wait_for()
        assert requests[-1]["enabled"] is False

        # A user has exactly one active membership at a time.
        active_company = OTHER_COMPANY
        page.evaluate("() => window.reloadMembership()")
        page.get_by_text("Planificación inteligente desactivada", exact=False).wait_for()
        assert any(item.get("company_id") == OTHER_COMPANY for item in requests)
        assert appearance["advanced_analysis_visible"] is True
        page.screenshot(path=str(tmp_path / "arex-autonomy-settings.png"), full_page=True)
        browser.close()
