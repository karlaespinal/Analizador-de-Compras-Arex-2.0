"""Validación Chromium de la presentación de consultas multidimensionales."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "frontend" / "native"

HARNESS = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/base/tokens.css"><link rel="stylesheet" href="/css/base/base.css">
<link rel="stylesheet" href="/css/modules/consolidation.css"></head><body>
<main id="host"></main>
<script type="module">
import { previewCard } from '/js/modules/consolidation-preview.js'
const data = {
  context: { revision: 7 }, intent: 'analytics_query', plan: [],
  diagnostic_trace: { request_id: 'b'.repeat(32), events: [{ stage: 'query.executed', outcome: 'completed', result_row_count: 2 }] },
  sources: [{ source_id: 'S1', logical_name: 'Ventas', rows: 4, columns: ['ProductID', 'SellerID', 'Net', 'Cost'] }],
  semantic_query: {
    status: 'ready', revision: 7, validation: 'verified', certification: 'engine_validated',
    reconciliation: 'not_applicable', measures: ['Ventas netas', 'Costo de ventas'],
    dimensions: ['Familia'], sources: [{ source_id: 'S1', name: 'Ventas' }], provider: 'Test', model: 'local', proposed_measures: [],
    temporary_dimensions: [{ dimension_id: 'D-temp', name: 'Vendedor_ID', source_id: 'S1', column: 'SellerID',
      data_type: 'integer', validation_status: 'validated', project_revision: 7,
      profile_evidence: { rows: 4, distinct: 2, missing_ratio: 0 }, restrictions: ['No se guarda en el catálogo'] }],
    result: { columns: ['Familia', 'Ventas netas', 'Costo de ventas'], total_rows: 8, records: [
      { Familia: 'Filtros', 'Ventas netas': '20.00', 'Costo de ventas': '10.00' },
      { Familia: 'Bombas', 'Ventas netas': '5.00', 'Costo de ventas': '4.00' },
    ] },
    presentation: {
      title: 'Ventas netas, Costo de ventas por Familia',
      metrics: [
        { name: 'Ventas netas', value: '25.00', unit: 'DOP', currency: 'DOP', certification: 'not_certified' },
        { name: 'Costo de ventas', value: '14.00', unit: 'DOP', currency: 'DOP', certification: 'not_certified' },
      ],
      warnings: [],
      chart: {
        type: 'grouped_bar', dimension: 'Familia',
        series: [{ name: 'Ventas netas', currency: 'DOP' }, { name: 'Costo de ventas', currency: 'DOP' }],
        points: [
          { label: 'Filtros', values: [{ name: 'Ventas netas', value: '20.00' }, { name: 'Costo de ventas', value: '10.00' }] },
          { label: 'Bombas', values: [{ name: 'Ventas netas', value: '5.00' }, { name: 'Costo de ventas', value: '4.00' }] },
        ],
        shown_points: 2, total_points: 8,
        selection: { mode: 'current_query_page_order', offset: 0, page_limit: 5 },
      },
    },
  },
}
document.querySelector('#host').append(previewCard(data))
</script></body></html>"""


def test_grouped_comparison_rendering_is_readable_in_chromium(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    page_errors = []

    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/tests/semantic-presentation.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in {".js", ".css"}:
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(content_type=content_type, body=target.read_text(encoding="utf-8"))
        return route.abort()

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 980, "height": 760})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.route("**/*", serve)
        page.goto("http://arex.test/tests/semantic-presentation.html")
        chart = page.locator(".arex-semantic-chart")
        chart.wait_for()
        page.wait_for_function("document.querySelector('.arex-request-trace pre')?.textContent.includes('frontend.rendered')")
        trace_text = page.locator(".arex-request-trace pre").text_content()
        assert "b" * 32 in trace_text and "query.executed" in trace_text
        assert chart.locator(".arex-semantic-chart-category").count() == 2
        assert chart.locator(".arex-semantic-chart-series-row").count() == 4
        assert "Ventas netas y Costo de ventas" in chart.inner_text()
        assert "20.00" in chart.inner_text() and "10.00" in chart.inner_text()
        assert "2 de 8 grupos" in chart.inner_text()
        assert "orden de la consulta" in chart.inner_text()
        dimension_details = page.locator(".arex-temporary-dimensions")
        assert dimension_details.count() == 1 and not dimension_details.evaluate("node => node.open")
        dimension_details.locator("summary").click()
        assert "Vendedor_ID" in dimension_details.inner_text()
        assert "2 valores distintos" in dimension_details.inner_text()
        assert page.locator("table tbody tr").count() == 2
        page.set_viewport_size({"width": 320, "height": 640})
        assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        page.screenshot(path=str(tmp_path / "arex-grouped-semantic-chart.png"), full_page=True)
        assert not page_errors, page_errors
        browser.close()