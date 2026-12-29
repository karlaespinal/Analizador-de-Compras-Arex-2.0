"""Planes conversacionales de solo lectura sobre el catálogo semántico local."""
from collections import OrderedDict
from datetime import date
import json
import re
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.routes import arex, consolidation as consolidation_routes
from backend.main import app
from backend.security import get_current_user
from backend.services.arex_agent import measure_certification, request_trace, semantic_discovery, semantic_memory, semantic_planner
from backend.services.consolidation.analytics import engine
from backend.services.consolidation import projects, relationships as relationship_service


@pytest.fixture
def project(monkeypatch):
    semantic_memory.clear()
    user = {"id": str(uuid4())}
    company_id = str(uuid4())
    user["company_id"] = company_id
    monkeypatch.setenv("AREX_F6_LOCAL", "1")
    monkeypatch.setattr(projects, "_projects", OrderedDict())
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(arex, "_request_times_by_user", {})
    monkeypatch.setattr(arex, "verify_projected_company", lambda *_: None)
    monkeypatch.setattr(consolidation_routes, "verify_projected_company", lambda *_: None)
    monkeypatch.setattr(consolidation_routes, "verify_projected_company_write", lambda *_: None)
    monkeypatch.setattr(arex.autonomy, "read_authorization", lambda *_: {
        "authorized": False, "status": "not_authorized", "personal_key_configured": False,
    })
    frame = pd.DataFrame({
        "ClientName": ["ANA", "LUIS", "ANA"],
        "ClientID": [101, 202, 101],
        "Net": [12, 5, 8],
        "Cost": [6, 4, 4],
        "UnitPrice": [12, 2.5, 4],
        "Quantity": [1, 2, 3],
        "InvoiceDate": pd.to_datetime([date.today()] * 3),
        "PrivateNote": ["ROW_SECRET_ALPHA", "ROW_SECRET_BETA", "ROW_SECRET_GAMMA"],
    })
    project_id = projects.create_project(user["id"], company_id, "Proyecto QA")['project_id']
    source, = projects.add_uploaded_sources(
        project_id, user["id"], company_id, [("QA.xlsx", "Ventas", "Ventas", frame)],
    )
    ref = {
        "project_id": project_id, "storage_mode": "temporary", "revision": 1,
        "source_ids": [source["source_id"]],
    }
    catalog = {
        "tables": [{"source_id": source["source_id"], "name": "Ventas", "classification": "fact", "grain": "Línea"}],
        "dimensions": [{"dimension_id": "client", "name": "Cliente", "source_id": source["source_id"],
                         "column": "ClientName", "data_type": "string"},
                       {"dimension_id": "invoice_date", "name": "Fecha de factura", "source_id": source["source_id"],
                        "column": "InvoiceDate", "data_type": "date"}],
        "hierarchies": [],
        "measures": [{"measure_id": "net_sales", "name": "Ventas netas", "source_id": source["source_id"],
                      "expression": "SUM(Net)", "aggregation_type": "additive", "unit": "DOP",
                      "currency": "DOP", "active": True, "null_policy": "error"},
                     {"measure_id": "cost", "name": "Costo de ventas", "source_id": source["source_id"],
                      "expression": "SUM(Cost)", "aggregation_type": "additive", "unit": "DOP",
                      "currency": "DOP", "active": True, "null_policy": "error"}],
        "calendar": {"source_id": source["source_id"], "column": "InvoiceDate", "fiscal_start_month": 1},
        "saved_queries": [],
    }
    saved = projects.save_semantic_catalog(project_id, user["id"], company_id, catalog, expected_revision=1)
    ref["revision"] = saved["revision"]
    return user, ref, TestClient(app, headers={"X-AREX-Company": company_id}), source["source_id"]


def body(ref, *, consent=None, message="Compara las ventas netas por cliente"):
    return {
        "section": "consolidacion-datos", "data_enabled": True, "project": ref,
        "message": message, "company_id": projects._projects[ref["project_id"]].company_id,
    }


def read(response):
    assert response.status_code == 200, response.text[:300]
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    return events[0]["ui"]["data"]


def configure_personal_provider(monkeypatch):
    connection = SimpleNamespace(name="openai", key="sk-personal-test-key", model="test-model")
    settings = SimpleNamespace(
        preferences=SimpleNamespace(provider="openai"),
        connections={"openai": connection}, personal={"openai"},
    )
    monkeypatch.setattr(arex, "_settings", lambda _user: settings)
    monkeypatch.setattr(arex.autonomy, "read_authorization", lambda *_: {
        "authorized": True, "status": "authorized", "personal_key_configured": True,
    })
    return connection


def add_source(user, ref, name, frame):
    source, = projects.add_uploaded_sources(
        ref["project_id"], user["id"], user["company_id"], [(f"{name}.xlsx", name, name, frame)],
    )
    ref["source_ids"].append(source["source_id"])
    snapshot = projects.get_model_registry_project_snapshot(ref["project_id"], user["id"], user["company_id"])
    ref["revision"] = snapshot["revision"]
    return source["source_id"]


def test_source_inspection_uses_local_tools_even_with_provider_consent(project, monkeypatch):
    user, ref, client, _ = project
    add_source(user, ref, "Clientes", pd.DataFrame({"CustomerID": [101, 202], "Region": ["Norte", "Sur"]}))
    monkeypatch.setattr(arex, "_settings", lambda *_: pytest.fail("Una inspección local no debe llamar al proveedor"))
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: pytest.fail("Una inspección local no debe llamar al proveedor"))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref, consent=True, message="Explícame qué información contiene cada archivo y cuántos registros tiene",
    )))

    assert result["intent"] == "profile" and result["status"] == "ready"
    assert result["inspection"]["source_count"] == 2
    assert {source["name"] for source in result["inspection"]["sources"]} == {"Ventas", "Clientes"}
    assert all(source["rows"] > 0 and source["columns"] for source in result["inspection"]["sources"])
    assert "ROW_SECRET_ALPHA" not in json.dumps(result)


def test_invalid_provider_schema_is_retried_once_with_same_request_scope(project, monkeypatch):
    _, ref, client, source_id = project
    configure_personal_provider(monkeypatch)
    prompts = []
    valid = json.dumps({"status": "ready", "question": None, "query": {
        "fact_source_id": "S1", "dimension_ids": ["D1"], "measure_ids": ["M1"],
    }})

    def generate(_connection, prompt):
        prompts.append(prompt)
        return '{"status":"ready","query":{},"provider_trace":"unexpected"}' if len(prompts) == 1 else valid

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))

    assert len(prompts) == 2
    assert result["status"] == "ready" and result["semantic_query"]["query"]["fact_source_id"] == source_id
    assert "ROW_SECRET_ALPHA" not in "".join(prompts)


def test_unknown_measure_alias_gets_one_validated_replan(project, monkeypatch):
    _, ref, client, source_id = project
    configure_personal_provider(monkeypatch)
    prompts = []
    invalid = {"status": "ready", "question": None, "query": {
        "fact_source_id": "S1", "dimension_ids": ["D1"], "measure_ids": ["M999"],
    }}
    valid = {"status": "ready", "question": None, "query": {
        "fact_source_id": "S1", "dimension_ids": ["D1"], "measure_ids": ["M1"],
    }}

    def generate(_connection, prompt):
        prompts.append(prompt)
        return json.dumps(invalid if len(prompts) == 1 else valid)

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))

    assert len(prompts) == 2
    assert "Replanificación acotada" in prompts[1]
    assert result["status"] == "ready"
    assert result["semantic_query"]["query"]["fact_source_id"] == source_id
    assert "ROW_SECRET_ALPHA" not in "".join(prompts)


def test_unrecoverable_provider_schema_error_is_specific_and_correlatable(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    calls = []
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: calls.append(True) or "not-json")

    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))

    diagnostic_id = result["semantic_query"].get("diagnostic_id")
    assert len(calls) == 2
    assert result["status"] == "blocked"
    assert "formato" in result["summary"].casefold() or "json" in result["summary"].casefold()
    assert diagnostic_id and diagnostic_id in result["summary"]
    assert "not-json" not in json.dumps(result)


def test_semantic_request_executes_validated_query_without_sending_rows(project, monkeypatch):
    user, ref, client, source_id = project
    connection = configure_personal_provider(monkeypatch)
    prompts = []

    def generate(target, prompt):
        assert target is connection
        prompts.append(prompt)
        return json.dumps({"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D1"],
            "measure_ids": ["M1"], "time_context": {"dimension_id": "D2", "operation": "mtd",
                                                        "as_of": date.today().isoformat()},
            "limit": 20,
        }})

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["intent"] == "analytics_query" and result["status"] == "ready"
    analysis = result["semantic_query"]
    assert analysis["revision"] == ref["revision"]
    assert analysis["measures"] == ["Ventas netas"] and analysis["dimensions"] == ["Cliente"]
    assert analysis["query"]["fact_source_id"] == source_id
    assert analysis["query"]["dimension_ids"] == ["client"]
    assert analysis["query"]["measure_ids"] == ["net_sales"]
    assert analysis["query"]["time_context"]["dimension_id"] == "invoice_date"
    assert analysis["result"]["total_rows"] == 2
    assert sum(int(row["Ventas netas"]) for row in analysis["result"]["records"]) == 25
    assert analysis["presentation"]["kind"] == "chart_and_table"
    assert analysis["presentation"]["chart"]["type"] == "bar_horizontal"
    assert sum(int(point["value"]) for point in analysis["presentation"]["chart"]["points"]) == 25
    prompt = prompts[0]
    assert "ClientName" in prompt and '"measure_ref":"M1"' in prompt
    numeric_columns = projects.list_project_sources(
        ref["project_id"], user["id"], user["company_id"],
    )[0]["numeric_columns"]
    assert {"Net", "Cost", "UnitPrice", "Quantity"}.issubset(numeric_columns)
    assert "ClientID" not in numeric_columns
    assert '"date_dimension_ref":"D2"' in prompt
    assert source_id not in prompt
    assert '"net_sales"' not in prompt and '"invoice_date"' not in prompt
    assert all(secret not in prompt for secret in ("ROW_SECRET_ALPHA", "ROW_SECRET_BETA", "ROW_SECRET_GAMMA"))
    assert connection.key not in prompt


def test_semantic_query_accepts_engine_contract_fields(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    prompts = []
    proposal = {
        "status": "ready", "question": None,
        "query": {
            "fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["M1"],
            "filters": [], "include_subtotals": False,
        },
    }

    def generate(_connection, prompt):
        prompts.append(json.loads(prompt))
        return json.dumps(proposal)

    monkeypatch.setattr(semantic_planner, "_complete", generate)

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref, consent=True, message="Calcula el total de ventas netas de todos los registros disponibles",
    )))

    assert result["status"] == "ready", result["summary"]
    semantic = result["semantic_query"]
    assert semantic["result"]["totals"]["Ventas netas"] == 25
    assert semantic["query"]["include_subtotals"] is False
    assert semantic["presentation"]["kind"] == "kpi"
    assert semantic["presentation"]["metrics"][0]["value"] == 25
    metadata = prompts[0]["semantic_metadata"]
    query_schema = metadata["query_contract"]["schema"]
    assert "include_subtotals" in query_schema["properties"]
    assert "measure_ids" in query_schema["required"]


def test_invalid_nested_query_field_gets_one_schema_guided_repair(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    prompts = []
    responses = [
        {"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["M1"],
            "visualization": {"type": "kpi", "measure": "M1"},
        }},
        {"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["M1"],
            "visualization": {"type": "kpi", "measure_id": "M1"},
        }},
    ]

    def generate(_connection, prompt):
        prompts.append(prompt)
        return json.dumps(responses.pop(0))

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))

    assert result["status"] == "ready", result["summary"]
    assert len(prompts) == 2
    assert "query.visualization.measure" in prompts[1]
    assert "query_contract.schema" in prompts[1]


def test_without_persistent_authorization_the_provider_is_not_consulted(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(arex.autonomy, "read_authorization", lambda *_: {
        "authorized": False, "status": "not_authorized", "personal_key_configured": True,
    })
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: pytest.fail("No debe enviar metadatos"))
    response = client.post("/api/v1/arex/chat/stream", json=body(ref))
    assert response.status_code == 403
    assert "configuraciones" in response.json()["detail"].casefold()


def test_client_cannot_forge_persistent_authorization(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(arex.autonomy, "read_authorization", lambda *_: {
        "authorized": False, "status": "not_authorized", "personal_key_configured": True,
    })
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: pytest.fail("No debe enviar metadatos"))

    response = client.post("/api/v1/arex/chat/stream", json={
        **body(ref), "allow_external_metadata": True,
    })

    assert response.status_code == 422


@pytest.mark.parametrize(("status", "message_fragment"), [
    (401, "API Key personal"), (404, "modelo"), (429, "cuota"), (503, "no está disponible"),
])
def test_provider_failures_have_actionable_safe_messages(project, monkeypatch, status, message_fragment):
    user, ref, _client, _source_id = project
    connection = configure_personal_provider(monkeypatch)

    class ProviderFailure(Exception):
        status_code = status

    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: (_ for _ in ()).throw(ProviderFailure()))
    with pytest.raises(semantic_planner.SemanticPlanningError) as error:
        semantic_planner.read_project(
            semantic_planner.ProjectPreviewContext.model_validate(ref),
            "Analiza la rentabilidad", user["id"], user["company_id"], connection,
        )

    assert message_fragment.casefold() in error.value.detail.casefold()
    assert "ROW_SECRET" not in error.value.detail


def test_compound_open_request_uses_multiple_measures_and_engine_results(project, monkeypatch):
    _, ref, client, _ = project
    connection = configure_personal_provider(monkeypatch)
    prompts = []

    def generate(target, prompt):
        assert target is connection
        prompts.append(json.loads(prompt))
        return json.dumps({
            "status": "ready",
            "question": None,
            "proposed_measures": [
                {"name": "Beneficio bruto", "source_ref": "S1",
                 "expression": 'MEASURE("M1") - MEASURE("M2")'},
                {"name": "Margen bruto", "source_ref": "S1",
                 "expression": 'DIVIDE(MEASURE("N1"), MEASURE("M1"))'},
            ],
            "query": {"fact_source_id": "S1", "dimension_ids": ["D1"],
                      "measure_ids": ["N1", "N2"], "limit": 20},
        })

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    answer = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref, consent=True,
        message="Calcula ganancia y margen por cliente y presenta ambos indicadores juntos",
    )))

    semantic = answer["semantic_query"]
    records = {row["Cliente"]: row for row in semantic["result"]["records"]}
    assert len(prompts) == 1
    assert semantic["dimensions"] == ["Cliente"]
    assert semantic["measures"] == ["Beneficio bruto", "Margen bruto"]
    assert float(records["ANA"]["Beneficio bruto"]) == pytest.approx(10)
    assert float(records["ANA"]["Margen bruto"]) == pytest.approx(0.5)
    assert float(records["LUIS"]["Beneficio bruto"]) == pytest.approx(1)
    assert float(records["LUIS"]["Margen bruto"]) == pytest.approx(0.2)
    assert semantic["certification"] == "not_certified"
    assert "ROW_SECRET" not in json.dumps(prompts, ensure_ascii=False)


def test_invalid_measure_id_is_blocked_before_query_execution(project, monkeypatch):
    _, ref, client, source_id = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D1"], "measure_ids": ["M999"],
        },
    }))
    monkeypatch.setattr(semantic_planner.engine, "run_query", lambda **_: pytest.fail("Invalid plan reached the query engine"))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "blocked"
    assert result["semantic_query"]["status"] == "blocked"
    assert "No se ejecutó" in result["summary"]


def test_multidimensional_measures_chart_and_conversational_reuse(project, monkeypatch):
    user, ref, client, sales_source_id = project
    connection = configure_personal_provider(monkeypatch)
    project_state = projects._projects[ref["project_id"]]
    sales_source = project_state.sources[sales_source_id]
    sales_source.dataframe = sales_source.dataframe.assign(ProductID=[1, 2, 1], SellerID=[10, 20, 10])
    sales_source.columns = list(sales_source.dataframe.columns)
    sales_source.rows = len(sales_source.dataframe)
    sales_source.memory_bytes = projects._memory(sales_source.dataframe)
    products_source_id = add_source(
        user, ref, "Articulos", pd.DataFrame({"ProductID": [1, 2], "Familia": ["Filtros", "Bombas"]}),
    )
    sellers_source_id = add_source(
        user, ref, "Vendedores", pd.DataFrame({"SellerID": [10, 20], "Vendedor": ["Ana", "Luis"]}),
    )
    sales_frame = sales_source.dataframe
    products_frame = project_state.sources[products_source_id].dataframe
    sellers_frame = project_state.sources[sellers_source_id].dataframe
    product_link = relationship_service.validate_key_relationship(
        sales_frame, ["ProductID"], products_frame, ["ProductID"], expected_cardinality="N:1",
    )
    seller_link = relationship_service.validate_key_relationship(
        sales_frame, ["SellerID"], sellers_frame, ["SellerID"], expected_cardinality="N:1",
    )
    assert product_link["valid"] and not product_link["risk_of_multiplication"]
    assert seller_link["valid"] and not seller_link["risk_of_multiplication"]
    catalog_state = projects.get_semantic_catalog(ref["project_id"], user["id"], user["company_id"])
    catalog = catalog_state["catalog"]
    sources = projects.list_project_sources(ref["project_id"], user["id"], user["company_id"])
    catalog["tables"] = [{
        "source_id": source["source_id"], "name": source["logical_name"],
        "classification": "fact" if source["source_id"] == sales_source_id else "dimension", "grain": "",
    } for source in sources]
    catalog["dimensions"].extend([
        {"dimension_id": "family", "name": "Familia", "source_id": products_source_id,
         "column": "Familia", "key_column": "ProductID", "data_type": "string"},
        {"dimension_id": "seller", "name": "Vendedor", "source_id": sellers_source_id,
         "column": "Vendedor", "key_column": "SellerID", "data_type": "string"},
    ])
    catalog["measures"].extend([
        {"measure_id": "profit", "name": "Beneficio bruto", "source_id": sales_source_id,
         "expression": 'MEASURE("net_sales") - MEASURE("cost")', "aggregation_type": "additive",
         "unit": "DOP", "currency": "DOP", "active": True, "null_policy": "error"},
        {"measure_id": "margin", "name": "Margen bruto", "source_id": sales_source_id,
         "expression": 'DIVIDE(MEASURE("profit"), MEASURE("net_sales")) * 100',
         "aggregation_type": "non_additive", "unit": "%", "currency": "", "active": True,
         "null_policy": "error"},
    ])
    saved = projects.save_semantic_catalog(
        ref["project_id"], user["id"], user["company_id"], catalog,
        expected_revision=catalog_state["revision"],
    )
    ref["revision"] = saved["revision"]
    relationships = [
        {"relationship_id": "sales-products", "source_id": sales_source_id, "source_columns": ["ProductID"],
         "target_id": products_source_id, "target_columns": ["ProductID"], "cardinality": product_link["cardinality"],
         "filter_direction": "single", "status": "confirmed"},
        {"relationship_id": "sales-sellers", "source_id": sales_source_id, "source_columns": ["SellerID"],
         "target_id": sellers_source_id, "target_columns": ["SellerID"], "cardinality": seller_link["cardinality"],
         "filter_direction": "single", "status": "confirmed"},
    ]
    actual_manifest = semantic_planner.project_preview._manifest

    def manifest(*args):
        selected, _ = actual_manifest(*args)
        return selected, relationships

    monkeypatch.setattr(semantic_planner.project_preview, "_manifest", manifest)
    plans = [
        {"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D3"], "measure_ids": ["M1", "M2"],
            "visualization": {"type": "grouped_bar"},
        }},
        {"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D4"], "measure_ids": ["M1", "M2"],
            "visualization": {"type": "grouped_bar"},
        }},
        {"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D4"], "measure_ids": ["M1", "M2", "M3", "M4"],
            "sort_by": [{"field": "M3", "direction": "desc"}],
            "visualization": {"type": "grouped_bar"},
        }},
    ]
    prompts = []

    def generate(target, prompt):
        assert target is connection
        prompts.append(json.loads(prompt))
        return json.dumps(plans.pop(0))

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    conversation_id = str(uuid4())
    family = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, message="Muéstrame gráficamente ventas y costos por familia"),
        "conversation_id": conversation_id,
    }))
    assert family["status"] == "ready", family["summary"]
    trace = family["diagnostic_trace"]
    trace_stages = [event["stage"] for event in trace["events"]]
    assert re.fullmatch(r"[0-9a-f]{32}", trace["request_id"])
    assert {"request.received", "tool.selected", "manifest.resolved", "memory.recovered",
            "provider.proposal", "plan.alias_resolution", "plan.relationship_validation",
            "query.executed", "query.reconciled", "presentation.generated"}.issubset(trace_stages)
    assert "ROW_SECRET_ALPHA" not in json.dumps(trace)
    family_query = family["semantic_query"]
    family_records = {item["Familia"]: item for item in family_query["result"]["records"]}
    assert family_records["Filtros"]["Ventas netas"] == 20
    assert family_records["Filtros"]["Costo de ventas"] == 10
    assert family_records["Bombas"]["Ventas netas"] == 5
    assert family_records["Bombas"]["Costo de ventas"] == 4
    assert family_query["result"]["totals"]["Ventas netas"] == 25
    assert family_query["result"]["totals"]["Costo de ventas"] == 14
    assert family_query["presentation"]["chart"]["type"] == "grouped_bar"
    assert [item["name"] for item in family_query["presentation"]["chart"]["series"]] == [
        "Ventas netas", "Costo de ventas",
    ]

    seller = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, message="Ahora haz lo mismo por vendedor"), "conversation_id": conversation_id,
    }))
    assert seller["status"] == "ready", seller["summary"]
    assert seller["semantic_query"]["conversation_memory"]["status"] == "reused"
    assert prompts[1]["conversation_memory"]["previous_analysis"]["previous_query"]["dimensions"] == ["Familia"]
    seller_records = {item["Vendedor"]: item for item in seller["semantic_query"]["result"]["records"]}
    assert seller_records["Ana"]["Ventas netas"] == 20
    assert seller_records["Luis"]["Costo de ventas"] == 4

    margin = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, message="Agrega el margen porcentual y ordena de mayor a menor beneficio"),
        "conversation_id": conversation_id,
    }))
    assert margin["status"] == "ready", margin["summary"]
    analysis = margin["semantic_query"]
    by_seller = {item["Vendedor"]: item for item in analysis["result"]["records"]}
    assert float(by_seller["Ana"]["Beneficio bruto"]) == pytest.approx(10)
    assert float(by_seller["Ana"]["Margen bruto"]) == pytest.approx(50)
    assert float(by_seller["Luis"]["Beneficio bruto"]) == pytest.approx(1)
    assert float(analysis["result"]["totals"]["Margen bruto"]) == pytest.approx(44)
    assert analysis["result"]["records"][0]["Vendedor"] == "Ana"
    assert analysis["presentation"]["chart"]["type"] == "grouped_bar"
    assert [chart["type"] for chart in analysis["presentation"]["charts"]] == ["grouped_bar", "bar_horizontal"]
    assert analysis["presentation"]["warnings"]
    assert "ROW_SECRET" not in json.dumps(prompts, ensure_ascii=False)


def test_reference_diagnostic_records_only_sanitized_alias_context(project, monkeypatch, caplog):
    user, ref, _, _ = project
    connection = configure_personal_provider(monkeypatch)
    caplog.set_level("WARNING", logger=semantic_planner._LOGGER.name)
    invalid = json.dumps({"status": "ready", "question": None, "query": {
        "fact_source_id": "S1", "dimension_ids": ["D99"], "measure_ids": ["M1"],
    }})
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: invalid)

    trace_token = request_trace.bind("a" * 32)
    try:
        result = semantic_planner.read_project(
            semantic_planner.ProjectPreviewContext.model_validate(ref),
            "Consulta analítica agrupada", user["id"], user["company_id"], connection,
        )
        trace = request_trace.snapshot()
    finally:
        request_trace.reset(trace_token)

    assert result.status == "blocked"
    assert '"alias":"D99"' in caplog.text
    assert '"stage":"plan_validation"' in caplog.text
    assert '"field":"dimension_ids[0]"' in caplog.text
    assert '"available_aliases"' in caplog.text and '"D1"' in caplog.text
    assert "ROW_SECRET" not in caplog.text
    alias_failure = next(event for event in trace["events"]
                         if event["stage"] == "plan.alias_resolution" and event["outcome"] == "failed")
    assert alias_failure["failure_category"] == "invalid_reference"
    assert alias_failure["revision"] == ref["revision"]
    assert alias_failure["alias_refs"] == ["D99"]
    assert alias_failure["rejected_paths"] == ["dimension_ids[0]"]


def test_provider_clarification_does_not_execute_query(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "clarification", "query": None,
        "question": "¿Qué definición empresarial de rentabilidad quieres usar?",
    }))
    monkeypatch.setattr(semantic_planner.engine, "run_query", lambda **_: pytest.fail("No debe ejecutar sin aclaración"))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "clarification"
    assert result["semantic_query"]["question"].startswith("¿Qué definición")


def test_consent_requires_personal_provider(project, monkeypatch):
    _, ref, client, _ = project
    connection = SimpleNamespace(name="openai", key="", model="test-model")
    monkeypatch.setattr(arex, "_settings", lambda _user: SimpleNamespace(
        preferences=SimpleNamespace(provider="openai"), connections={"openai": connection}, personal=set(),
    ))
    response = client.post("/api/v1/arex/chat/stream", json=body(ref))
    assert response.status_code == 503
    assert "api key personal" in response.json()["detail"].casefold()


def test_semantic_planning_requires_explicit_local_gate(project, monkeypatch):
    _, ref, client, _ = project
    monkeypatch.delenv("AREX_F6_LOCAL", raising=False)
    monkeypatch.setattr(arex, "_settings", lambda *_: pytest.fail("El gate debe bloquear antes del proveedor"))
    response = client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True))
    assert response.status_code == 503
    assert "desactivada" in response.json()["detail"]


def test_dynamic_profit_and_weighted_margin_are_ephemeral(project, monkeypatch):
    user, ref, client, source_id = project
    configure_personal_provider(monkeypatch)
    prompts = []
    monkeypatch.setattr(semantic_planner, "_complete", lambda _connection, prompt: (
        prompts.append(prompt) or json.dumps({
            "status": "ready", "question": None,
            "proposed_measures": [
                {"name": "Beneficio bruto", "source_ref": "S1",
                 "expression": 'MEASURE("M1") - MEASURE("M2")'},
                {"name": "Margen bruto", "source_ref": "S1",
                 "expression": 'DIVIDE(MEASURE("N1"), MEASURE("M1")) * 100'},
            ],
            "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1", "N2"]},
        })
    ))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref, consent=True, message="Calcula beneficio bruto y margen porcentual sobre ventas",
    )))
    semantic = result["semantic_query"]
    measures = semantic["result"]["records"][0]
    assert float(measures["Beneficio bruto"]) == pytest.approx(11)
    assert float(measures["Margen bruto"]) == pytest.approx(44)
    assert semantic["query"]["measure_ids"] == ["arex_ephemeral_1", "arex_ephemeral_2"]
    assert [item["name"] for item in semantic["proposed_measures"]] == ["Beneficio bruto", "Margen bruto"]
    assert all(item["temporary"] for item in semantic["proposed_measures"])
    assert semantic["validation"] == "calculated_with_temporary_measures"
    assert semantic["reconciliation"] == "reconciled"
    assert semantic["certification"] == "not_certified"
    assert all(item["certification"]["calculation_status"] == "reconciled" for item in semantic["proposed_measures"])
    assert all(item["certification"]["certification_status"] == "not_certified" for item in semantic["proposed_measures"])
    assert all("source_row_count" in item["certification"]["checks"] for item in semantic["proposed_measures"])
    assert all("independent_value_reconciliation" in item["certification"]["checks"]
               for item in semantic["proposed_measures"])
    assert all(item["lifecycle"]["business_definition"] == "unapproved" for item in semantic["proposed_measures"])
    assert semantic["proposed_measures"][0]["aggregation_type"] == "additive"
    assert semantic["proposed_measures"][1]["unit"] == "%"
    assert semantic["proposed_measures"][1]["aggregation_type"] == "non_additive"
    assert not semantic["proposed_measures"][1]["warnings"]
    assert "numeric_columns" in prompts[0] and "ROW_SECRET_ALPHA" not in prompts[0]
    saved_catalog = projects.get_semantic_catalog(
        ref["project_id"], user["id"], user["company_id"],
    )["catalog"]
    assert [item["name"] for item in saved_catalog["measures"]] == ["Ventas netas", "Costo de ventas"]
    assert source_id not in prompts[0]


def test_dynamic_measure_with_dimensions_is_not_certified(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{
            "name": "Ventas propuestas", "source_ref": "S1", "expression": "SUM(Net)",
        }],
        "query": {"fact_source_id": "S1", "dimension_ids": ["D1"], "measure_ids": ["N1"]},
    }))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    semantic = result["semantic_query"]
    certification = semantic["proposed_measures"][0]["certification"]
    assert semantic["certification"] == "not_certified"
    assert certification["calculation_status"] == "not_reconciled"
    assert "unidad o moneda" in certification["reason"].casefold()


def test_dynamic_measure_reconciliation_blocks_mismatched_engine_total(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{
            "name": "Beneficio bruto", "source_ref": "S1",
            "expression": 'MEASURE("M1") - MEASURE("M2")',
        }],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    run_query = semantic_planner.engine.run_query

    def return_mismatched_total(**kwargs):
        result = run_query(**kwargs)
        result["totals"]["Beneficio bruto"] = "999"
        return result

    monkeypatch.setattr(semantic_planner.engine, "run_query", return_mismatched_total)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    semantic = result["semantic_query"]
    certification = semantic["proposed_measures"][0]["certification"]
    assert semantic["certification"] == "not_certified"
    assert certification["calculation_status"] == "not_reconciled"
    assert "no coincide" in certification["reason"]


def test_zero_denominator_cannot_be_independently_reconciled():
    catalog = {"measures": [
        {"measure_id": "sales", "name": "Ventas", "source_id": "s1", "expression": "SUM(Net)",
         "dependencies": [], "unit": "USD", "currency": "USD"},
        {"measure_id": "cost", "name": "Costo", "source_id": "s1", "expression": "SUM(Cost)",
         "dependencies": [], "unit": "USD", "currency": "USD"},
        {"measure_id": "margin", "name": "Margen", "source_id": "s1",
         "expression": 'DIVIDE(MEASURE("sales"), MEASURE("cost"))',
         "dependencies": ["sales", "cost"], "unit": "%", "currency": ""},
    ]}
    result = {
        "total_rows": 1, "records": [{"Margen": None}], "totals": {"Margen": None},
        "performance": {"input_rows": 1},
    }

    reconciliation = measure_certification.reconcile_temporary_measures(
        catalog=catalog,
        query={"fact_source_id": "s1", "dimension_ids": [], "measure_ids": ["margin"]},
        result=result,
        source_frame=pd.DataFrame({"Net": [20], "Cost": [0]}),
        proposed_measure_ids=["margin"],
    )["margin"]
    assert reconciliation["calculation_status"] == "not_reconciled"
    assert "denominador" in reconciliation["reason"]


@pytest.mark.parametrize("expression", [
    '__import__("os").system("whoami")',
    "SUM(ClientName)",
    "SUM(Net) / SUM(Cost)",
])
def test_dynamic_measure_rejects_unsafe_or_non_numeric_expressions(project, monkeypatch, expression):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{"name": "Medida temporal", "source_ref": "S1", "expression": expression}],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    monkeypatch.setattr(semantic_planner.engine, "run_query", lambda **_: pytest.fail("Una expresión inválida llegó al motor"))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "blocked"
    assert "No se ejecutó" in result["summary"]


def test_dynamic_measure_cycle_is_rejected_before_execution(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [
            {"name": "Temporal A", "source_ref": "S1", "expression": 'MEASURE("N2")'},
            {"name": "Temporal B", "source_ref": "S1", "expression": 'MEASURE("N1")'},
        ],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    monkeypatch.setattr(semantic_planner.engine, "run_query", lambda **_: pytest.fail("El ciclo llegó al motor"))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "blocked"
    assert "circular" in result["summary"].casefold()


def test_dynamic_measure_blocks_incompatible_currencies(project, monkeypatch):
    user, ref, client, source_id = project
    catalog_state = projects.get_semantic_catalog(ref["project_id"], user["id"], user["company_id"])
    catalog = catalog_state["catalog"]
    catalog["measures"].append({
        "measure_id": "usd_cost", "name": "Costo en USD", "source_id": source_id,
        "expression": "SUM(Cost)", "aggregation_type": "additive", "unit": "USD",
        "currency": "USD", "active": True, "null_policy": "error",
    })
    saved = projects.save_semantic_catalog(
        ref["project_id"], user["id"], user["company_id"], catalog, expected_revision=ref["revision"],
    )
    ref["revision"] = saved["revision"]
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{"name": "Ganancia ambigua", "source_ref": "S1",
                               "expression": 'MEASURE("M1") - MEASURE("M3")'}],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    monkeypatch.setattr(semantic_planner.engine, "run_query", lambda **_: pytest.fail("La mezcla de monedas llegó al motor"))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "blocked"
    assert "monedas incompatibles" in result["summary"].casefold()


def test_dynamic_safe_division_returns_null_when_denominator_is_zero(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{"name": "Razón sin denominador", "source_ref": "S1",
                               "expression": 'DIVIDE(SUM(Net), SUM(Net) - SUM(Net))'}],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    assert result["status"] == "ready"
    assert result["semantic_query"]["result"]["records"][0]["Razón sin denominador"] is None


def test_dynamic_weighted_average_uses_sum_of_products(project, monkeypatch):
    _, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: json.dumps({
        "status": "ready", "question": None,
        "proposed_measures": [{"name": "Precio promedio ponderado", "source_ref": "S1",
                               "expression": 'DIVIDE(SUM(UnitPrice * Quantity), SUM(Quantity))'}],
        "query": {"fact_source_id": "S1", "dimension_ids": [], "measure_ids": ["N1"]},
    }))
    result = read(client.post("/api/v1/arex/chat/stream", json=body(ref, consent=True)))
    semantic = result["semantic_query"]
    weighted_average = semantic["result"]["records"][0]["Precio promedio ponderado"]
    assert float(weighted_average) == pytest.approx(29 / 6)
    assert semantic["validation"] == "calculated_with_unverified_units"
    assert semantic["certification"] == "not_certified"
    assert semantic["proposed_measures"][0]["warnings"]


def test_approved_dynamic_measures_are_persisted_versioned_and_reusable(project):
    user, ref, client, source_id = project
    base = f"/api/v1/consolidation/projects/{ref['project_id']}/analytics"
    response = client.post(base + "/measures/approve", json={
        "expected_revision": ref["revision"],
        "approve_business_definition": True,
        "measures": [
            {
                "temporary_measure_id": "arex_ephemeral_1", "name": "Beneficio bruto",
                "description": "Ventas netas menos costo de ventas",
                "business_definition": "Beneficio bruto igual a ventas netas menos costo de ventas.",
                "source_id": source_id, "expression": 'MEASURE("net_sales") - MEASURE("cost")',
                "unit": "DOP", "currency": "DOP", "aggregation_type": "additive",
            },
            {
                "temporary_measure_id": "arex_ephemeral_2", "name": "Margen bruto",
                "description": "Beneficio bruto dividido entre ventas netas",
                "business_definition": "Margen bruto es beneficio bruto sobre ventas netas.",
                "source_id": source_id,
                "expression": 'DIVIDE(MEASURE("arex_ephemeral_1"), MEASURE("net_sales"))',
                "unit": "%", "currency": "", "aggregation_type": "non_additive",
            },
        ],
    })
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["revision"] == ref["revision"] + 1
    measures = saved["catalog"]["measures"]
    assert len(measures) == 4
    approved = {item["name"]: item for item in measures if item["name"] in {"Beneficio bruto", "Margen bruto"}}
    profit = approved["Beneficio bruto"]
    margin = approved["Margen bruto"]
    assert profit["measure_id"] != "arex_ephemeral_1"
    assert margin["measure_id"] != "arex_ephemeral_2"
    assert margin["dependencies"] == [profit["measure_id"], "net_sales"]
    assert profit["governance"]["approval_status"] == "approved"
    assert profit["governance"]["approved_by"] == user["id"]
    assert profit["governance"]["version"] == 1
    assert profit["governance"]["reconciliation_status"] == "not_reconciled"
    assert profit["governance"]["certification_status"] == "not_certified"

    bypass_catalog = {
        **saved["catalog"],
        "measures": [
            {key: value for key, value in item.items() if key != "dependencies"}
            for item in measures if item["measure_id"] != profit["measure_id"]
        ],
        "expected_revision": saved["revision"],
    }
    bypass = client.put(base + "/catalog", json=bypass_catalog)
    assert bypass.status_code == 409, bypass.text

    query = client.post(base + "/query", json={
        "fact_source_id": source_id, "dimension_ids": [], "measure_ids": [margin["measure_id"]],
        "filters": [], "sort_by": [], "offset": 0, "limit": 20,
    })
    assert query.status_code == 200, query.text
    assert float(query.json()["records"][0]["Margen bruto"]) == pytest.approx(11 / 25)

    updated = client.post(base + "/measures/approve", json={
        "expected_revision": saved["revision"],
        "approve_business_definition": True,
        "measures": [{
            "measure_id": profit["measure_id"], "expected_measure_version": 1,
            "name": "Beneficio bruto", "description": "Beneficio de venta neta menos costo",
            "business_definition": "Beneficio bruto igual a ventas netas menos costo de ventas.",
            "source_id": source_id, "expression": 'MEASURE("net_sales") - MEASURE("cost")',
            "unit": "DOP", "currency": "DOP", "aggregation_type": "additive",
        }],
    })
    assert updated.status_code == 200, updated.text
    revised = next(item for item in updated.json()["catalog"]["measures"] if item["measure_id"] == profit["measure_id"])
    assert revised["governance"]["version"] == 2
    assert [item["version"] for item in revised["governance"]["history"]] == [1]


def test_measure_archive_respects_dependents_and_requires_current_revision(project):
    user, ref, client, source_id = project
    base = f"/api/v1/consolidation/projects/{ref['project_id']}/analytics"
    response = client.post(base + "/measures/approve", json={
        "expected_revision": ref["revision"], "approve_business_definition": True,
        "measures": [
            {
                "temporary_measure_id": "arex_ephemeral_1", "name": "Beneficio bruto",
                "description": "Ventas netas menos costo", "business_definition": "Ventas netas menos costo de ventas.",
                "source_id": source_id, "expression": 'MEASURE("net_sales") - MEASURE("cost")',
                "unit": "DOP", "currency": "DOP", "aggregation_type": "additive",
            },
            {
                "temporary_measure_id": "arex_ephemeral_2", "name": "Margen bruto",
                "description": "Beneficio dividido entre ventas netas",
                "business_definition": "Margen bruto es beneficio bruto sobre ventas netas.",
                "source_id": source_id,
                "expression": 'DIVIDE(MEASURE("arex_ephemeral_1"), MEASURE("net_sales"))',
                "unit": "%", "currency": "", "aggregation_type": "non_additive",
            },
        ],
    })
    assert response.status_code == 200, response.text
    saved = response.json()
    approved = {item["name"]: item for item in saved["catalog"]["measures"]
                if item["name"] in {"Beneficio bruto", "Margen bruto"}}
    parent, child = approved["Beneficio bruto"], approved["Margen bruto"]
    archive_parent = base + f"/measures/{parent['measure_id']}/archive"
    blocked = client.post(archive_parent, json={
        "expected_revision": saved["revision"], "expected_measure_version": 1,
    })
    assert blocked.status_code == 409

    archived = client.post(base + f"/measures/{child['measure_id']}/archive", json={
        "expected_revision": saved["revision"], "expected_measure_version": 1,
    })
    assert archived.status_code == 200, archived.text
    child_record = next(item for item in archived.json()["catalog"]["measures"]
                        if item["measure_id"] == child["measure_id"])
    assert child_record["active"] is False
    assert child_record["governance"]["lifecycle_status"] == "archived"
    assert child_record["governance"]["archived_by"] == user["id"]
    assert child_record["governance"]["archived_at"]

    saved_query = client.post(base + "/saved-queries", json={
        "expected_revision": archived.json()["revision"], "name": "Auditoría de beneficio",
        "query": {
            "fact_source_id": source_id, "dimension_ids": [], "measure_ids": [parent["measure_id"]],
            "filters": [], "sort_by": [], "offset": 0, "limit": 20,
        },
    })
    assert saved_query.status_code == 201, saved_query.text
    dependent_archive = client.post(archive_parent, json={
        "expected_revision": saved_query.json()["revision"], "expected_measure_version": 1,
    })
    assert dependent_archive.status_code == 409
    assert "Auditoría de beneficio" in dependent_archive.json()["detail"]

    removed_query = client.request(
        "DELETE",
        base + f"/saved-queries/{saved_query.json()['saved_query']['query_id']}",
        json={"expected_revision": saved_query.json()["revision"]},
    )
    assert removed_query.status_code == 200, removed_query.text
    archived_parent = client.post(archive_parent, json={
        "expected_revision": removed_query.json()["revision"], "expected_measure_version": 1,
    })
    assert archived_parent.status_code == 200, archived_parent.text
    parent_record = next(item for item in archived_parent.json()["catalog"]["measures"]
                         if item["measure_id"] == parent["measure_id"])
    assert parent_record["active"] is False
    assert parent_record["governance"]["lifecycle_status"] == "archived"

    stale = client.post(base + "/measures/approve", json={
        "expected_revision": saved["revision"], "approve_business_definition": True,
        "measures": [{
            "measure_id": parent["measure_id"], "expected_measure_version": 1,
            "name": "Beneficio bruto", "description": "Ventas netas menos costo",
            "business_definition": "Ventas netas menos costo de ventas.",
            "source_id": source_id, "expression": 'MEASURE("net_sales") - MEASURE("cost")',
            "unit": "DOP", "currency": "DOP", "aggregation_type": "additive",
        }],
    })
    assert stale.status_code == 409


def test_semantic_followups_reuse_only_structured_context_in_same_conversation(project, monkeypatch):
    _, ref, client, _ = project
    connection = configure_personal_provider(monkeypatch)
    prompts = []

    def generate(target, prompt):
        assert target is connection
        prompts.append(json.loads(prompt))
        measures = ["M1"] if len(prompts) == 1 else ["M1", "M2"]
        return json.dumps({"status": "ready", "question": None, "query": {
            "fact_source_id": "S1", "dimension_ids": ["D1"],
            "measure_ids": measures, "limit": 20,
        }})

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    conversation_id = str(uuid4())
    first = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, consent=True, message="Ventas netas por cliente"),
        "conversation_id": conversation_id,
    }))
    assert first["semantic_query"]["conversation_memory"]["status"] == "started"
    assert first["semantic_query"]["conversation_memory"]["stored"] is True

    second = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, consent=True, message="Ahora agrega el costo"),
        "conversation_id": conversation_id,
    }))
    assert second["semantic_query"]["conversation_memory"]["status"] == "reused"
    context = prompts[1]["conversation_memory"]["previous_analysis"]
    assert context["previous_query"]["dimensions"] == ["Cliente"]
    assert context["previous_query"]["measures"] == ["Ventas netas"]
    assert "ROW_SECRET" not in json.dumps(prompts, ensure_ascii=False)

    isolated = read(client.post("/api/v1/arex/chat/stream", json={
        **body(ref, consent=True, message="Ventas por cliente"),
        "conversation_id": str(uuid4()),
    }))
    assert isolated["semantic_query"]["conversation_memory"]["status"] == "started"
    assert prompts[2]["conversation_memory"]["previous_analysis"] is None


def test_ingested_object_money_columns_support_dynamic_metrics_across_eight_sources(project, monkeypatch):
    user, ref, client, sales_source_id = project
    connection = configure_personal_provider(monkeypatch)
    source = projects._projects[ref["project_id"]].sources[sales_source_id]
    source.dataframe = source.dataframe.astype(object)
    source.numeric_column_candidates = None

    dimension_sources = [
        ("Articulos", pd.DataFrame({"Articulo ID": pd.Series([1, 2], dtype=object),
                                    "Familia": pd.Series(["Filtros", "Bombas"], dtype=object)})),
        ("Clientes", pd.DataFrame({"Cliente ID": pd.Series([101, 202], dtype=object)})),
        ("Vendedores", pd.DataFrame({"Vendedor ID": pd.Series([11, 12], dtype=object)})),
        ("Proveedores", pd.DataFrame({"Proveedor ID": pd.Series([21, 22], dtype=object)})),
        ("Almacenes", pd.DataFrame({"Almacen ID": pd.Series([31, 32], dtype=object)})),
        ("Inventario", pd.DataFrame({"Articulo ID": pd.Series([1, 2], dtype=object),
                                    "Existencia": pd.Series([10, 5], dtype=object)})),
        ("Compras", pd.DataFrame({"Cantidad Comprada": pd.Series([3, 4], dtype=object),
                                 "Costo Compra": pd.Series([12, 16], dtype=object)})),
    ]
    for name, frame in dimension_sources:
        add_source(user, ref, name, frame)
    assert len(ref["source_ids"]) == 8

    current_sources = projects.list_project_sources(ref["project_id"], user["id"], user["company_id"])
    empty_catalog = {
        "tables": [{"source_id": item["source_id"], "name": item["logical_name"],
                    "classification": "unclassified", "grain": ""} for item in current_sources],
        "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
    }
    saved = projects.save_semantic_catalog(
        ref["project_id"], user["id"], user["company_id"], empty_catalog,
        expected_revision=ref["revision"],
    )
    ref["revision"] = saved["revision"]

    proposal = {
        "status": "ready", "question": None,
        "proposed_measures": [
            {"name": "Ventas netas calculadas", "source_ref": "S1", "expression": "SUM(Net)"},
            {"name": "Costo de ventas calculado", "source_ref": "S1", "expression": "SUM(Cost)"},
            {"name": "Beneficio bruto calculado", "source_ref": "S1",
             "expression": 'MEASURE("N1") - MEASURE("N2")'},
            {"name": "Margen bruto calculado", "source_ref": "S1",
             "expression": 'DIVIDE(MEASURE("N3"), MEASURE("N1")) * 100'},
        ],
        "query": {"fact_source_id": "S1", "dimension_ids": [],
                  "measure_ids": ["N1", "N2", "N3", "N4"]},
    }
    prompts = []
    monkeypatch.setattr(semantic_planner, "_complete", lambda target, prompt: (
        prompts.append(prompt) or json.dumps(proposal)
    ))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref, message="Calcula ventas netas, costo de ventas, beneficio bruto y margen porcentual",
    )))

    assert result["status"] == "ready", result["summary"]
    assert len(prompts) == 1
    semantic = result["semantic_query"]
    records = semantic["result"]["records"]
    assert len(records) == 1
    assert float(records[0]["Ventas netas calculadas"]) == pytest.approx(25)
    assert float(records[0]["Costo de ventas calculado"]) == pytest.approx(14)
    assert float(records[0]["Beneficio bruto calculado"]) == pytest.approx(11)
    assert float(records[0]["Margen bruto calculado"]) == pytest.approx(44)
    metadata = json.loads(prompts[0])["semantic_metadata"]
    assert {"Net", "Cost", "UnitPrice", "Quantity"}.issubset(metadata["sources"][0]["numeric_columns"])
    net_candidate = next(item for item in metadata["semantic_discovery"]["profiles"][0]["candidates"]
                         if item["column"] == "Net")
    assert net_candidate["role_candidate"] == "measure_candidate"
    assert net_candidate["status"] == "ambiguous"
    assert "ventas netas" in json.dumps(metadata["business_knowledge"], ensure_ascii=False).casefold()
    assert "arbitrary_percentiles" in metadata["business_knowledge"]["expression_operations"][
        "not_available_as_general_query_operations"
    ]
    assert "ROW_SECRET_ALPHA" not in prompts[0]


def test_empty_catalog_builds_temporary_dimension_and_reconciles_explicit_single_source_grouping(project, monkeypatch):
    user, ref, client, sales_source_id = project
    connection = configure_personal_provider(monkeypatch)
    source = projects._projects[ref["project_id"]].sources[sales_source_id]
    amounts = [28_500] * 71 + [33_300]
    frame = pd.DataFrame({
        "Vendedor_ID": [seller for seller in (101, 202, 303, 404) for _ in range(72)],
        "Venta_Neta_RD": amounts * 4,
        "Moneda": ["DOP"] * 288,
    })
    source.logical_name = "01_Ventas"
    source.dataframe = frame
    source.rows = len(frame)
    source.columns = list(frame.columns)
    source.memory_bytes = projects._memory(frame)
    source.numeric_column_candidates = None

    for name in ("Articulos", "Clientes", "Vendedores", "Proveedores", "Almacenes", "Inventario", "Compras"):
        add_source(user, ref, name, pd.DataFrame({f"{name}_ID": [1], "Descripcion": [name]}))
    all_sources = projects.list_project_sources(ref["project_id"], user["id"], user["company_id"])
    empty_catalog = {
        "tables": [{"source_id": item["source_id"], "name": item["logical_name"],
                    "classification": "unclassified", "grain": ""} for item in all_sources],
        "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
    }
    saved = projects.save_semantic_catalog(
        ref["project_id"], user["id"], user["company_id"], empty_catalog,
        expected_revision=ref["revision"],
    )
    ref["revision"] = saved["revision"]

    # First isolate the deterministic engine from language interpretation/provider behavior.
    source_metadata = next(item for item in projects.list_project_sources(
        ref["project_id"], user["id"], user["company_id"]
    ) if item["source_id"] == sales_source_id)
    direct_catalog = semantic_planner._catalog_for_sources(
        empty_catalog, all_sources, {sales_source_id},
    )
    direct_dimensions = semantic_discovery.temporary_dimensions(
        frame, sales_source_id, "01_Ventas", ref["revision"], [],
    )
    direct_catalog = semantic_planner._catalog_with_temporary_dimensions(
        direct_catalog, direct_dimensions, [source_metadata],
    )
    direct_metadata, direct_aliases = semantic_planner._metadata([source_metadata], [], direct_catalog)
    currency_evidence = semantic_discovery.verified_currency(frame)
    direct_catalog, _, direct_definitions = semantic_planner._add_proposed_measures(
        [SimpleNamespace(name="Ventas netas", description="", source_ref="S1",
                         expression='SUM(COL("Venta_Neta_RD"))')],
        direct_catalog, [source_metadata], direct_aliases,
        {sales_source_id: currency_evidence},
    )
    direct_query = {
        "fact_source_id": sales_source_id,
        "dimension_ids": [direct_dimensions[0]["dimension_id"]],
        "measure_ids": [direct_definitions[0]["measure_id"]],
        "limit": 100,
    }
    direct_result = engine.run_query(
        catalog=direct_catalog, relationships=[], sources=[source_metadata], request=direct_query,
        source_loader=lambda _source_id: frame, owner_id=user["id"], company_id=user["company_id"],
        project_id=ref["project_id"], revision=ref["revision"], use_cache=False,
    )
    direct_certificate = measure_certification.reconcile_temporary_measures(
        catalog=direct_catalog, query=direct_query, result=direct_result, source_frame=frame,
        proposed_measure_ids=[direct_definitions[0]["measure_id"]],
    )[direct_definitions[0]["measure_id"]]
    assert direct_result["total_rows"] == 4
    assert direct_result["totals"]["Ventas netas"] == 8_227_200
    assert direct_certificate["calculation_status"] == "reconciled"
    assert direct_metadata["dimensions"]

    prompts = []

    def generate(target, prompt):
        assert target is connection
        payload = json.loads(prompt)
        metadata = payload["semantic_metadata"]
        assert [item["name"] for item in metadata["sources"]] == ["01_Ventas"]
        seller = next(item for item in metadata["dimensions"] if item["column"] == "Vendedor_ID")
        assert seller["lifecycle"] == "temporary"
        assert seller["validation_status"] == "validated"
        prompts.append(payload)
        return json.dumps({
            "status": "ready", "question": None,
            "proposed_measures": [{
                "name": "Ventas netas", "source_ref": "S1",
                "expression": 'SUM(COL("Venta_Neta_RD"))',
            }],
            "query": {
                "fact_source_id": "S1", "dimension_ids": [seller["dimension_ref"]],
                "measure_ids": ["N1"], "limit": 100,
                "visualization": {"type": "table"},
            },
        })

    monkeypatch.setattr(semantic_planner, "_complete", generate)
    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref,
        message="Calcula las ventas netas agrupadas por Vendedor_ID, utilizando exclusivamente la fuente 01_Ventas. Presenta una tabla con los resultados y el total general.",
    )))

    assert result["status"] == "ready", result["summary"]
    semantic = result["semantic_query"]
    assert [item["name"] for item in semantic["sources"]] == ["01_Ventas"]
    assert len(semantic["temporary_dimensions"]) == 1
    assert semantic["proposed_measures"][0]["currency"] == "DOP"
    records = semantic["result"]["records"]
    assert len(records) == 4
    expected = {seller: sum(amounts) for seller in (101, 202, 303, 404)}
    assert {row["Vendedor_ID"]: row["Ventas netas"] for row in records} == expected
    assert semantic["result"]["totals"]["Ventas netas"] == 8_227_200
    assert sum(row["Ventas netas"] for row in records) == 8_227_200
    trace = result["diagnostic_trace"]["events"]
    scope = next(item for item in trace if item["stage"] == "manifest.resolved")
    selected = next(item for item in trace
                    if item["stage"] == "sources.selected" and "selected_source_count" in item)
    validated_catalog = next(item for item in trace if item["stage"] == "catalog.validated")
    assert scope["source_scope"] == "explicit_restricted"
    assert scope["source_resolution"] == "resolved"
    assert selected["source_count"] == 8 and selected["selected_source_count"] == 1
    assert validated_catalog["temporary_dimension_count"] >= 1
    certificate = semantic["proposed_measures"][0]["certification"]
    assert certificate["calculation_status"] == "reconciled"
    assert {"same_source_grouping", "group_count_match", "group_values_recomputed_independently",
            "group_total_matches_general_total"}.issubset(certificate["checks"])
    persisted = projects.get_semantic_catalog(ref["project_id"], user["id"], user["company_id"])["catalog"]
    assert persisted["dimensions"] == [] and persisted["measures"] == []
    assert len(prompts) == 1


def test_explicit_source_scope_matches_specific_selected_source_and_never_falls_back():
    selected = [
        SimpleNamespace(source_id="source-sales", logical_name="Ventas"),
        SimpleNamespace(source_id="source-monthly-sales", logical_name="01_Ventas"),
        SimpleNamespace(source_id="source-products", logical_name="Articulos"),
    ]

    assert semantic_planner._explicit_source_scope(
        "Usa exclusivamente la fuente 01_Ventas para calcular ventas",
        selected,
    ) == (True, ["source-monthly-sales"])
    assert semantic_planner._explicit_source_scope(
        "Usa exclusivamente la fuente Compras para calcular el total",
        selected,
    ) == (True, [])
    ambiguous = [
        SimpleNamespace(source_id="source-one", logical_name="Ventas"),
        SimpleNamespace(source_id="source-two", logical_name="Ventas"),
    ]
    assert semantic_planner._explicit_source_scope(
        "Usa exclusivamente la fuente Ventas para calcular el total",
        ambiguous,
    ) == (True, [])
    assert semantic_planner._explicit_source_scope("Calcula ventas por familia", selected) == (False, [])
    assert semantic_planner._explicit_source_resolution(
        "Usa exclusivamente la fuente Compras para calcular el total", selected,
    ) == (True, [], "not_selected")
    assert semantic_planner._explicit_source_resolution(
        "Usa exclusivamente la fuente Ventas para calcular el total", ambiguous,
    ) == (True, [], "ambiguous")


def test_missing_explicit_source_is_traced_and_does_not_call_provider(project, monkeypatch):
    user, ref, client, _ = project
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: pytest.fail("No debe planificar sin fuente autorizada"))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref,
        message="Calcula el total agrupado por cliente utilizando exclusivamente la fuente Compras",
    )))

    assert result["status"] == "clarification"
    assert "no está entre las fuentes seleccionadas" in result["summary"]
    event = next(item for item in result["diagnostic_trace"]["events"]
                 if item["stage"] == "manifest.resolved")
    assert event["outcome"] == "failed"
    assert event["source_resolution"] == "not_selected"
    assert event["failure_category"] == "source_not_in_selection"
    assert not any(item["stage"] == "provider.planning"
                   and item["outcome"] == "started" for item in result["diagnostic_trace"]["events"])


def test_ambiguous_selected_source_name_is_traced_without_provider_execution(project, monkeypatch):
    user, ref, client, _ = project
    duplicate_id = add_source(user, ref, "Ventas!", pd.DataFrame({"Net": [1], "ClientID": [101]}))
    assert duplicate_id in ref["source_ids"]
    configure_personal_provider(monkeypatch)
    monkeypatch.setattr(semantic_planner, "_complete", lambda *_: pytest.fail("No debe planificar con fuente ambigua"))

    result = read(client.post("/api/v1/arex/chat/stream", json=body(
        ref,
        message="Calcula el total agrupado por cliente utilizando exclusivamente la fuente Ventas",
    )))

    assert result["status"] == "clarification"
    assert "coincide con más de una fuente" in result["summary"]
    event = next(item for item in result["diagnostic_trace"]["events"]
                 if item["stage"] == "manifest.resolved")
    assert event["outcome"] == "failed"
    assert event["source_resolution"] == "ambiguous"
    assert event["failure_category"] == "ambiguous_source_name"
    assert not any(item["stage"] == "provider.planning"
                   and item["outcome"] == "started" for item in result["diagnostic_trace"]["events"])


def test_semantic_manifest_budget_keeps_requested_dimension_and_only_emits_resolvable_aliases():
    frame = pd.DataFrame({f"Category {index}": ["A", "B"] * 10 for index in range(160)})
    source_id = "source-many-columns"
    source = {
        "source_id": source_id, "logical_name": "Catalogo", "columns": list(frame.columns),
        "numeric_columns": [],
    }
    catalog = {
        "tables": [{"source_id": source_id, "name": "Catalogo", "classification": "unclassified", "grain": ""}],
        "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
    }
    dimensions = semantic_discovery.temporary_dimensions(frame, source_id, "Catalogo", 3)

    fitted_catalog, fitted_dimensions, metadata, aliases = semantic_planner._fit_semantic_context(
        [source], [], catalog, dimensions, [], "Agrupa los resultados por Category 149",
    )

    assert len(fitted_dimensions) < len(dimensions)
    assert any(item["column"] == "Category 149" for item in fitted_dimensions)
    assert len(json.dumps(metadata, ensure_ascii=False, separators=(",", ":"))) <= semantic_planner.MAX_METADATA_CHARS
    assert len(aliases["dimensions"]) == len(fitted_catalog["dimensions"]) == len(fitted_dimensions)
    assert all(item["dimension_id"] in aliases["dimensions"].values() for item in fitted_dimensions)