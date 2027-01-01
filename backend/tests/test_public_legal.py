"""Published legal documents, real FastAPI responses and an offline browser."""
import re
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from backend.main import app

PAGES = {"/privacidad": "Política de privacidad", "/terminos": "Condiciones del servicio"}
BASE = "https://arex.test"


@pytest.mark.parametrize("path,title", PAGES.items())
def test_document_public_and_constant(path, title):
    with TestClient(app, follow_redirects=False) as client:
        response = client.get(path)
        assert response.status_code == 200 and title in response.text
        assert response.headers["content-type"].startswith("text/html")
        assert "set-cookie" not in response.headers and "location" not in response.headers
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "no-store" in response.headers["cache-control"]
        assert "noindex" in response.headers["x-robots-tag"]
        assert client.head(path).status_code == 200
        assert client.post(path).status_code in (404, 405)
        assert client.get(path + "?name=synthetic", headers={
            "Cookie": "example=synthetic", "Authorization": "Bearer synthetic"
        }).content == response.content
        assert "Borrador" not in response.text and "Luis Alfredo Espinal Pichardo" in response.text
        assert "Santo Domingo, República Dominicana" in response.text
        assert "privacidad@arexanalytics.com" in response.text and "soporte@arexanalytics.com" in response.text
        assert "mailto:privacidad@arexanalytics.com" in response.text and "mailto:soporte@arexanalytics.com" in response.text
        for name in ("config.js", "AREX_CONFIG", "access_token", "refresh_token", "GOOGLE_CLIENT_SECRET",
                     "SUPABASE_", "api_key", "sessionStorage", "arex_agent_runtime", "drive.local@"):
            assert name not in response.text
        sections = re.findall(r'<section[^>]+id="([^"]+)"', response.text)
        assert len(sections) == len(set(sections)) >= 10
        for anchor in sections:
            assert f'href="#{anchor}"' in response.text


def test_only_explicit_document_paths():
    with TestClient(app, follow_redirects=False) as client:
        for path in ("/legal/pagina.html", "/legal/privacidad.html", "/legal/terminos.html",
                     "/.env", "/privacidad/config.js", "/terminos/privado", "/api/v1/privacidad"):
            assert client.get(path).status_code == 404
        for path in ("privacy/status", "companies/context", "drive", "space",
                     "integrations/google/status", "connectors/providers", "data/sources"):
            assert client.get("/api/v1/" + path).status_code in (401, 403)


def test_public_browser_and_entry_points():
    pw = pytest.importorskip("playwright.sync_api")
    api_calls, external, errors = [], [], []

    with TestClient(app) as api, pw.sync_playwright() as engine:
        browser = engine.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 850}, service_workers="block")
        context.set_default_timeout(8000)

        def route(item):
            url = urlsplit(item.request.url)
            path = url.path
            if url.hostname == "esm.sh":
                external.append(url.hostname)
                return item.fulfill(content_type="text/javascript", headers={"Access-Control-Allow-Origin": "*"},
                    body="""export function createClient() {
                      return {auth: {getSession: async()=>({data:{session: null}}),
                                    onAuthStateChange:()=>({data:{subscription:{}}})}}
                    }""")
            if url.hostname != "arex.test":
                external.append(url.hostname)
                return item.abort()
            if path == "/config.js":
                return item.fulfill(content_type="text/javascript", body="""
                    window.AREX_CONFIG={supabaseUrl:'https://example.invalid',supabaseAnonKey:'synthetic'}
                """)
            if path.startswith("/api/"):
                api_calls.append(path)
                if path == "/api/v1/arex/configuration":
                    return item.fulfill(json={"provider": "gemini", "providers": {
                        name: {"configured": False} for name in ("gemini", "openai", "claude")
                    }})
                return item.fulfill(json=[] if path.endswith("/connections") else {})
            res = api.get(path, follow_redirects=False)
            headers = {k:v for k,v in res.headers.items() if k in ("content-type", "content-security-policy")}
            return item.fulfill(status=res.status_code, headers=headers, body=res.content)

        context.route("**/*", route)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        for path, title in PAGES.items():
            for width in (320, 390, 768, 1280):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.goto(BASE + path).status == 200
                assert page.reload().status == 200
                assert page.locator("h1").inner_text() == title
                for theme in ("light", "dark"):
                    assert page.locator("html").get_attribute("data-theme") == theme
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    page.locator("#tema").click()
                if width <= 860:
                    page.locator("nav summary").click()
                page.locator('nav a[href="#contacto"]').click()
                assert page.url.endswith("#contacto")
                assert page.locator("#contacto").evaluate("el => el.getBoundingClientRect().top < innerHeight")
                page.locator("footer a").first.click()
                assert page.url == BASE + next(key for key in PAGES if key != path)
        assert not api_calls and not external and not context.cookies()
        assert page.evaluate("localStorage.length + sessionStorage.length") == 0
        page.set_viewport_size({"width": 1360, "height": 900})
        page.locator(".legal-home").click()
        page.locator(".auth-form").wait_for()

        def check_links(selector):
            for path, title in PAGES.items():
                link = page.locator(selector + f' a[href="{path}"]')
                assert link.inner_text() == title
                with context.expect_page() as tab:
                    link.click()
                opened = tab.value
                opened.wait_for_url(BASE + path)
                assert opened.locator("h1").inner_text() == title
                assert opened.evaluate("window.opener === null")
                opened.close()

        check_links(".auth-form-card")
        assert "Google Drive y Google Sheets" in page.locator(".auth-story").inner_text()
        for width in (360, 1360):
            page.set_viewport_size({"width":width,"height":850})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            assert page.locator(".auth-form").is_visible()
        page.get_by_role("button", name="Crear cuenta", exact=True).click()
        page.locator('[name="companyName"]').wait_for()
        check_links(".auth-form-card")
        # Render the actual shell with a synthetic identity, without changing API permissions.
        page.evaluate("""async () => {
          const {renderAppShell} = await import('/js/layouts/app-shell.js')
          const {loadCompanyContext} = await import('/js/services/company-context.js')
          await loadCompanyContext('synthetic','synthetic')
          renderAppShell(document.getElementById('app'), {
            route:'configuraciones', user:{id:'synthetic'}, accessToken:'synthetic',
            theme:'light', apiStatus:'online', companyContext:{companies:[]},
            onNavigate(){}, onToggleTheme(){}, onSignOut(){}
          })
        }""")
        page.locator(".drive-settings").wait_for()
        check_links(".legal-settings")
        check_links(".drive-settings")
        check_links(".sidebar-footer")
        assert not errors
        browser.close()
