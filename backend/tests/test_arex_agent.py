"""Pruebas sin tráfico externo para el agente web."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from google import genai

from backend.main import app
from backend.security import get_current_user
from backend.services import arex_tools, integration
from backend.services.arex_agent.context import Context
from backend.services.arex_agent.orchestrator import Plan
from backend.services.arex_agent.registry import TOOLS, dispatch
from backend.services.arex_agent.proposals import _pending, apply_projected_proposal as apply
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.projected_sessions import create_projected_result, delete_projected_result


@pytest.fixture
def ctx():
    owner = "agent-tests"
    source = pd.DataFrame(dict(SKU=["A", "B", "C"], Stock=[10, 20, 30], Marca=["X", "X", "Y"]))
    key = create_data_session(owner, "inventario.csv", source)
    context = Context(owner, key, None, conversation_id="uno")
    try:
        yield context
    finally:
        delete_data_session(key, owner)
        if context.dataset_id != key:
            delete_data_session(context.dataset_id, owner)


def propose(ctx, **op):
    return dispatch(ctx, "editar_datos", {"operaciones": [op]})["proposal_id"]


def test_scope_and_registry(ctx):
    assert len(TOOLS) == len(arex_tools.AREX_TOOL_DECLARATIONS)
    assert all(t.confirmation == (t.kind == "WRITE") for t in TOOLS.values())
    with pytest.raises(ValueError):
        Context("other", ctx.dataset_id, None).dataset()
    with pytest.raises(ValueError):
        Context(ctx.owner, ctx.dataset_id, "other").dataset()
    ctx.role = "usuario_estandar"
    with pytest.raises(ValueError):
        propose(ctx, op="set_value", column="Stock", value=1)
    with pytest.raises(ValueError):
        dispatch(ctx, "navegar", {"route": "javascript:alert(1)"})
    with pytest.raises(ValueError):
        dispatch(ctx, "aplicar", {})
    with pytest.raises(ValueError):
        dispatch(ctx, "analizar_dashboard", {"company_id": "other"})


def test_memory_percentage_and_conflict(ctx):
    dispatch(ctx, "buscar_articulos", {"filters": [{"column": "Marca", "value": "X"}]})
    key = propose(ctx, op="increase_percentage", column="Stock", value=10, previous=True)
    stale = propose(ctx, op="set_value", column="Stock", value=9)
    assert ctx.dataset().dataframe.Stock.tolist() == [10, 20, 30]
    with pytest.raises(ValueError):
        apply(key, ctx.owner, "other")
    assert apply(key, ctx.owner, None)["version"] == 1
    with pytest.raises(ValueError):
        apply(stale, ctx.owner, None)
    ctx.dataset_version = 1
    assert ctx.dataset().dataframe.Stock.tolist() == [11, 22, 30]
    with pytest.raises(ValueError):
        propose(ctx, op="increase_percentage", column="Stock", value=10, previous=True)


def test_concurrent_apply(ctx):
    key = propose(ctx, op="add_row", key="SKU", values={"SKU": "D", "Marca": "Y", "Stock": 5})

    def confirm(_):
        try:
            return apply(key, ctx.owner, None)["version"]
        except ValueError:
            return -1

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(confirm, range(2))) == [-1, 1]
    ctx.dataset_version = 1
    assert ctx.dataset().dataframe.SKU.tolist() == ["A", "B", "C", "D"]


def test_expiry_and_cancel(ctx):
    for expired in (False, True):
        key = propose(ctx, op="update_row", column="Stock", where_column="SKU", where_value="A", value=5)
        if expired:
            _pending[key]["expires_at"] -= timedelta(hours=1)
        else:
            assert arex_tools.discard_projected_proposal(key, ctx.owner)
        with pytest.raises(ValueError):
            apply(key, ctx.owner, None)


def test_stable_id_and_suggestion(ctx):
    frames = [create_projected_result(ctx.owner, str(i), 2, False,
              pd.DataFrame({"Código": ["A", "B"], "Sugerido de compra": [1, 10]})) for i in range(2)]
    try:
        ctx.result_id = frames[0].result_id
        proposal = dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": [
            dict(op="update_row", column="Sugerido de compra", value=5, where_column="Código", where_value="B")
        ]})
        apply(proposal["proposal_id"], ctx.owner, None)
        assert frames[0].dataframe["Cantidad ajustada"].tolist() == [1, 5]
        assert frames[0].dataframe["Sugerido de compra"].tolist() == [1, 10]
        assert frames[1].edit_version == 0
    finally:
        for item in frames:
            delete_projected_result(item.result_id, ctx.owner)


def test_real_integration(ctx):
    session = integration.create_integration_session(ctx.owner, [
        ("a.csv", b"SKU;Stock\nA;1\nB;2\n"), ("b.csv", b"Code;Cost\nA;10\nA;11\nB;20\n")])
    ctx.integration_id = session["integration_id"]
    try:
        a, b = dispatch(ctx, "consultar_fuentes", {})["sources"]
        args = dict(principal_source_id=a["source_id"], sources=[
            dict(source_id=b["source_id"], columns=["Cost"], duplicate_policy="first",
                 connectors=[dict(principal_column="SKU", source_column="Code")])])
        diagnostics = dispatch(ctx, "diagnosticar_integracion", args)
        assert diagnostics["diagnostics"][0]["grupos_duplicados"] == 1
        proposal = dispatch(ctx, "proponer_integracion", args)
        assert proposal["after_sample"][0]["grupos_duplicados"] == 1
        assert apply(proposal["proposal_id"], ctx.owner, None)["result"]["rows"] == 2
    finally:
        integration.delete_integration_session(ctx.integration_id, ctx.owner)


def test_large_source_redaction_and_plan_limit(ctx):
    key = create_data_session(ctx.owner, "big.csv", pd.DataFrame({
        "n": range(20000), "marca": ["X"] * 20000, "password": ["privado"] * 20000}))
    try:
        ctx.dataset_id = key
        plan = Plan(ctx)
        rows = plan.run("buscar_articulos", {})
        assert rows["total"] == 20000 and len(rows["sample"]) == 10
        assert "privado" not in str(rows)
        assert plan.run("generar_grafico", {"group": "marca", "metric": "n"})["series"][0]["value"] == sum(range(20000))
        with pytest.raises(ValueError):
            plan.run("buscar_articulos", {})
    finally:
        delete_data_session(key, ctx.owner)


def fake_gemini(monkeypatch, calls):
    class Client:
        def __init__(self, **kwargs):
            self.models = self

        def generate_content(self, **kwargs):
            name, args = calls.pop(0)
            if name == "error":
                raise RuntimeError("secret")
            part = SimpleNamespace(function_call=SimpleNamespace(name=name, args=args))
            return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])

        def close(self):
            pass

    monkeypatch.setattr(genai, "Client", Client)
    monkeypatch.setattr("backend.api.routes.arex.get_user_gemini_api_key", lambda _: "dummy")


def test_stream_stops_after_failure(ctx, monkeypatch):
    calls = [("unknown", {}), ("editar_datos", {})]
    fake_gemini(monkeypatch, calls)
    app.dependency_overrides[get_current_user] = lambda: {"id": ctx.owner}
    try:
        client = TestClient(app)
        body = dict(dataset_id=ctx.dataset_id, message="Analiza", conversation_id="test")
        response = client.post("/api/v1/arex/chat/stream", json=body)
        assert "No pude" in response.text and len(calls) == 1
        calls[:] = [("error", {})]
        response = client.post("/api/v1/arex/chat/stream", json=body)
        assert "error" in response.text and "secret" not in response.text
    finally:
        app.dependency_overrides.pop(get_current_user)


def test_confirmed_dashboard_chart_and_filters(ctx):
    proposal = dispatch(ctx, "proponer_grafico_dashboard", {"metric": "Stock", "group": "Marca"})
    assert not ctx.dataset().charts
    apply(proposal["proposal_id"], ctx.owner, None)
    result = dispatch(ctx, "consultar_kpi", {})
    assert result["charts"]["arex_0"]["data"][0]["value"] == 30
    filtered = dispatch(ctx, "aplicar_filtros_dashboard", {"filters": {"Marca": "X"}})
    assert filtered["rows"] == 2
    assert filtered["ui"]["tab"] == "resumen"


def test_verified_transfer_and_publish(ctx):
    from backend.tests.test_projected import _source, _request
    from backend.schemas.projected import ProjectedCalculateRequest
    from backend.services.projected import calculate_projected, publish_projected_result
    delete_data_session(ctx.dataset_id, ctx.owner)
    ctx.dataset_id = create_data_session(ctx.owner, "sales.csv", _source())
    ctx.mapping = _request(ctx.dataset_id)["mapping"]
    proposal = dispatch(ctx, "enviar_a_proyectado", {})
    assert apply(proposal["proposal_id"], ctx.owner, None)["transfer"]
    ctx.result_id = calculate_projected(ProjectedCalculateRequest(**_request(ctx.dataset_id)), ctx.owner)["result_id"]
    published = publish_projected_result(ctx.result_id, ctx.owner)
    try:
        filters = dispatch(ctx, "filtrar_proyectado", {"search": "A-1"})
        assert filters["total"] == 1
        op = dict(op="delete_rows", where_column="Código", where_value="A-1")
        preview = dispatch(ctx, "proponer_cambios_proyectado", dict(operaciones=[op]))
        assert apply(preview["proposal_id"], ctx.owner, None)["publication"]["rows"] == 2
        ctx.result_version = 1
        op = dict(op="add_row", code="A-1")
        preview = dispatch(ctx, "proponer_cambios_proyectado", dict(operaciones=[op]))
        assert apply(preview["proposal_id"], ctx.owner, None)["publication"]["rows"] == 3
        ctx.result_version = 2
        with pytest.raises(ValueError):
            dispatch(ctx, "proponer_cambios_proyectado", dict(operaciones=[op]))
    finally:
        delete_data_session(published["dataset_id"], ctx.owner)
        delete_projected_result(ctx.result_id, ctx.owner)


def test_mixed_operation_rollback_and_duplicate_key(ctx):
    with pytest.raises(ValueError):
        dispatch(ctx, "editar_datos", dict(operaciones=[
            dict(op="add_value_column", column="Extra", value=1),
            dict(op="update_row", column="Stock", value=5, where_column="Marca", where_value="X"),
        ]))
    assert "Extra" not in ctx.dataset().dataframe
    with pytest.raises(ValueError):
        propose(ctx, op="add_row", key="SKU", values=dict(SKU="A", Stock=8, Marca="X"))


def test_no_data_mode_and_invalid_navigation(ctx):
    ctx.data_enabled = False
    with pytest.raises(ValueError):
        Plan(ctx).run("buscar_articulos", {})
    plan = Plan(ctx)
    plan.run("navegar", dict(route="dashboard", tab="ventas"))
    assert plan.events[0]["ui"]["route"] == "dashboard"
    with pytest.raises(ValueError):
        plan.run("navegar", dict(route="dashboard", script="injection"))


def test_role_revoked_before_confirmation(monkeypatch):
    from backend.api.routes import arex as routes
    company = "11111111-1111-4111-8111-111111111111"
    owner = "revoked"
    key = create_data_session(owner, "test.csv", pd.DataFrame({"stock": [1]}), company)
    ctx = Context(owner, key, company, role="analista")
    proposal_id = propose(ctx, op="set_value", column="stock", value=9)
    app.dependency_overrides[get_current_user] = lambda: {"id": owner}
    monkeypatch.setattr(routes, "verify_projected_company", lambda *_: None)
    monkeypatch.setattr(routes, "company_role", lambda *_: "usuario_estandar")
    try:
        response = TestClient(app).post(f"/api/v1/arex/actions/{proposal_id}/apply", json={"company_id": company})
        assert response.status_code == 403
        assert ctx.dataset().dataframe.stock.tolist() == [1]
    finally:
        arex_tools.discard_projected_proposal(proposal_id, owner, company)
        delete_data_session(key, owner)
        app.dependency_overrides.pop(get_current_user)


def test_adjustment_uses_supplier_rules(ctx):
    frame = pd.DataFrame({"Código": ["A"], "Sugerido de compra": [12],
                          "Mínimo proveedor origen": [10], "Múltiplo proveedor origen": [6]})
    result = create_projected_result(ctx.owner, "original", 1, False, frame)
    result.config = {"min_pedido": 0, "multiplo": 1}
    ctx.result_id = result.result_id
    try:
        op = dict(op="update_row", column="Sugerido de compra", value=7, where_column="Código", where_value="A")
        proposal = dispatch(ctx, "proponer_cambios_proyectado", dict(operaciones=[op]))
        assert proposal["after_sample"][0]["Cantidad ajustada"] == 12
        arex_tools.discard_projected_proposal(proposal["proposal_id"], ctx.owner)
    finally:
        delete_projected_result(result.result_id, ctx.owner)


def test_sales_ranking_across_all_rows_and_brand_variants(ctx):
    session = create_projected_result(ctx.owner, "ventas", 4, False, pd.DataFrame({
        "Código": ["a", "a", "b", "c"], "Marca": ["A", "a ", "B", "B"],
        "Descripción": ["Uno", "Uno", "Dos", "Tres"], "Unidades vendidas histórico": [8, 7, 9, 10],
    }))
    ctx.result_id = session.result_id
    try:
        result = dispatch(ctx, "ranking_ventas", dict(source="proyectado"))
        assert result["brands"] == [dict(marca="B", unidades=19)]
        assert result["articles"][0]["codigo"] == "a"
        assert result["articles"][0]["unidades"] == 15
        assert dispatch(ctx, "ranking_ventas", dict(source="proyectado", marca="B"))["articles"][0]["codigo"] == "c"
        ctx.result_version = 99
        with pytest.raises(ValueError):
            dispatch(ctx, "ranking_ventas", dict(source="proyectado"))
    finally:
        delete_projected_result(session.result_id, ctx.owner)


def test_ranking_request_without_provider(ctx, monkeypatch):
    from backend.api.routes import arex as routes
    from backend.services.arex_agent.sales import direct_request
    message = "Quiero que analices en proyectado y me busques dentro de toda la información en el apartado de marca, cuál es la marca y el artículo más vendido que tenemos en proyectado."
    assert direct_request(message)
    assert not direct_request("Busca el artículo más vendido de la marca Toyota")
    assert not direct_request("Marca y artículo más vendido en los últimos 3 meses")
    source = create_data_session(ctx.owner, "test.csv", pd.DataFrame({
        "Codigo": ["A", "B"], "Marca": ["Hyundai", "BMW"], "M.1": [1, 50], "M.2": [51, 0]}))
    monkeypatch.setattr(routes, "get_user_gemini_api_key", lambda _: "")
    app.dependency_overrides[get_current_user] = lambda: {"id": ctx.owner}
    try:
        client = TestClient(app)
        body = dict(message=message, dataset_id=source, conversation_id="session")
        response = client.post("/api/v1/arex/chat/stream", json=body)
        assert "Hyundai" in response.text and "52 unidades" in response.text and "fuente activa" in response.text
        assert client.post("/api/v1/arex/chat/stream", json=dict(body, data_enabled=False)).status_code == 503
        assert client.post("/api/v1/arex/chat/stream", json=dict(body, result_id="expired")).status_code != 200
    finally:
        app.dependency_overrides.pop(get_current_user)
        delete_data_session(source, ctx.owner)


def test_tool_schemas_for_gemini():
    import json
    from backend.services.arex_agent.registry import decode_maps
    schemas = {item["name"]: item["parameters_json_schema"] for item in arex_tools.AREX_TOOL_DECLARATIONS}
    encoded = json.dumps(schemas)
    assert "$ref" not in encoded and "$defs" not in encoded and "additionalProperties" not in encoded
    args = decode_maps(schemas["editar_datos"], dict(operaciones=[dict(op="add_row", values='{"SKU":"x"}')]))
    assert args["operaciones"][0]["values"] == {"SKU": "x"}


@pytest.mark.parametrize("code,expected", [(429, "cuota"), (403, "clave"), (400, "formato"), (503, "temporalmente")])
def test_chat_diagnostic_does_not_leak_response(code, expected):
    from backend.api.routes.arex import _chat_error
    error = RuntimeError("secret")
    error.code = code
    message = _chat_error(error)
    assert expected in message and "secret" not in message


def test_seller_zones_and_filters(ctx):
    from backend.tests.test_sellers import _commercial_data
    data = _commercial_data().assign(Zona=["Sur", "Norte", "Sur"])
    ctx.dataset_id = create_data_session(ctx.owner, "zonas.csv", data)
    ctx.mapping = dict(vendedor="Vendedor", fecha_venta="Fecha", importe_venta="Neto",
                       cantidad="Cantidad", operacion="Factura", cliente="Cliente")
    result = dispatch(ctx, "analizar_vendedores", {"zone": "Zona"})
    assert result["zones"][0]["Zona"] == "Sur"
    assert result["commercial"]["ranking"][0]["Participación (%)"] == 81.25
    assert dispatch(ctx, "analizar_vendedores", {"filters": {"Zona": "Norte"}})["rows"] == 1

