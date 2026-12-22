"""Flujo del agente sobre sesiones efímeras sin red externa."""
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.schemas.projected import ProjectedCalculateRequest
from backend.services.arex_agent import policy
from backend.services.arex_agent.context import Context
from backend.services.arex_agent.orchestrator import Plan
from backend.services.arex_agent.proposals import (
    acknowledge_voice, apply_projected_proposal, cancel_conversation,
)
from backend.services.arex_agent.registry import dispatch
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.projected import calculate_projected
from backend.services.projected_sessions import delete_projected_result
from backend.tests.test_projected import _source, _request


@pytest.fixture
def session(monkeypatch):
    owner = "00000000-0000-4000-8000-000000000001"
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"id": owner})
    data = _source().assign(Marca=["Bosch", "Mahle", "Mahle"])
    key = create_data_session(owner, "datos.csv", data)
    result = calculate_projected(ProjectedCalculateRequest(**_request(key)), owner)
    ctx = Context(owner, key, None, result_id=result["result_id"], conversation_id="test",
                  mapping=result["mapping"], instruction="prueba de operación")
    try:
        yield ctx
    finally:
        policy.settings(owner, None, policy.Capabilities())
        delete_projected_result(ctx.result_id, owner)
        delete_data_session(key, owner)


def propose(ctx, **op):
    return dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": [op]})


@pytest.mark.parametrize("channel", ["texto", "voz"])
def test_search_confirm_cancel(session, channel):
    ctx = session
    ctx.channel = channel
    search = dict(source="proyectado", filters=[dict(column="Marca", value="Mahle")])
    assert dispatch(ctx, "buscar_articulos", search)["total"] == 2
    op = dict(op="update_rows", column="Sugerido de compra", previous=True, value=10)
    p = propose(ctx, **op)
    assert p["risk"] == 3 and p["units"] is not None and p["affected_rows"] == 2
    cancel_conversation(ctx)
    with pytest.raises(ValueError):
        apply_projected_proposal(p["proposal_id"], ctx.owner, None)
    p = propose(ctx, **op)
    key = p["proposal_id"]
    if channel == "voz":
        with pytest.raises(ValueError):
            apply_projected_proposal(key, ctx.owner, None, challenge=p["challenge"])
        assert not acknowledge_voice(ctx.owner, key, "sí")
        assert not acknowledge_voice("otro", key, "AREX confirmo " + p["challenge"])
        assert acknowledge_voice(ctx.owner, key, "AREX, confirmo " + p["challenge"])
    result = apply_projected_proposal(key, ctx.owner, None, challenge=p.get("challenge"))
    assert result["summary"]["final_units"] == result["summary"]["suggested_units"] + p["units"]
    ctx.result_version = result["version"]
    assert dispatch(ctx, "historial_proyectado", {})["changes"][0]["canal"] == channel
    with pytest.raises(ValueError):
        apply_projected_proposal(key, ctx.owner, None)


def test_permissions_and_partial(session):
    ctx = session
    client = TestClient(app)
    url = "/api/v1/arex/configuration/capabilities"
    config = client.get(url).json()["options"]
    assert client.post("/api/v1/arex/chat/stream", json=dict(message="borra", channel="voz", final=False)).status_code == 422
    op = dict(op="delete_rows", where_column="Código", where_value="A-1")
    p = propose(ctx, **op)
    assert client.put(url, json={**config, "delete": False}).status_code == 200
    assert client.post("/api/v1/arex/actions/" + p["proposal_id"] + "/apply", json={"confirmation": p["proposal_id"]}).status_code == 409
    assert ctx.projected().edit_version == 0
    with pytest.raises(ValueError):
        propose(ctx, **op)
    with pytest.raises(ValueError):
        propose(ctx, op="update_row", column="Descripción", where_column="Código", where_value="inexistente", value="x")


def test_add_quantity(session):
    p = propose(session, op="add_row", values={"Código": "D-4"}, quantity=100)
    assert p["after_sample"][0]["Cantidad ajustada"] == 100
    assert p["after_sample"][0]["Stock actual"] is None
    cancel_conversation(session)


def test_dashboard_tools(session):
    ctx = session
    assert dispatch(ctx, "navegar", dict(route="dashboard"))["ui"]["route"] == "dashboard"
    assert "historical_sales" in dispatch(ctx, "listar_graficos", {})["secciones"]["ventas"]
    with pytest.raises(ValueError):
        dispatch(ctx, "aplicar_filtros_dashboard", dict(filters={"Marca": "desconocida"}))
    assert dispatch(ctx, "aplicar_filtros_dashboard", dict(filters={"Marca": ["mahle", "Bosch"]},
                                                              sales_months=6))["rows"] == 3
    plan = Plan(ctx)
    chart = plan.run("mostrar_grafico", dict(categoria="ventas", grafico="historical_sales"))
    assert len(chart["data"]) == 6
    assert plan.events[0]["ui"]["chart"] == "historical_sales"
    assert dispatch(ctx, "aplicar_filtros_dashboard", dict(filters={}))["rows"] == 3
    assert not ctx.filters and not ctx.sales_months
    forecast = plan.run("abrir_pronostico", dict(level="codigo", selection="A-1", horizon=2))
    assert forecast["horizon"] == 2 and forecast["methods"]
    assert plan.events[-1]["ui"]["result"]["forecast"] == forecast["forecast"]


def test_chart_and_forecast_in_browser(session):
    pw = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[2] / "frontend/native"
    client = TestClient(app)
    ctx = session
    plan = Plan(ctx)
    plan.run("aplicar_filtros_dashboard", dict(categoria="ventas", filters={"Marca": "Mahle"}))
    plan.run("mostrar_grafico", dict(categoria="ventas", grafico="historical_sales"))
    plan.run("abrir_pronostico", dict(level="codigo", selection="A-1", horizon=2))

    def handle(route):
        req = route.request
        url = urlsplit(req.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path.startswith("/api/"):
            response = client.request(req.method, url.path, content=req.post_data_buffer,
                                      headers={"Content-Type": "application/json"})
            route.fulfill(status=response.status_code, body=response.content, content_type="application/json")
        elif url.path.startswith(("/js/", "/css/")):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript" if path.suffix == ".js" else "text/css")
        else:
            route.fulfill(content_type="text/html", body='<link rel="stylesheet" href="/css/modules/dashboard.css"><main></main>')

    with pw.sync_playwright() as engine:
        browser = engine.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.route("**/*", handle)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/#/proyectado")
        page.evaluate("""async source => {
          const {setActiveDataset} = await import('/js/services/active-dataset.js')
          setActiveDataset(source)
          const {requestView} = await import('/js/services/agent.js')
          const {renderDashboard} = await import('/js/modules/dashboard.js')
          window.show = ui => {
            if (!requestView(ui)) throw Error('Vista rechazada')
            renderDashboard(document.querySelector('main'), 'test')
          }
        }""", dict(dataset_id=ctx.dataset_id, mapping=ctx.mapping, filename="datos.csv", rows=3))
        for theme in ("light", "dark"):
            page.emulate_media(color_scheme=theme)
            page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            page.evaluate("ui => show(ui)", plan.events[1]["ui"])
            page.locator(".dashboard-native-chart-card.dashboard-agent-focus").wait_for()
            assert page.url.endswith("#/dashboard")
            page.get_by_text("Quitar filtros", exact=True).click()
            page.get_by_text("Quitar filtros", exact=True).wait_for(state="detached")
        page.evaluate("ui => show(ui)", plan.events[2]["ui"])
        page.locator(".dashboard-native-forecast .dashboard-agent-focus").wait_for()
        assert not errors
        browser.close()


def test_undo_last_version_and_reject_stale(session):
    ctx = session
    first = propose(ctx, op="update_row", column="Sugerido de compra", where_column="Código",
                    where_value="A-1", value=57)
    applied = apply_projected_proposal(first["proposal_id"], ctx.owner, None)
    ctx.result_version = applied["version"]
    assert ctx.projected().dataframe.loc[0, "Cantidad manual"] == 57
    with pytest.raises(ValueError):
        dispatch(ctx, "deshacer_proyectado", {"marca": "Mahle"})
    undo = dispatch(ctx, "deshacer_proyectado", {"marca": "Bosch"})
    stale = dispatch(ctx, "deshacer_proyectado", {})
    restored = apply_projected_proposal(undo["proposal_id"], ctx.owner, None)
    assert restored["summary"]["suggested_units"] == restored["summary"]["final_units"]
    with pytest.raises(ValueError):
        apply_projected_proposal(stale["proposal_id"], ctx.owner, None)


def test_recover_batch_and_unchanged_source(session):
    ctx = session
    filters = [dict(column="Marca", value="Mahle")]
    original = ctx.dataset().dataframe.copy()
    p = propose(ctx, op="delete_rows", filters=filters)
    assert len(ctx.projected().dataframe) == 3
    ctx.result_version = apply_projected_proposal(p["proposal_id"], ctx.owner, None)["version"]
    assert len(ctx.projected().dataframe) == 1
    recover = propose(ctx, op="add_row", filters=filters)
    assert recover["affected_rows"] == 2 and recover["risk"] == 3
    ctx.result_version = apply_projected_proposal(recover["proposal_id"], ctx.owner, None)["version"]
    assert len(ctx.projected().dataframe) == 3
    assert original.equals(ctx.dataset().dataframe)


def test_voice_transcription_and_failure(session, monkeypatch):
    from backend.api.routes import arex
    ctx = session
    ctx.channel = "voz"
    p = propose(ctx, op="delete_rows", where_column="Código", where_value="A-1")
    key = p["proposal_id"]
    monkeypatch.setattr("backend.api.routes.arex.get_user_gemini_api_key", lambda _: "dummy")
    monkeypatch.setattr(arex, "transcribe_audio", lambda *_: "AREX, confirmo " + p["challenge"])
    client = TestClient(app)
    url = "/api/v1/arex/voice/transcribe"
    files = {"audio": ("test.webm", b"test", "audio/webm")}
    response = client.post(url, files=files, data={"proposal_id": key})
    assert response.json()["verified_proposal"] == key
    assert len(ctx.projected().dataframe) == 3
    assert client.post("/api/v1/arex/actions/" + key + "/apply", json={"challenge": p["challenge"], "confirmation": key}).status_code == 200

    def offline(*args):
        raise ConnectionError("unavailable")

    monkeypatch.setattr(arex, "transcribe_audio", offline)
    assert client.post(url, files=files).status_code == 502


def test_selected_rows(session):
    ctx = session
    ctx.section = "proyectado"
    ctx.selected = ["A-1", "B-2"]
    result = dispatch(ctx, "buscar_articulos", dict(source="proyectado", selected_rows=True))
    assert result["total"] == 2
    p = propose(ctx, op="update_rows", selected_rows=True, column="Sugerido de compra", value=20)
    assert p["affected_rows"] == 2 and p["operations"][0]["resolved_filters"] == [{"selected_codes": ctx.selected}]
    cancel_conversation(ctx)
    ctx.selected.append("missing")
    with pytest.raises(ValueError):
        propose(ctx, op="delete_rows", selected_rows=True)


def test_import_lineal_same_source_restore_and_duplicates(session):
    ctx = session
    with pytest.raises(ValueError, match="ya presentes"):
        dispatch(ctx, "incorporar_datos_lineal", {"code": "A-1"})
    removed = propose(ctx, op="delete_rows", where_column="Código", where_value="A-1")
    ctx.result_version = apply_projected_proposal(removed["proposal_id"], ctx.owner, None)["version"]
    p = dispatch(ctx, "incorporar_datos_lineal", {"code": "A-1", "quantity": 17})
    assert p["lineal_id"] == ctx.dataset_id and p["affected_rows"] == 1
    ctx.result_version = apply_projected_proposal(p["proposal_id"], ctx.owner, None)["version"]
    row = ctx.projected().dataframe.iloc[-1]
    assert row["Descripción"] == "Tornillo" and row["Cantidad ajustada"] == 17
    assert ctx.projected().detail.deleted is None


def test_import_lineal_another_source(session):
    from backend.services.data_sessions import get_data_session
    ctx = session
    data = _source().assign(Marca=["Mahle", "Bosch", "Mahle"], SKU=["X", "Y", "Z"])
    key = create_data_session(ctx.owner, "adicional.xlsx", data.copy())
    ctx.lineal_id, ctx.lineal_version = key, 0
    try:
        args = {"filters": [{"column": "Marca", "value": "Mahle"}]}
        p = dispatch(ctx, "incorporar_datos_lineal", args)
        assert p["risk"] == 3 and p["affected_rows"] == 2
        assert len(ctx.projected().dataframe) == 3
        source = get_data_session(key, ctx.owner)
        source.edit_version += 1
        with pytest.raises(ValueError):
            apply_projected_proposal(p["proposal_id"], ctx.owner, None)
        assert ctx.projected().edit_version == 0
        ctx.lineal_version = 1
        p = dispatch(ctx, "incorporar_datos_lineal", args)
        ctx.result_version = apply_projected_proposal(p["proposal_id"], ctx.owner, None)["version"]
        assert set(ctx.projected().dataframe["Código"]) == {"A-1", "B-2", "A-3", "X", "Z"}
        assert source.dataframe.equals(data)
        assert audit_history_for_import(ctx)["lineal_id"] == key
    finally:
        delete_data_session(key, ctx.owner)


def audit_history_for_import(ctx):
    from backend.services.arex_agent.audit import history
    return next(e for e in history(ctx.owner, ctx.company) if e["status"] == "applied"
                and e.get("target") == ctx.result_id)


@pytest.mark.parametrize("who,company", [
    ("00000000-0000-4000-8000-000000000002", None),
    ("00000000-0000-4000-8000-000000000003", "00000000-0000-4000-8000-000000000004"),
])
def test_lineal_isolation(session, who, company):
    session.lineal_id = create_data_session(who, "ajeno.csv", _source(), company)
    session.lineal_version = 0
    try:
        with pytest.raises(ValueError):
            dispatch(session, "incorporar_datos_lineal", {"code": "A-1"})
        assert session.projected().edit_version == 0
    finally:
        delete_data_session(session.lineal_id, who)


def test_explain_calculated_purchase(session):
    facts = dispatch(session, "explicar_sugerido", {"code":"A-1"})
    assert facts["revision"] == 0
    assert facts["values"]["Stock actual"] == 0
    assert facts["values"]["Lead time (días)"] == 7
    assert facts["values"]["Sugerido de compra"] == session.projected().dataframe.loc[
        lambda df: df["Código"] == "A-1", "Sugerido de compra"].iloc[0]
    with pytest.raises(ValueError):
        dispatch(session, "explicar_sugerido", {"code":"UNKNOWN"})
    counts = dispatch(session, "duplicados_lineal", {"columns":["Marca"]})
    assert counts["repeated_rows"] == 2 and counts["extra_rows"] == 1
