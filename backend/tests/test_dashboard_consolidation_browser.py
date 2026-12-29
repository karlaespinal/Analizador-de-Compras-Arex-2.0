"""Integración Chromium del origen de Consolidación en el Dashboard normal."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "frontend" / "native"

HARNESS = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/base/tokens.css"><link rel="stylesheet" href="/css/base/base.css">
<link rel="stylesheet" href="/css/modules/consolidation.css"><link rel="stylesheet" href="/css/modules/dashboard.css"></head><body>
<main id="host"></main>
<script type="module">
import { renderDashboard, disposeDashboard } from '/js/modules/dashboard.js'
renderDashboard(document.querySelector('#host'), 'dashboard-test-token')
window.disposeDashboard = disposeDashboard
</script></body></html>"""


def test_dashboard_consolidation_origin_loads_persistent_project_queries_and_results(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    page_errors = []
    console_errors = []
    failed_requests = []
    served_requests = []
    analytics_requests = []
    automatic_report_requests = []
    indicator_evaluations = []
    indicator_execution_requests = []
    indicator_draft_requests = []
    indicator_drafts = []

    def serve(route):
        url = urlsplit(route.request.url)
        served_requests.append(route.request.url)
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/tests/dashboard-consolidation.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in {".js", ".css"}:
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(path=target, content_type=content_type)
        if url.path == "/api/v1/consolidation/projects":
            return route.fulfill(json={"projects": [
                {"project_id": "project-persisted", "name": "Ventas consolidadas", "storage_mode": "persistent",
                 "version": 7, "source_count": 2, "total_rows": 12, "total_columns": 5},
                {"project_id": "project-temporary", "name": "Proyecto temporal", "storage_mode": "temporary",
                 "version": 0, "source_count": 1, "total_rows": 2, "total_columns": 2},
            ]})
        if url.path.endswith("/analytics/catalog"):
            return route.fulfill(json={"project_id": "project-persisted", "revision": 7, "catalog": {
                "tables": [{"source_id": "sales-source", "name": "Ventas"}],
                "dimensions": [{"dimension_id": "family-dim", "name": "Familia", "source_id": "sales-source",
                                 "column": "Family", "data_type": "text"}],
                "measures": [{"measure_id": "net-sales", "name": "Ventas netas", "source_id": "sales-source",
                               "active": True, "unit": "DOP", "currency": "DOP"}],
                "hierarchies": [], "saved_queries": [],
            }})
        if url.path.endswith("/analytics/indicator-drafts"):
            if route.request.method == "GET":
                return route.fulfill(json={"project_id": "project-persisted", "project_revision": 7,
                                           "items": indicator_drafts})
            body = route.request.post_data_json
            indicator_draft_requests.append((route.request.method, body))
            draft = {"draft_id": "kpi-draft-1", "project_id": "project-persisted", "name": body["name"],
                     "project_revision": body["expected_project_revision"], "definition": {"items": body["items"]},
                     "revision": 1, "status": "draft", "stale": False,
                     "created_at": "2026-12-28T12:00:00+00:00", "updated_at": "2026-12-28T12:00:00+00:00"}
            indicator_drafts[:] = [draft, *indicator_drafts]
            return route.fulfill(status=201, json=draft)
        if "/analytics/indicator-drafts/" in url.path:
            draft = indicator_drafts[0]
            if route.request.method == "PUT":
                body = route.request.post_data_json
                indicator_draft_requests.append((route.request.method, body))
                draft.update({"name": body["name"], "project_revision": body["expected_project_revision"],
                              "definition": {"items": body["items"]}, "revision": draft["revision"] + 1})
                return route.fulfill(json=draft)
            if route.request.method == "DELETE":
                indicator_draft_requests.append((route.request.method, route.request.url))
                indicator_drafts.clear()
                return route.fulfill(status=204, body="")
        if url.path.endswith("/analytics/auto-report") and route.request.method == "POST":
            automatic_report_requests.append(url.path)
            return route.fulfill(json={
                "project_id": "project-persisted", "revision": 7, "status": "ready",
                "mode": "read_only_temporary_draft", "source_count": 2, "rows_profiled": 12,
                "indicator_summary": {"template_count": 57, "calculated": 4, "generated": 1, "not_calculated": 53},
                "widgets": [{
                    "widget_id": "auto-kpi", "kind": "kpi", "title": "Indicadores detectados · Margen bruto preliminar · 01_Ventas",
                    "source_id": "sales-source", "source_name": "01_Ventas", "measure_ids": ["net-sales", "auto-margin"],
                    "query": {"measure_ids": ["net-sales", "auto-margin"], "dimension_ids": [], "visualization": {"type": "kpi"}},
                    "result": {"project_id": "project-persisted", "revision": 7,
                               "columns": ["Ventas netas"], "records": [],
                               "totals": {"Ventas netas": "500.00", "Margen bruto preliminar · 01_Ventas": "0.485714"}, "total_rows": 1,
                               "offset": 0, "limit": 20},
                    "status": "calculated_not_certified", "certification_status": "not_certified",
                    "warnings": ["Borrador no certificado."],
                }, {
                    "widget_id": "auto-family-chart", "kind": "chart", "title": "Ventas por familia",
                    "source_id": "sales-source", "source_name": "01_Ventas", "measure_ids": ["net-sales"],
                    "dimension_source_id": "inventory-source", "dimension_source_name": "03_Inventarios",
                    "dimension_name": "Familia",
                    "query": {"measure_ids": ["net-sales"], "dimension_ids": ["family-dim"],
                              "visualization": {"type": "bar_horizontal", "measure_id": "net-sales",
                                                "dimension_id": "family-dim"}},
                    "result": {"project_id": "project-persisted", "revision": 7,
                               "columns": ["Familia", "Ventas netas"],
                               "records": [{"Familia": "Filtros", "Ventas netas": "320.00"},
                                           {"Familia": "Bombas", "Ventas netas": "180.00"}],
                               "totals": {"Ventas netas": "500.00"}, "total_rows": 2, "offset": 0, "limit": 20},
                    "status": "calculated_not_certified", "certification_status": "not_certified",
                    "warnings": [],
                }],
                "catalog": {"measures": [{"measure_id": "net-sales", "name": "Ventas netas",
                                             "active": True, "unit": "DOP", "currency": "DOP", "decimals": 2},
                                            {"measure_id": "auto-margin", "name": "Margen bruto preliminar · 01_Ventas",
                                             "source_id": "sales-source",
                                             "active": True, "unit": "%", "format": "percentage", "decimals": 2}],
                            "dimensions": [{"dimension_id": "family-dim", "name": "Familia", "source_id": "sales-source"}],
                            "hierarchies": []},
                "discovered": [], "excluded": [], "quality_signals": [],
                "patterns": [{"source_name": "01_Ventas", "dimension_name": "Familia", "category": "Filtros",
                              "value": "320.00", "unit": "DOP", "measure_name": "Margen bruto preliminar · 01_Ventas"}],
                "excluded": [{"source_id": "purchases-source", "source_name": "02_Compras", "column": "Valor_Orden_RD",
                              "reason": "La definición del indicador requiere revisión."}],
                "disclaimer": "Borrador automático, no guardado ni certificado.",
            })
        if url.path.endswith("/analytics/indicators") and route.request.method == "GET":
            indicator_evaluations.append(url.path)
            sales_candidate = {
                "candidate_id": "sales-net-candidate",
                "source_id": "sales-source", "source_name": "01_Ventas",
                "measure": {"measure_id": "temporary-net-sales", "name": "Ventas netas · 01_Ventas",
                            "unit": "DOP", "currency": "DOP", "temporary": True,
                            "formula": "SUM(Venta_Neta)", "dependencies": []},
                "eligible_dimensions": [{"dimension_id": "family-dim", "name": "Familia",
                                         "source_id": "sales-source", "source_name": "01_Ventas",
                                         "temporary": True, "relationships_used": [], "seller_dimension": False}],
                "default_dimension_id": "family-dim", "relationships_validated": [],
                "status": "available", "certification_status": "not_certified",
                "warnings": ["Resultado temporal no certificado."],
            }
            seller_candidate = {
                **sales_candidate,
                "candidate_id": "seller-sales-candidate",
                "measure": {**sales_candidate["measure"], "measure_id": "temporary-seller-sales",
                            "name": "Ventas por vendedor · 01_Ventas"},
                "eligible_dimensions": [{"dimension_id": "seller-dim", "name": "Vendedor_ID",
                                         "source_id": "sales-source", "source_name": "01_Ventas",
                                         "temporary": True, "relationships_used": [], "seller_dimension": True}],
                "default_dimension_id": "seller-dim",
            }
            inventory_candidate = {
                **sales_candidate,
                "candidate_id": "inventory-value-candidate",
                "source_id": "inventory-source", "source_name": "03_Inventarios",
                "measure": {**sales_candidate["measure"], "measure_id": "temporary-inventory-value",
                            "name": "Valor del inventario · 03_Inventarios",
                            "formula": "SUM(Valor_Stock_Fisico_RD) · corte único"},
                "eligible_dimensions": [{"dimension_id": "product-dim", "name": "Producto_ID",
                                         "source_id": "inventory-source", "source_name": "03_Inventarios",
                                         "temporary": True, "relationships_used": [], "seller_dimension": False}],
                "default_dimension_id": "product-dim",
            }
            purchase_candidate = {
                **sales_candidate,
                "candidate_id": "purchase-total-candidate",
                "source_id": "purchases-source", "source_name": "02_Compras",
                "measure": {**sales_candidate["measure"], "measure_id": "temporary-purchase-total",
                            "name": "Total de compras · 02_Compras", "formula": "SUM(Valor_Orden_RD)"},
                "eligible_dimensions": [{"dimension_id": "supplier-dim", "name": "Proveedor_ID",
                                         "source_id": "purchases-source", "source_name": "02_Compras",
                                         "temporary": True, "relationships_used": [], "seller_dimension": False}],
                "default_dimension_id": "supplier-dim",
            }
            return route.fulfill(json={
                "project_id": "project-persisted", "revision": 7,
                "categories": ["Ventas", "Vendedores", "Inventario", "Compras"],
                "evaluation": {"mode": "read_only_temporary", "sources_profiled": 2,
                               "sources_skipped": 0, "temporary_candidates": True,
                               "relationships_revalidated": 0, "blocked_sources": [],
                               "excluded_relationships": []},
                "dimensions": [],
                "templates": [
                    {"id": "sales.net", "name": "Ventas netas", "category": "Ventas",
                     "description": "Importe neto total.", "formula": "Σ Venta_Neta",
                     "status": "available", "availability_reasons": [], "candidates": [sales_candidate]},
                    {"id": "sales.ticket", "name": "Ticket promedio", "category": "Ventas",
                     "description": "Ventas por factura distinta.", "formula": "Ventas / facturas",
                     "status": "requires_configuration", "availability_reasons": ["Falta un identificador de factura compatible."],
                     "candidates": []},
                    {"id": "seller.sales", "name": "Ventas por vendedor", "category": "Vendedores",
                     "description": "Ventas atribuibles por vendedor.", "formula": "Σ ventas por vendedor",
                     "status": "available", "availability_reasons": [], "candidates": [seller_candidate]},
                    {"id": "seller.attainment", "name": "Cumplimiento de metas", "category": "Vendedores",
                     "description": "Ventas sobre objetivos.", "formula": "Ventas / objetivo",
                     "status": "requires_configuration", "availability_reasons": ["No hay objetivos comerciales validados."],
                     "candidates": []},
                    {"id": "inventory.valued", "name": "Valor del inventario", "category": "Inventario",
                     "description": "Valor del inventario a una fecha de corte única.",
                     "formula": "Σ valor del inventario al corte", "status": "available",
                     "availability_reasons": [], "candidates": [inventory_candidate]},
                    {"id": "inventory.turnover", "name": "Rotación de inventario", "category": "Inventario",
                     "description": "Costo de ventas / inventario promedio al costo.",
                     "formula": "Costo de ventas / inventario promedio", "status": "requires_configuration",
                     "availability_reasons": ["Falta inventario promedio valorizado al costo."], "candidates": []},
                    {"id": "purchases.total", "name": "Total de compras", "category": "Compras",
                     "description": "Importe de compras en moneda verificada.", "formula": "Σ importe de compra",
                     "status": "available", "availability_reasons": [], "candidates": [purchase_candidate]},
                    {"id": "purchases.weighted_cost", "name": "Costo promedio ponderado", "category": "Compras",
                     "description": "Costo total / unidades compradas.", "formula": "Σ costo / Σ unidades",
                     "status": "requires_configuration", "availability_reasons": ["No se detectó una medida compatible de costo de compra."],
                     "candidates": []},
                ],
            })
        if url.path.endswith("/analytics/indicators/execute") and route.request.method == "POST":
            indicator_execution_requests.append(route.request.post_data_json)
            candidate_id = indicator_execution_requests[-1]["candidate_id"]
            seller_query = candidate_id == "seller-sales-candidate"
            inventory_query = candidate_id == "inventory-value-candidate"
            purchase_query = candidate_id == "purchase-total-candidate"
            if inventory_query:
                source_id, source_name = "inventory-source", "03_Inventarios"
                measure_id, measure_name, dimension_id, dimension_name, total = (
                    "temporary-inventory-value", "Valor del inventario · 03_Inventarios",
                    "product-dim", "Producto_ID", "225.00",
                )
                grouped_records = [("A", "100.00"), ("B", "125.00")]
            elif purchase_query:
                source_id, source_name = "purchases-source", "02_Compras"
                measure_id, measure_name, dimension_id, dimension_name, total = (
                    "temporary-purchase-total", "Total de compras · 02_Compras",
                    "supplier-dim", "Proveedor_ID", "400.00",
                )
                grouped_records = [("P1", "150.00"), ("P2", "250.00")]
            else:
                source_id, source_name = "sales-source", "01_Ventas"
                measure_id = "temporary-seller-sales" if seller_query else "temporary-net-sales"
                measure_name = "Ventas por vendedor · 01_Ventas" if seller_query else "Ventas netas · 01_Ventas"
                dimension_id = "seller-dim" if seller_query else "family-dim"
                dimension_name = "Vendedor_ID" if seller_query else "Familia"
                total = "500.00"
                grouped_records = ([
                    ("1", "300.00"), ("2", "200.00"),
                ] if seller_query else [("Filtros", "300.00"), ("Bombas", "200.00")])
            measure = {
                "measure_id": measure_id, "name": measure_name,
                "source_id": source_id, "active": True, "unit": "DOP", "currency": "DOP",
                "decimals": 2, "temporary": True,
            }
            dimension = {"dimension_id": dimension_id, "name": dimension_name, "source_id": source_id,
                         "source_name": source_name, "temporary": True}
            dimension_column = dimension["name"]
            records = [
                {dimension_column: value, measure["name"]: amount,
                 "dimension_keys": {dimension["dimension_id"]: value}}
                for value, amount in grouped_records
            ]
            template_id = "inventory.valued" if inventory_query else (
                "purchases.total" if purchase_query else "seller.sales" if seller_query else "sales.net"
            )
            template_name = "Valor del inventario" if inventory_query else (
                "Total de compras" if purchase_query else "Ventas por vendedor" if seller_query else "Ventas netas"
            )
            category = "Inventario" if inventory_query else (
                "Compras" if purchase_query else "Vendedores" if seller_query else "Ventas"
            )
            return route.fulfill(json={
                "project_id": "project-persisted", "revision": 7,
                "candidate_id": indicator_execution_requests[-1]["candidate_id"],
                "template": {"id": template_id, "name": template_name,
                             "category": category,
                             "formula": "Σ ventas", "unit": "DOP", "currency": "DOP"},
                "source_id": source_id, "measure": measure, "dimension": dimension,
                "query": {"fact_source_id": source_id, "dimension_ids": [dimension["dimension_id"]],
                          "measure_ids": [measure["measure_id"]], "filters": [],
                          "visualization": {"type": "bar_horizontal", "dimension_id": dimension["dimension_id"],
                                            "measure_id": measure["measure_id"]}},
                "plan": {},
                "result": {"project_id": "project-persisted", "revision": 7,
                           "columns": [dimension_column, measure["name"]], "records": records,
                           "totals": {measure["name"]: total}, "total_rows": 2,
                           "offset": 0, "limit": 20},
                "relationships_used": [], "reconciliation": {
                    "status": "matched", "group_total": total, "grand_total": total,
                },
                "status": "calculated_not_certified", "warnings": ["Resultado temporal no certificado."],
                "catalog": {"measures": [measure], "dimensions": [dimension], "hierarchies": []},
            })
        if url.path.endswith("/analytics/saved-queries"):
            return route.fulfill(json={"project_id": "project-persisted", "revision": 7, "queries": []})
        if url.path.endswith("/analytics/query") and route.request.method == "POST":
            analytics_requests.append(route.request.post_data_json)
            return route.fulfill(json={
                "project_id": "project-persisted", "revision": 7,
                "columns": ["Familia", "Ventas netas"],
                "records": [
                    {"Familia": "Filtros", "Ventas netas": "300.00", "dimension_keys": {"family-dim": "F1"}},
                    {"Familia": "Bombas", "Ventas netas": "200.00", "dimension_keys": {"family-dim": "F2"}},
                ],
                "totals": {"Ventas netas": "500.00"}, "total_rows": 2, "offset": 0, "limit": 100,
                "plan": {}, "performance": {"total_ms": 4}, "cache": "miss",
            })
        return route.abort()

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 820})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("requestfailed", lambda request: failed_requests.append(request.url))
        page.route("**/*", serve)
        page.goto("https://arex.test/tests/dashboard-consolidation.html#/dashboard")
        mode = page.locator('select[name="dashboard-source-mode"]')
        assert mode.count() == 1, {"page_errors": page_errors, "console_errors": console_errors,
                                   "failed_requests": failed_requests, "served_requests": served_requests,
                                   "paths": [urlsplit(url).path for url in served_requests],
                                   "body": page.locator("body").inner_text()}
        mode.select_option("consolidation")
        project = page.locator('select[name="dashboard-consolidation-project"]')
        project.wait_for()
        project_options = project.locator("option")
        assert project_options.count() == 2
        assert project_options.nth(1).get_attribute("value") == "project-persisted"
        project.select_option("project-persisted")
        page.locator('select[name="dashboard-consolidation-measures"] option[value="net-sales"]').wait_for()
        page.get_by_role("heading", name="Informe automático sugerido").wait_for()
        auto_panel = page.locator(".dashboard-consolidation-automatic")
        assert "500" in auto_panel.inner_text()
        assert "48,57%" in auto_panel.inner_text() or "48.57%" in auto_panel.inner_text()
        assert "No se guarda ni publica" in auto_panel.inner_text()
        report_details = auto_panel.locator("details.dashboard-consolidation-automatic-report-details")
        assert report_details.count() == 1
        assert not report_details.evaluate("details => details.open")
        assert "Patrones cuantitativos observados" not in auto_panel.inner_text()
        report_details.locator("summary").click()
        assert "Patrones cuantitativos observados" in auto_panel.inner_text()
        assert "Filtros presenta el mayor valor agregado observado" in auto_panel.inner_text()
        assert "Venta · dimensión desde Inventario · borrador" in auto_panel.inner_text()
        assert "Margen bruto preliminar · Venta" in auto_panel.inner_text()
        assert "01_Ventas" not in auto_panel.inner_text()
        assert "03_Inventarios" not in auto_panel.inner_text()
        assert "4 KPI calculados" in auto_panel.inner_text()
        assert "57 plantillas en la biblioteca" in auto_panel.inner_text()
        assert auto_panel.locator(".dashboard-consolidation-automatic-kpis article").count() == 1
        kpi_tiles = auto_panel.locator(".dashboard-consolidation-automatic-kpis .dashboard-intelligence-kpi-item")
        assert kpi_tiles.count() == 2
        tile_styles = [tile.evaluate("node => ({ accent: getComputedStyle(node).borderLeftColor, background: getComputedStyle(node).backgroundImage })")
                       for tile in kpi_tiles.all()]
        assert tile_styles[0]["accent"] != tile_styles[1]["accent"]
        assert all("gradient" in style["background"] for style in tile_styles)
        automatic_chart = auto_panel.locator(".dashboard-consolidation-automatic-charts .analytics-chart svg")
        assert automatic_chart.count() == 1
        assert automatic_chart.get_attribute("viewBox") == "0 0 760 144"
        assert automatic_chart.locator(".analytics-chart-bar-face").count() == 4
        assert automatic_chart.locator(".analytics-chart-percentage").all_text_contents() == ["64%", "36%"]
        exclusions = auto_panel.locator("details").filter(has_text="Indicadores que requieren revisión")
        exclusions.locator("summary").click()
        assert "Compra · Valor_Orden_RD" in auto_panel.inner_text()
        assert "02_Compras" not in auto_panel.inner_text()
        assert len(automatic_report_requests) == 1
        page.locator('select[name="dashboard-consolidation-dimension"]').select_option("family-dim")
        page.locator('select[name="dashboard-consolidation-visualization"]').select_option("bar_horizontal")
        page.get_by_role("button", name="Agregar análisis al Dashboard").click()
        try:
            page.get_by_role("cell", name="Filtros").first.wait_for(timeout=5000)
        except playwright.TimeoutError as error:
            raise AssertionError({"body": page.locator("body").inner_text(), "requests": analytics_requests,
                                  "page_errors": page_errors, "console_errors": console_errors,
                                  "failed_requests": failed_requests, "served": served_requests}) from error
        assert "500" in page.locator(".dashboard-consolidation-results .dashboard-intelligence-kpi-item strong").inner_text()
        assert page.get_by_role("cell", name="Filtros").first.is_visible()
        assert page.get_by_role("cell", name="Bombas").first.is_visible()
        query_chart = page.locator(".dashboard-consolidation-results .analytics-chart svg")
        assert query_chart.count() == 1
        assert query_chart.locator(".analytics-chart-bar-face").count() == 4
        assert query_chart.locator(".analytics-chart-percentage").all_text_contents() == ["60%", "40%"]
        assert len(analytics_requests) == 1
        assert analytics_requests[0]["measure_ids"] == ["net-sales"]
        assert analytics_requests[0]["dimension_ids"] == ["family-dim"]
        assert analytics_requests[0]["visualization"]["type"] == "bar_horizontal"
        assert "Proyecto temporal" not in page.locator("select[name='dashboard-consolidation-project']").inner_text()

        indicator_template = page.locator('select[name="dashboard-consolidation-kpi-template"]')
        assert indicator_template.count() == 1
        assert page.locator(".dashboard-consolidation-kpi-domains button[aria-pressed='true']").inner_text() == "Ventas"
        assert page.locator(".dashboard-consolidation-kpi-status").inner_text() == "Disponible"
        indicator_template.select_option("sales.net")
        page.get_by_role("button", name="Ejecutar KPI").click()
        page.get_by_role("cell", name="Filtros").last.wait_for()
        assert "Los grupos concilian con el total general" in page.locator(".dashboard-consolidation-kpi-results").inner_text()
        assert indicator_execution_requests[-1]["expected_revision"] == 7
        assert indicator_execution_requests[-1]["candidate_id"] == "sales-net-candidate"
        assert indicator_execution_requests[-1]["dimension_id"] == "family-dim"

        page.get_by_role("button", name="Vendedores").click()
        assert page.locator(".dashboard-consolidation-kpi-domains button[aria-pressed='true']").inner_text() == "Vendedores"
        page.get_by_role("button", name="Ejecutar KPI").click()
        page.get_by_role("heading", name="Ventas por vendedor por Vendedor_ID").wait_for()
        assert indicator_execution_requests[-1]["candidate_id"] == "seller-sales-candidate"
        assert indicator_execution_requests[-1]["dimension_id"] == "seller-dim"

        page.locator('select[name="dashboard-consolidation-kpi-status"]').select_option("requires_configuration")
        assert "No hay objetivos comerciales validados." in page.locator(".dashboard-consolidation-kpi-reasons").inner_text()
        assert page.get_by_role("button", name="Ejecutar KPI").count() == 0
        assert len(indicator_evaluations) == 1
        page.locator('select[name="dashboard-consolidation-kpi-status"]').select_option("all")
        page.get_by_role("button", name="Inventario").click()
        assert page.locator(".dashboard-consolidation-kpi-domains button[aria-pressed='true']").inner_text() == "Inventario"
        page.locator('select[name="dashboard-consolidation-kpi-template"]').select_option("inventory.valued")
        page.get_by_role("button", name="Ejecutar KPI").click()
        page.get_by_role("heading", name="Valor del inventario por Producto_ID").wait_for()
        assert "225.00" in page.locator(".dashboard-consolidation-kpi-results").inner_text()
        assert indicator_execution_requests[-1]["candidate_id"] == "inventory-value-candidate"

        page.get_by_role("button", name="Compras").click()
        assert page.locator(".dashboard-consolidation-kpi-domains button[aria-pressed='true']").inner_text() == "Compras"
        page.locator('select[name="dashboard-consolidation-kpi-template"]').select_option("purchases.total")
        page.get_by_role("button", name="Ejecutar KPI").click()
        page.get_by_role("heading", name="Total de compras por Proveedor_ID").wait_for()
        assert "400.00" in page.locator(".dashboard-consolidation-kpi-results").inner_text()
        assert indicator_execution_requests[-1]["candidate_id"] == "purchase-total-candidate"

        page.locator('select[name="dashboard-consolidation-kpi-status"]').select_option("requires_configuration")
        assert "No se detectó una medida compatible de costo de compra." in page.locator(
            ".dashboard-consolidation-kpi-reasons"
        ).inner_text()
        assert page.get_by_role("button", name="Ejecutar KPI").count() == 0
        assert len(indicator_execution_requests) == 4

        page.locator('[name="dashboard-consolidation-indicator-draft-name"]').fill("KPIs de operaciones")
        page.get_by_role("button", name="Guardar como borrador").click()
        draft_selector = page.locator('select[name="dashboard-consolidation-indicator-draft"]')
        draft_selector.wait_for()
        page.wait_for_function(
            "() => [...document.querySelector('select[name=dashboard-consolidation-indicator-draft]').options]"
            ".some(option => option.textContent.includes('KPIs de operaciones'))"
        )
        assert "KPIs de operaciones" in draft_selector.locator("option").nth(0).inner_text()
        assert indicator_draft_requests[-1][0] == "POST"
        assert indicator_draft_requests[-1][1]["expected_project_revision"] == 7
        assert len(indicator_draft_requests[-1][1]["items"]) == 4
        assert "recalcular" in page.locator(".dashboard-consolidation-indicator-drafts").inner_text()

        page.get_by_role("button", name="Abrir y recalcular").click()
        page.get_by_text("Borrador «KPIs de operaciones» abierto y recalculado", exact=False).wait_for()
        assert len(indicator_execution_requests) == 8
        assert page.locator(".dashboard-consolidation-kpi-results .dashboard-consolidation-kpi-result").count() == 4
        page.get_by_role("button", name="Actualizar borrador seleccionado").click()
        page.wait_for_function("document.querySelector('.dashboard-consolidation-indicator-drafts')?.innerText.toLowerCase().includes('borrador privado')")
        assert indicator_draft_requests[-1][0] == "PUT"
        assert indicator_draft_requests[-1][1]["expected_draft_revision"] == 1
        assert len(indicator_draft_requests[-1][1]["items"]) == 4
        page.get_by_role("button", name="Eliminar borrador").click()
        page.get_by_text("Todavía no hay borradores KPI guardados para este proyecto.").wait_for()
        assert indicator_draft_requests[-1][0] == "DELETE"

        report_details.locator("summary").click()
        page.set_viewport_size({"width": 320, "height": 640})
        responsive_metrics = page.evaluate("""() => {
          const offenders = [...document.querySelectorAll('body *')].map(node => {
            const rect = node.getBoundingClientRect()
            return {tag: node.tagName, className: String(node.className?.baseVal ?? node.className ?? ''),
              left: Math.round(rect.left), right: Math.round(rect.right), width: Math.round(rect.width),
              overflowX: getComputedStyle(node).overflowX}
          }).filter(item => item.right > document.documentElement.clientWidth + 1).slice(0, 15)
          return {clientWidth: document.documentElement.clientWidth, scrollWidth: document.documentElement.scrollWidth,
            bodyWidth: document.body.scrollWidth, offenders}
        }""")
        assert responsive_metrics["scrollWidth"] <= responsive_metrics["clientWidth"], responsive_metrics
        page.screenshot(path=str(tmp_path / "dashboard-consolidation-origin.png"), full_page=True)
        page.evaluate("window.disposeDashboard()")
        assert not page_errors, page_errors
        assert not console_errors, console_errors
        browser.close()