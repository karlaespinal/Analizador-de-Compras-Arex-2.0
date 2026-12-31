"""Pruebas de navegador para el estado de configuración de proveedores Arex."""
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest


def test_provider_status_stays_stable_across_configuration_renders():
    playwright = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[1] / "frontend" / "native"
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from backend.security import get_current_user
    app = create_app()
    app.dependency_overrides[get_current_user] = lambda: {"id": "config-browser"}
    client = TestClient(app)
    configuration_requests = []
    providers = {
        name: {"configured": False, "user_key": False, "model": name, "label": label}
        for name, label in (
            ("gemini", "Google Gemini"),
            ("openai", "OpenAI"),
            ("claude", "Claude (Anthropic)"),
        )
    }

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path.startswith("/js/"):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript")
        elif url.path == "/api/v1/arex/configuration/capabilities":
            response = client.request(request.method, url.path + "?" + url.query,
                                      content=request.post_data_buffer, headers={"Content-Type": "application/json"})
            route.fulfill(content_type="application/json", body=response.content, status=response.status_code)
        elif url.path == "/api/v1/arex/configuration":
            configuration_requests.append(request.url)
            route.fulfill(content_type="application/json", body=json.dumps({
                "configured": False,
                "providers": providers,
            }))
        elif url.path == "/api/v1/projected/companies":
            route.fulfill(content_type="application/json", body='{"companies":[]}')
        elif url.path == "/api/v1/related-tables/connections":
            route.fulfill(content_type="application/json", body="[]")
        elif url.path.startswith("/api/"):
            route.fulfill(content_type="application/json", body="{}")
        else:
            route.fulfill(content_type="text/html", body='<meta name="viewport" content="width=device-width, initial-scale=1"><main></main>')

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.route("**/*", handle)
        page.goto("http://localhost/")
        page.evaluate("""async () => {
          const {renderConfigurations} = await import('/js/modules/configurations.js?status-test');
          window.renderConfigurationsForTest = renderConfigurations;
          renderConfigurations(document.querySelector('main'), 'test-token');
        }""")

        page.wait_for_function("""() =>
          document.querySelector('.arex-gemini-body > .arex-gemini-status')?.textContent === 'Selecciona un proveedor configurado.'
        """)
        page.evaluate("""() => window.renderConfigurationsForTest(
          document.querySelector('main'), 'test-token'
        )""")

        assert page.locator(".arex-gemini-body > .arex-gemini-status").inner_text() == "Selecciona un proveedor configurado."
        assert len(configuration_requests) == 1
        save = page.get_by_role("button", name="Guardar capacidades")
        save.wait_for()
        assert page.locator(".arex-capabilities input").count() == 11
        assert page.locator(".arex-capabilities .cap-group").count() == 3
        assert save.is_disabled()
        page.get_by_label("Operar por voz").uncheck()
        assert save.is_enabled()
        page.get_by_role("button", name="Descartar cambios").click()
        assert save.is_disabled() and page.get_by_label("Operar por voz").is_checked()
        page.get_by_label("Operar por voz").uncheck()
        save.click()
        page.get_by_text("Capacidades actualizadas", exact=False).wait_for()
        assert not client.get("/api/v1/arex/configuration/capabilities").json()["options"]["voice"]
        browser.close()
