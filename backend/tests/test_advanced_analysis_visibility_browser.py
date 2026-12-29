"""Prueba Chromium para el control de visibilidad de los módulos avanzados."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "frontend" / "native"

HARNESS = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/base/tokens.css"><link rel="stylesheet" href="/css/base/base.css">
<link rel="stylesheet" href="/css/layouts/app-shell.css"></head><body>
<main id="host"></main>
<script type="module">
import { renderAppShell } from '/js/layouts/app-shell.js'
import { primeAppearanceForUser, setAppearanceDraft } from '/js/services/appearance.js'
primeAppearanceForUser('browser-user')
const options = {
  route: 'unknown-route', user: { id: 'browser-user', email: 'test@example.invalid' }, accessToken: '',
  apiStatus: 'online', theme: 'light', companyContext: { loading: false },
  onNavigate: () => {}, onToggleTheme: () => {}, onSignOut: () => {},
}
window.drawShell = () => renderAppShell(document.querySelector('#host'), options)
window.setAdvancedAnalysis = value => {
  setAppearanceDraft({ advanced_analysis_visible: value })
  window.drawShell()
}
window.drawShell()
</script></body></html>"""

ADVANCED_LINKS = {
    "Consolidación de Datos": "#/consolidacion-datos",
    "Vendedores": "#/vendedores",
    "Edición de datos": "#/edicion-datos",
    "Integración de datos": "#/integracion-datos",
    "Análisis de ofertas": "#/analisis-ofertas",
    "Presentaciones y reportes": "#/reportes",
}


def test_advanced_analysis_navigation_is_hidden_by_default_and_opt_in():
    playwright = pytest.importorskip("playwright.sync_api")
    page_errors = []

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname != "localhost":
            return route.abort()
        if url.path == "/tests/advanced-analysis.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in {".js", ".css"}:
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(path=target, content_type=content_type)
        return route.abort()

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1180, "height": 800})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.route("**/*", serve)
        page.goto("http://localhost/tests/advanced-analysis.html")
        page.wait_for_timeout(300)
        assert page.locator(".app-shell").count() == 1, f"No se montó el menú: {page_errors}"
        for href in ADVANCED_LINKS.values():
            assert page.locator(f'.nav-link[href="{href}"]').count() == 0

        page.evaluate("window.setAdvancedAnalysis(true)")
        for href in ADVANCED_LINKS.values():
            page.wait_for_selector(f'.nav-link[href="{href}"]')

        page.evaluate("window.setAdvancedAnalysis(false)")
        for href in ADVANCED_LINKS.values():
            assert page.locator(f'.nav-link[href="{href}"]').count() == 0

        assert not page_errors, f"Errores Chromium: {page_errors}"
        browser.close()