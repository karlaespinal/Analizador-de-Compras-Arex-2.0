"""Controles F0 y recorrido F1. Sin red, proveedores, usuarios ni datos de producción."""
from collections import OrderedDict
from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.routes import arex
from backend.main import app
from backend.security import get_current_user
from backend.schemas.arex import ProjectPreviewContext
from backend.services.arex_agent import policy, project_preview
from backend.services.consolidation import projects
from backend.services.projected_settings import ProjectedSettingsError

CONTROL = Path(__file__).with_name("arex_f0_control.json")
URL = "/api/v1/arex/chat/stream"


def sample():
    # Dos artículos por familia, 48 líneas por artículo, importes exactos en centavos.
    amounts = [1500000, -150000, 2721250, 2721250, 5173750, 5173750]
    keys = [str(101 + i).zfill(6) for i in range(6)]
    sales = pd.DataFrame({
        "Venta_ID": list(range(288)), "Articulo_ID": keys * 48,
        "Venta_Neta_RD": [Decimal(n) / 100 for n in amounts] * 48,
        "Moneda": ["DOP"] * 288, "Cliente": ["DATO_PRIVADO"] * 288,
    })
    articles = pd.DataFrame({"Articulo_ID": keys, "Familia": ["A", "A", "B", "B", "C", "C"]})
    return sales, articles


def setup_project(owner, company, *frames):
    pid = projects.create_project(owner, company, "Ventas QA")["project_id"]
    entries = [(f"QA{i}.xlsx", name, name, df) for i, (name, df) in enumerate(
        zip(["Ventas", "Artículos", "Otra fuente"], frames or sample()))]
    items = projects.add_uploaded_sources(pid, owner, company, entries)
    return dict(project_id=pid, source_ids=[s["source_id"] for s in items], revision=1, storage_mode="temporary")


@pytest.fixture
def qa(monkeypatch):
    user = {"id": str(uuid4())}
    monkeypatch.setattr(projects, "_projects", OrderedDict())
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(arex, "_settings", lambda *_: pytest.fail("Se intentó usar el proveedor"))
    monkeypatch.setattr(arex, "_request_times_by_user", {})
    return user, TestClient(app)


def send(client, project, message="Ventas netas por familia", company=None, **options):
    body = dict(section="consolidacion-datos", message=message, company_id=company, project=project)
    body.update(options)
    return client.post(URL, json=body, headers={"X-AREX-Company": company} if company else {})


def read(response):
    assert response.status_code == 200, response.text[:200]
    assert "no-store" in response.headers["cache-control"]
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert events[-1] == {"done": True}
    assert events[0]["ui"]["type"] == "project_preview"
    data = events[0]["ui"]["data"]
    assert events[1] == {"text": data["summary"]}
    assert "DATO_PRIVADO" not in response.text
    return data


def test_f0_reference_and_channels_are_read_only(qa, monkeypatch):
    user, client = qa
    raw = CONTROL.read_text(encoding="utf8")
    assert sha256(raw.encode()).hexdigest() == "ad258c2b0049b3cdf73d8f12e60d77b73d8c4d2cf0c7168344169bf3edd8caf5"
    control = json.loads(raw)
    frames = sample()
    before = [frame.copy(deep=True) for frame in frames]
    ref = setup_project(user["id"], None, *frames)
    args = (ref["project_id"], user["id"], None)
    snapshot = projects.get_model_registry_project_snapshot(*args)
    monkeypatch.setattr(projects, "_persist_mutation", lambda *_: pytest.fail("Mutación inesperada"))
    answers = [read(send(client, ref, msg, channel=channel)) for msg, channel in [
        ("Ventas netas por familia", "texto"), ("Analiza las ventas por familia", "texto"),
        ("AREX, muéstrame las ventas por familia.", "voz")]]
    traces = [answer.pop("diagnostic_trace") for answer in answers]
    assert answers[0] == answers[1] == answers[2]
    assert len({trace["request_id"] for trace in traces}) == 3
    assert all(any(event["stage"] == "result.assembled" for event in trace["events"]) for trace in traces)
    e = answers[0]["evidence"]
    assert e["total"] == e["source_total"] == control["source_total"]
    assert e["currency"] == control["currency"]
    assert sorted(e["by_family"].values(), key=Decimal) == control["family_totals"]
    assert e["matched_rows"] == e["rows"] == control["rows"]
    assert e["unique_keys"] == control["keys"] and e["repetitions"] == control["repetitions"]
    assert e["filter_direction"] == control["filter"] and e["cardinality"] == control["cardinality"]
    assert frames[0].loc[frames[0].Articulo_ID == control["first_article"], "Venta_Neta_RD"].sum() == Decimal(control["first_article_total"])
    assert projects.get_model_registry_project_snapshot(*args) == snapshot
    for a, b in zip(before, frames):
        pd.testing.assert_frame_equal(a, b)


def test_company_and_user_boundaries(qa, monkeypatch):
    user, client = qa
    a, b = str(uuid4()), str(uuid4())
    membership = {a, b}

    def verify(actor, company):
        if company not in membership:
            raise ProjectedSettingsError("Acceso denegado", 403)

    monkeypatch.setattr(arex, "verify_projected_company", verify)
    first, second = [setup_project(user["id"], cid) for cid in [a, b]]
    assert read(send(client, first, company=a))["status"] == "ready"
    assert read(send(client, second, company=b))["status"] == "ready"
    assert send(client, first, company=b).status_code == 404
    assert send(client, {**first, "source_ids": second["source_ids"]}, company=a).status_code == 404
    assert send(client, first, company=a, company_id=b).status_code == 403
    membership.remove(a)
    assert send(client, first, company=a).status_code == 403
    user["id"] = str(uuid4())
    assert send(client, second, company=b).status_code == 404


def test_fail_closed_and_scope(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    for extra in (dict(publication=None), dict(dataset_id="otra"), dict(history=[]),
                  dict(data_enabled=False), dict(section="dashboard"), dict(filters={"id": "1"})):
        assert send(client, ref, **extra).status_code == 422
    assert send(client, {**ref, "revision": 0}).status_code == 409
    assert send(client, {**ref, "source_ids": ref["source_ids"] * 2}).status_code == 422
    monkeypatch.setattr(policy, "settings", lambda *_: policy.Capabilities(voice=False))
    assert send(client, ref, channel="voz").status_code == 403
    monkeypatch.setattr(policy, "settings", lambda *_: policy.Capabilities(query=False))
    assert send(client, ref).status_code == 403


@pytest.mark.parametrize("problem", ["orphan", "null", "duplicate", "one_to_one", "money",
                                    "currency", "line", "filtered", "ambiguous", "direction", "invented"])
def test_block_unsafe_or_incomplete(qa, problem, monkeypatch):
    user, client = qa
    sales, articles = sample()
    if problem == "orphan":
        sales.loc[1, "Articulo_ID"] = "999"
    if problem == "null":
        sales.loc[1, "Articulo_ID"] = None
    if problem == "duplicate":
        articles.loc[1, "Articulo_ID"] = articles.loc[0, "Articulo_ID"]
    if problem == "one_to_one":
        sales = sales.iloc[:6]
    if problem == "money":
        sales.loc[3, "Venta_Neta_RD"] = None
    if problem == "currency":
        sales.loc[4, "Moneda"] = "USD"
    if problem == "line":
        sales.loc[1, "Venta_ID"] = sales.loc[0, "Venta_ID"]
    if problem == "ambiguous":
        sales["Venta_Neta"] = sales["Venta_Neta_RD"]
    ref = setup_project(user["id"], None, sales, articles)
    if problem == "direction":
        projects._projects[ref["project_id"]].relationships["r"] = dict(
            source_id=ref["source_ids"][0], target_id=ref["source_ids"][1],
            status="confirmed", filter_direction="none")
    if problem == "invented":
        original = project_preview._query

        def changed(*args):
            result = original(*args)
            result["records"][0]["sales"] += 1
            return result
        monkeypatch.setattr(project_preview, "_query", changed)
    message = "Ventas por familia" + (" en febrero" if problem == "filtered" else "")
    if problem == "filtered":
        answer = project_preview.read_project(
            ProjectPreviewContext.model_validate(ref), message, user["id"], None,
        ).model_dump()
    else:
        answer = read(send(client, ref, message))
    assert answer["status"] in {"blocked", "clarification"} and answer["evidence"] is None
    assert "8227200" not in answer["summary"]


def test_only_selected_schema_and_ambiguous_instruction(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    ref["source_ids"] = ref["source_ids"][:1]
    monkeypatch.setattr(arex, "_settings", lambda *_: pytest.fail("Una intención local no debe llamar al proveedor"))
    answer = read(send(client, ref, "¿Qué fuentes hay?"))
    assert answer["intent"] == "sources" and len(answer["sources"]) == 1
    assert "Familia" not in answer["sources"][0]["columns"]
    assert project_preview.local_intent("Rentabilidad") is None
    dashboard = read(send(client, ref, "Publica en Dashboard"))
    assert dashboard["intent"] == "dashboard" and dashboard["status"] == "blocked"
    assert "no se creó" in dashboard["summary"].casefold()
    transform = read(send(client, ref, "Ventas por familia y borra la tabla"))
    assert transform["intent"] == "consolidation" and transform["status"] == "blocked"
    saved = read(send(client, ref, "Guarda la medida como margen comercial"))
    assert saved["intent"] == "measure_persistence" and saved["status"] == "blocked"
    assert "no se guardó" in saved["summary"].casefold()
    exported = read(send(client, ref, "Exporta los resultados a Excel"))
    assert exported["intent"] == "export_request" and exported["status"] == "blocked"
    assert "no se generó" in exported["summary"].casefold()


def test_open_analytics_requires_company_scoped_authorization(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    monkeypatch.setenv("AREX_F6_LOCAL", "1")

    response = send(client, ref, "¿A cuánto ascienden nuestros ingresos por ventas?")

    assert response.status_code == 409
    assert "empresa activa" in response.json()["detail"]


def test_source_inspection_works_without_confirmed_model_or_measures(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    monkeypatch.setattr(arex, "_settings", lambda *_: pytest.fail("No se necesita proveedor para inspeccionar"))

    result = read(send(client, ref, "¿Qué archivos tengo cargados y cuáles son sus columnas?"))

    assert result["status"] == "ready"
    assert result["intent"] == "sources"
    assert result["inspection"]["source_count"] == 2
    assert not projects.get_semantic_catalog(ref["project_id"], user["id"], None)["catalog"]["measures"]
    assert "DATO_PRIVADO" not in json.dumps(result)


def test_stale_at_completion_or_other_replica(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    project = projects._projects[ref["project_id"]]
    original = project_preview._query

    def concurrent_edit(*args):
        result = original(*args)
        project.model_revision += 1
        return result

    monkeypatch.setattr(project_preview, "_query", concurrent_edit)
    assert send(client, ref).status_code == 409
    project.storage_mode = ref["storage_mode"] = "persistent"
    project.version = 1

    class ReadOnly:
        def execute(self, sql, params):
            assert sql.lower().startswith("select revision") and params == (project.project_id, "qa", user["id"])
            return self

        def fetchone(self):
            return [2]

    @contextmanager
    def fake_connection(owner, company):
        yield ReadOnly(), "qa"

    monkeypatch.setattr(project_preview.storage, "transaction", fake_connection)
    assert send(client, ref).status_code == 409


@contextmanager
def project_browser(qa, *, allow_copy=False, include_writes=False):
    pw = pytest.importorskip("playwright.sync_api")
    user, client = qa
    root = Path(__file__).resolve().parents[2] / "frontend/native"
    requests, writes, errors = [], [], []

    def local(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path == "/api/v1/arex/voice/transcribe":
            route.fulfill(json={"transcript": "Ventas netas por familia"})
        elif url.path == "/api/v1/arex/configuration":
            route.fulfill(json={"configured": False})
        elif url.path.startswith("/api/"):
            # Opening a project now asks the local API to prepare its model and profile.
            if (request.method == "POST" and url.path.startswith("/api/v1/consolidation/projects/")
                    and url.path.endswith(("/model/auto-build", "/profile", "/analytics/auto-report"))):
                response = client.post(url.path + ("?" + url.query if url.query else ""), content=request.post_data_buffer,
                                       headers={"Content-Type": "application/json"})
                assert response.is_success
                return route.fulfill(status=response.status_code, json=response.json())
            if request.method == "POST" and url.path.endswith("/analytics/measures/approve"):
                response = client.request(
                    request.method, url.path + ("?" + url.query if url.query else ""),
                    content=request.post_data_buffer, headers={"Content-Type": "application/json"},
                )
                writes.append({"request": request.post_data_json, "response": response})
                route.fulfill(status=response.status_code, body=response.content,
                              content_type=response.headers["content-type"])
                return
            if request.method == "POST":
                assert url.path == URL or (allow_copy and url.path == "/api/v1/arex/project-drafts")
                requests.append(request.post_data_json)
                if request.post_data_json.get("message") in {
                    "Prueba de tabla", "Prueba KPI", "¿Qué medida define rentabilidad?",
                }:
                    ready = request.post_data_json["message"] != "¿Qué medida define rentabilidad?"
                    kpi = request.post_data_json["message"] == "Prueba KPI"
                    semantic_query = ({"status": "ready", "revision": request.post_data_json["project"]["revision"],
                                       "validation": "verified",
                                       "reconciliation": "reconciled", "certification": "not_certified",
                                       "query": {},
                                       "presentation": {
                                           "title": "Ventas netas" if kpi else "Ventas netas por Cliente",
                                           "kind": "kpi" if kpi else "chart_and_table",
                                           "metrics": [{"name": "Ventas netas", "value": "125", "unit": "DOP",
                                                        "currency": "DOP", "certification": "not_certified"}],
                                           "chart": None if kpi else {
                                               "type": "bar_horizontal", "dimension": "Cliente",
                                               "measure": "Ventas netas", "points": [{"label": "Ana", "value": "125"}],
                                               "shown_points": 1, "total_points": 1,
                                           },
                                           "table": {"columns": ["Ventas netas"] if kpi else ["Cliente", "Ventas netas"],
                                                     "row_count": 1, "result_field": "result.records"},
                                           "period": None,
                                       },
                                       "result": {"columns": ["Ventas netas"] if kpi else ["Cliente", "Ventas netas"],
                                                                  "records": [{"Ventas netas": "125"}] if kpi else
                                                                            [{"Cliente": "Ana", "Ventas netas": "125"}],
                                                                  "totals": {"Ventas netas": "125"},
                                                                  "total_rows": 1},
                                       "sources": [], "measures": ["Ventas netas"], "dimensions": ["Cliente"],
                                       "proposed_measures": [{"measure_id": "arex_ephemeral_1",
                                                              "source_id": request.post_data_json["project"]["source_ids"][0],
                                                              "name": "Margen bruto", "description": "Ventas netas agregadas",
                                                              "expression": "SUM(Venta_Neta_RD)",
                                                              "dependencies": ["Beneficio bruto", "Ventas netas"],
                                                              "unit": "%", "currency": None, "temporary": True,
                                                              "aggregation_type": "non_additive", "warnings": [],
                                                              "lifecycle": {"catalog_validation": "valid", "business_definition": "unapproved",
                                                                            "execution": "executed", "reconciliation": "reconciled",
                                                                            "certification": "not_certified", "persistence": "temporary"},
                                                              "certification": {"calculation_status": "reconciled",
                                                                                "certification_status": "not_certified",
                                                                                "checks": ["independent_value_reconciliation"],
                                                                                "reason": "La definición empresarial temporal no tiene aprobación."}}],
                                       "provider": "openai", "model": "test-model"}
                                      if ready else
                                      {"status": "clarification", "question": "¿Qué definición empresarial debo usar?"})
                    summary = "Consulta validada." if ready else "Se requiere una aclaración."
                    data = {"context": request.post_data_json["project"], "sources": [],
                            "status": "ready" if ready else "clarification", "intent": "analytics_query",
                            "analysis": None, "draft": None, "semantic_query": semantic_query,
                            "summary": summary, "plan": [], "evidence": None}
                    events = [{"ui": {"type": "project_preview", "data": data}},
                              {"text": data["summary"]}, {"done": True}]
                    route.fulfill(status=200, body="".join("data: " + json.dumps(event) + "\n\n" for event in events),
                                  content_type="text/event-stream")
                    return
            response = client.request(request.method, url.path + ("?" + url.query if url.query else ""),
                                      content=request.post_data_buffer, headers={"Content-Type": "application/json"})
            route.fulfill(status=response.status_code, body=response.content, content_type=response.headers["content-type"])
        elif url.path.startswith(("/js/", "/css/")):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript" if url.path.endswith(".js") else "text/css")
        else:
            route.fulfill(content_type="text/html", body='<link rel="stylesheet" href="/css/modules/consolidation.css"><main></main><aside></aside>')

    with pw.sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_default_timeout(5000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", local)
        page.goto("http://localhost/#/consolidacion-datos")
        # Wait for the initial model revision before typing into the project chat.
        with page.expect_response("**/analytics/auto-report") as report:
            page.evaluate("""async owner => {
              const {setDatasetOwner} = await import('/js/services/active-dataset.js')
              const {renderConsolidation} = await import('/js/modules/consolidation.js')
              const {renderArexChat} = await import('/js/modules/arex-chat.js')
              setDatasetOwner(owner)
              renderConsolidation(document.querySelector('main'), 'test')
              renderArexChat(document.querySelector('aside'), 'test', owner)
            }""", user["id"])
        assert report.value.ok
        report.value.finished()
        try:
            yield (page, requests, writes) if include_writes else (page, requests)
        finally:
            browser.close()
        assert not errors


def test_browser_button_and_chat_use_same_project(qa):
    user, _ = qa
    first = setup_project(user["id"], None)
    second = setup_project(user["id"], None)
    with project_browser(qa) as (page, requests):
        page.get_by_role("button", name="Analizar con AREX").click()
        page.get_by_role("button", name="Ver plan y resultado").click()
        page.locator("main .arex-project-evidence tfoot").wait_for()
        page.locator(".arex-native-launcher").click()
        page.get_by_label("Mensaje para Arex").fill("Ventas netas por familia")
        page.locator(".arex-native-send").click()
        page.locator("aside .arex-project-evidence tfoot").wait_for()
        assert requests[0] == requests[1]
        assert requests[0]["project"] == {**second, "revision": second["revision"] + 1}
        assert requests[0]["conversation_id"]
        # Dobles de entrada, transcripción y síntesis. No se abre un micrófono ni se genera audio.
        page.evaluate("""() => {
          navigator.mediaDevices.getUserMedia = async () => ({getTracks: () => []})
          window.AudioContext = class {
            createMediaStreamSource() { return {connect() {}} }
            createAnalyser() {
              const start = performance.now()
              return {getFloatTimeDomainData(samples) { samples.fill(performance.now() - start < 650 ? 0.05 : 0) }}
            }
          }
          window.MediaRecorder = class {
            static isTypeSupported() { return true }
            start() { this.state = 'recording' }
            stop() {
              this.state = 'inactive'
              this.ondataavailable?.({data: new Blob(['mock'])})
              this.onstop?.()
            }
          }
          window.speechSynthesis.speak = utterance => { window.testSpoken = utterance.text }
        }""")
        page.locator(".arex-native-voice-launch").click()
        page.wait_for_function("window.testSpoken?.includes('8227200.00 DOP')")
        assert requests[2] == {**requests[0], "channel": "voz"}
        page.locator(".arex-voice-end").first.click()
        page.locator(".arex-project-source-selection input[type=checkbox]").last.uncheck()
        assert not page.locator(".arex-project-evidence").count()
        page.get_by_role("button", name="Ver plan y resultado").click()
        page.get_by_text("Necesito una única columna", exact=False).wait_for()
        assert requests[-1]["project"]["source_ids"] == second["source_ids"][:1]
        assert requests[-1]["conversation_id"] == requests[0]["conversation_id"]
        page.get_by_label("Proyecto de consolidación").select_option(first["project_id"])
        page.locator(".consolidation-tab").nth(1).click()
        page.locator(".consolidation-preview-table").first.wait_for()
        assert not page.locator(".arex-project-preview").count()


def test_browser_inspects_multiple_sources_locally_without_consent_control(qa):
    user, _ = qa
    setup_project(user["id"], None)
    with project_browser(qa) as (page, requests):
        page.locator(".arex-native-launcher").click()
        assert not page.locator("aside .arex-project-external-consent").count()
        page.get_by_label("Mensaje para Arex").fill("Explícame qué información contiene cada archivo y cuántos registros tiene")
        page.locator(".arex-native-send").click()
        page.locator("aside .arex-source-inspection").first.wait_for()

        profile = page.locator("aside .arex-source-inspection").first
        profile_text = profile.inner_text()
        assert "Ventas" in profile_text and "Artículos" in profile_text
        assert "Venta_Neta_RD" in profile_text and "Familia" in profile_text
        assert "DATO_PRIVADO" not in profile_text
        assert "allow_external_metadata" not in requests[0]

        for index, message in enumerate(("Identifica posibles medidas y dimensiones", "Propón posibles relaciones entre las fuentes")):
            page.get_by_label("Mensaje para Arex").fill(message)
            page.locator(".arex-native-send").click()
            page.wait_for_function(
                f"() => document.querySelectorAll('aside .arex-source-inspection').length >= {index + 2}"
            )
        answers = page.locator("aside .arex-source-inspection")
        assert "Candidatos semánticos" in answers.nth(1).inner_text()
        assert "Relaciones candidatas" in answers.nth(2).inner_text()
        assert all("allow_external_metadata" not in request for request in requests)
        assert len(requests) == 3


def test_browser_semantic_planning_has_no_per_message_consent(qa, monkeypatch):
    user, _ = qa
    setup_project(user["id"], None)
    with project_browser(qa) as (page, requests):
        page.locator(".arex-native-launcher").click()
        assert not page.locator("aside .arex-project-external-consent").count()
        page.get_by_label("Mensaje para Arex").fill("Prueba de tabla")
        page.locator(".arex-native-send").click()
        page.locator("aside .arex-semantic-query table").wait_for()
        assert "allow_external_metadata" not in requests[0]

        page.get_by_label("Mensaje para Arex").fill("¿Qué medida define rentabilidad?")
        page.locator(".arex-native-send").click()
        page.get_by_text("Se requiere una aclaración.", exact=True).wait_for()
        assert "allow_external_metadata" not in requests[1]
        assert requests[1]["conversation_id"]

        page.get_by_label("Mensaje para Arex").fill("Ventas netas por familia")
        page.locator(".arex-native-send").click()
        page.locator("aside .arex-project-evidence tfoot").wait_for()
        assert "allow_external_metadata" not in requests[2]


def test_browser_renders_semantic_query_table(qa):
    user, _ = qa
    setup_project(user["id"], None)
    with project_browser(qa) as (page, requests):
        page.locator(".arex-native-launcher").click()
        assert not page.locator("aside .arex-project-external-consent").count()
        page.get_by_label("Mensaje para Arex").fill("Prueba de tabla")
        page.locator(".arex-native-send").click()
        table = page.locator("aside .arex-semantic-query table")
        table.wait_for()
        assert "Ana" in table.inner_text() and "125" in table.inner_text()
        assert page.get_by_text("Margen bruto · medida temporal, no guardada", exact=True).count() == 1
        measure = page.locator("aside .arex-temporary-measure")
        measure.locator("summary").click()
        assert "Estado del cálculo independiente · reconciled" in measure.inner_text()
        assert "Certificación · not_certified" in measure.inner_text()
        assert "unidades o monedas sin verificar" not in page.locator("aside .arex-semantic-query").inner_text()
        assert "Ventas netas por Cliente" in page.locator("aside .arex-semantic-query").inner_text()
        assert page.locator("aside .arex-semantic-chart-bar").count() == 1
        assert "125" in page.locator("aside .arex-semantic-chart").inner_text()
        assert "RD$125.00" in page.locator("aside .arex-semantic-metrics").first.inner_text()
        assert "Ver valor exacto" in page.locator("aside .arex-semantic-metrics").first.inner_text()
        assert "allow_external_metadata" not in requests[0]

        page.get_by_label("Mensaje para Arex").fill("Prueba KPI")
        page.locator(".arex-native-send").click()
        # The previous result also has metrics while the second stream is pending.
        latest = page.locator("aside .arex-semantic-query").nth(1)
        latest.locator(".arex-semantic-metrics").wait_for()
        assert latest.locator(".arex-semantic-chart").count() == 0
        assert "125" in latest.locator(".arex-semantic-metrics").inner_text()


def test_browser_can_explicitly_approve_and_save_temporary_measure(qa):
    user, _ = qa
    project = setup_project(user["id"], None)
    with project_browser(qa, include_writes=True) as (page, _, writes):
        dialog_values = iter([
            "Margen bruto definido como ventas netas agregadas.", "%", "",
        ])

        def answer_dialog(dialog):
            if dialog.type == "prompt":
                dialog.accept(next(dialog_values))
            else:
                dialog.accept()

        page.on("dialog", answer_dialog)
        page.get_by_role("button", name="Analizar con AREX").click()
        page.get_by_label("Objetivo del análisis").fill("Prueba de tabla")
        assert not page.locator("main .arex-project-external-consent").count()
        page.get_by_role("button", name="Ver plan y resultado").click()
        page.get_by_role("button", name="Revisar y aprobar definiciones para guardar").click()
        page.get_by_text("Las medidas permanecen no conciliadas y no certificadas.", exact=False).wait_for()

        assert len(writes) == 1
        saved = writes[0]["response"]
        assert saved.status_code == 200, saved.text
        payload = writes[0]["request"]
        assert payload["approve_business_definition"] is True
        assert payload["measures"][0]["business_definition"] == "Margen bruto definido como ventas netas agregadas."
        context = projects.get_semantic_catalog(project["project_id"], user["id"], None)
        measure = next(item for item in context["catalog"]["measures"] if item["name"] == "Margen bruto")
        assert measure["governance"]["approval_status"] == "approved"
        assert measure["governance"]["certification_status"] == "not_certified"
