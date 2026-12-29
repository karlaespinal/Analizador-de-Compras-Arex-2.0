"""Validación Chromium del diagnóstico automático de fuentes recién cargadas."""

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
import { renderConsolidation, disposeConsolidation } from '/js/modules/consolidation.js'
renderConsolidation(document.querySelector('#host'), 'profile-test-token')
window.disposeConsolidation = disposeConsolidation
</script></body></html>"""


def test_upload_runs_and_shows_all_source_profiles_without_sample_values(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    page_errors = []
    console_errors = []
    project_profiles = []
    automatic_reports = []
    automatic_model_builds = []
    relationship_detections = []
    served_requests = []
    sources = []
    model_state = {"tables": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}

    project = {
        "project_id": "project-profile", "name": "Proyecto sintético", "storage_mode": "temporary",
        "version": 0, "source_count": 0, "total_rows": 0, "total_columns": 0, "expires_in_seconds": 900,
    }
    profile = {
        "project_id": project["project_id"],
        "sources": [{
            "source_id": "sales-source", "logical_name": "Ventas", "row_count": 3, "column_count": 2,
            "columns": [
                {"name": "Importe", "normalized_name": "importe", "data_type": "int64",
                 "suggested_type": "integer", "semantic_type": "monetary_amount", "row_count": 3,
                 "non_null_count": 3, "null_count": 0, "null_percentage": 0, "unique_values": 3,
                 "duplicate_values": 0, "cardinality": "medium", "min_length": 1, "max_length": 2,
                 "common_patterns": [], "frequent_values": [{"value": "SECRET_SAMPLE", "count": 1}],
                 "minimum": 10, "maximum": 30, "mean": 20, "median": 20,
                 "standard_deviation": 10, "outlier_count": 0, "primary_key_candidate": False,
                 "foreign_key_candidate": False},
                {"name": "Fecha", "normalized_name": "fecha", "data_type": "object",
                 "suggested_type": "date", "semantic_type": "date", "row_count": 3,
                 "non_null_count": 2, "null_count": 1, "null_percentage": 33.33, "unique_values": 2,
                 "duplicate_values": 0, "cardinality": "low", "min_length": 10, "max_length": 10,
                 "common_patterns": [], "frequent_values": [], "minimum": "2026-01-01",
                 "maximum": "2026-01-02", "mean": None, "median": None,
                 "standard_deviation": None, "outlier_count": None, "primary_key_candidate": False,
                 "foreign_key_candidate": False},
            ],
        }],
    }

    def serve(route):
        url = urlsplit(route.request.url)
        served_requests.append(route.request.url)
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/tests/consolidation-profile.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in {".js", ".css"}:
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(path=target, content_type=content_type)
        if url.path == "/api/v1/consolidation/projects" and route.request.method == "GET":
            return route.fulfill(json={"projects": [{**project}]})
        if url.path == "/api/v1/consolidation/projects/project-profile" and route.request.method == "GET":
            current_project = {**project, "source_count": len(sources),
                               "total_rows": sum(item["rows"] for item in sources),
                               "total_columns": sum(len(item["columns"]) for item in sources)}
            return route.fulfill(json=current_project)
        if url.path == "/api/v1/consolidation/projects/project-profile/sources":
            if route.request.method == "GET":
                return route.fulfill(json={"project_id": project["project_id"], "sources": sources})
            if route.request.method == "POST":
                sources[:] = [{"source_id": "sales-source", "logical_name": "Ventas", "filename": "ventas.csv",
                               "sheet": None, "rows": 3, "columns": ["Importe", "Fecha"],
                               "source_kind": "upload"}]
                return route.fulfill(status=201, json={"project_id": project["project_id"], "sources": sources})
        if url.path.endswith("/sources/inspect") and route.request.method == "POST":
            return route.fulfill(json={"files": [{"file_index": 0, "filename": "ventas.csv",
                                                    "format": "csv", "size_bytes": 24, "sheets": []}]})
        if url.path.endswith("/relationships") and route.request.method == "GET":
            return route.fulfill(json={"project_id": project["project_id"], "relationships": []})
        if url.path.endswith("/relationships/detect") and route.request.method == "POST":
            relationship_detections.append(url.path)
            return route.fulfill(json={"project_id": project["project_id"], "relationships": []})
        if url.path.endswith("/model"):
            return route.fulfill(json={"project_id": project["project_id"], "revision": 0,
                                       "model": model_state})
        if url.path.endswith("/model/auto-build") and route.request.method == "POST":
            automatic_model_builds.append(url.path)
            model_state.clear()
            model_state.update({
                "tables": [{"source_id": "sales-source", "x": 80, "y": 80,
                            "expanded": False, "classification": "unclassified"}],
                "viewport": {"x": 0, "y": 0, "zoom": 1}, "auto_generated": True,
            })
            return route.fulfill(json={
                "project_id": project["project_id"], "revision": 0, "status": "built",
                "model": model_state,
                "added_source_count": 1, "diagnostics": None,
            })
        if url.path.endswith("/pipelines"):
            return route.fulfill(json={"project_id": project["project_id"], "revision": 0,
                                       "pipelines": [], "quality_rules": []})
        if url.path.endswith("/analytics/catalog"):
            return route.fulfill(json={"project_id": project["project_id"], "revision": 0,
                                       "catalog": {"tables": [], "dimensions": [], "measures": [], "hierarchies": []}})
        if url.path.endswith("/profile") and route.request.method == "POST":
            project_profiles.append(url.path)
            return route.fulfill(json=profile)
        if url.path.endswith("/analytics/auto-report") and route.request.method == "POST":
            automatic_reports.append(url.path)
            return route.fulfill(json={
                "project_id": project["project_id"], "revision": 0, "status": "no_safe_kpis",
                "mode": "read_only_temporary_draft", "source_count": len(sources), "rows_profiled": 3,
                "widgets": [], "catalog": {"measures": [], "dimensions": [], "hierarchies": []},
                "discovered": [], "excluded": [], "quality_signals": [],
                "disclaimer": "Borrador local; no se certifica.",
            })
        if url.path.endswith("/sources/sales-source/profile"):
            return route.fulfill(json=profile["sources"][0])
        if url.path.endswith("/sources/sales-source/preview"):
            return route.fulfill(json={"source_id": "sales-source", "rows": 3, "columns": ["Importe", "Fecha"],
                                       "page": 1, "page_size": 50, "records": []})
        return route.abort()

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 820})
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.route("**/*", serve)
        page.goto("https://arex.test/tests/consolidation-profile.html")
        try:
            page.locator(".consolidation-tabs").wait_for(timeout=5000)
        except Exception as error:
            raise AssertionError({"body": page.locator("body").inner_text(), "page_errors": page_errors,
                                  "console_errors": console_errors, "served": served_requests}) from error
        page.get_by_role("tab", name="Fuentes de Datos").click()
        page.locator('input[type="file"]').set_input_files({
            "name": "ventas.csv", "mimeType": "text/csv", "buffer": b"Importe,Fecha\n10,2026-01-01\n20,2026-01-02\n30,\n",
        })
        page.get_by_role("button", name="Agregar fuentes seleccionadas").wait_for()
        page.get_by_role("button", name="Agregar fuentes seleccionadas").click()
        try:
            page.get_by_text("Diagnóstico inicial de fuentes").wait_for(timeout=5000)
        except Exception as error:
            raise AssertionError({"body": page.locator("body").inner_text(), "profiles": project_profiles,
                                  "sources": sources, "served": served_requests}) from error
        page.get_by_text("1 fuente perfilada", exact=False).wait_for()
        assert page.get_by_text("Ventas", exact=True).count() >= 1
        assert page.get_by_text("Importe", exact=True).count() >= 1
        assert page.get_by_text("Fecha", exact=True).count() >= 1
        assert "SECRET_SAMPLE" not in page.locator("body").inner_text()
        assert len(project_profiles) == 1
        assert relationship_detections == []
        page.get_by_role("tab", name="Resumen").click()
        page.get_by_text("Informe automático · borrador").wait_for(timeout=5000)
        page.get_by_text("No se encontró un KPI inequívoco para calcular automáticamente.").wait_for(timeout=5000)
        assert len(automatic_reports) == 1
        assert len(automatic_model_builds) == 1
        page.get_by_role("tab", name="Modelador de Datos").click()
        page.get_by_text("Mapa inicial generado automáticamente.", exact=False).wait_for(timeout=5000)
        page.screenshot(path=str(tmp_path / "consolidation-initial-profile.png"), full_page=True)
        page.evaluate("window.disposeConsolidation()")
        assert not page_errors, page_errors
        assert not console_errors, console_errors
        browser.close()