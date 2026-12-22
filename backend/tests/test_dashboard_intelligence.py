from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import app
from backend.schemas.dashboard_intelligence import DashboardDefinition, SavedDashboardCreateRequest
from backend.services import dashboard_intelligence, model_registry


def _published_payload(status="published"):
    model_id = str(uuid4())
    source_id = str(uuid4())
    digest = "a" * 64
    model = {
        "model_id": model_id, "owner_id": str(uuid4()), "company_id": str(uuid4()),
        "status": status, "current_version": 2, "name": "Ventas", "category": "comercial",
    }
    published = {
        "version": 2, "snapshot_sha256": digest, "published_at": "2026-12-21T00:00:00+00:00",
        "published_by": str(uuid4()), "validation": {"warnings": []},
        "snapshot": {
            "sources": [{"source_id": source_id}], "relationships": [],
            "semantic_catalog": {
                "tables": [{"source_id": source_id}],
                "dimensions": [], "hierarchies": [], "measures": [],
            },
        },
    }
    return model_id, source_id, digest, model, published


def test_dashboard_published_routes_are_mounted_and_keep_authentication():
    client = TestClient(app)
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]

    assert client.get("/api/v1/dashboard/models").status_code == 401
    assert client.post("/api/v1/dashboard/saved").status_code == 401
    assert "/api/v1/dashboard/models" in paths
    assert "/api/v1/dashboard/models/{model_id}/versions/{version}/query" in paths
    assert "/api/v1/dashboard/models/{model_id}/versions/{version}/drillthrough" in paths
    assert "/api/v1/dashboard/saved" in paths
    assert "/api/v1/dashboard/saved/{dashboard_id}" in paths
    assert "/api/v1/dashboard/summary" in paths


def test_published_dashboard_schema_bounds_widgets_and_rejects_untrusted_fields():
    with pytest.raises(ValidationError):
        DashboardDefinition(widgets=[])
    with pytest.raises(ValidationError):
        DashboardDefinition(widgets=[{"widget_id": "w1", "title": "Ventas", "query": {"measure_ids": ["m1"], "forged_sql": "select 1"}}])
    with pytest.raises(ValidationError):
        SavedDashboardCreateRequest(
            model_id="not-a-uuid", version=1, expected_snapshot_sha256="a" * 64,
            name="Prueba", definition={"widgets": [{"title": "KPI", "query": {"measure_ids": ["m1"]}}]},
        )

    with pytest.raises(ValidationError):
        DashboardDefinition(
            widgets=[{"widget_id": "w1", "title": "Ventas", "query": {"measure_ids": ["m1"]}}],
            shared_filters=[{"dimension_id": "family", "operator": "raw_sql", "value": "select 1"}],
        )


def test_archived_publication_is_not_queryable(monkeypatch):
    model_id, _, _, model, _ = _published_payload("archived")
    monkeypatch.setattr(model_registry, "get_model", lambda *_: model)
    monkeypatch.setattr(model_registry, "get_version", lambda *_: pytest.fail("No debe cargar una versión archivada"))

    with pytest.raises(dashboard_intelligence.DashboardIntelligenceError) as error:
        dashboard_intelligence.consumable_model(model_id, 2, "owner", model["company_id"])

    assert error.value.status_code == 404


def test_query_uses_exact_published_version_and_checks_source_allowlist(monkeypatch):
    model_id, source_id, digest, model, published = _published_payload()
    monkeypatch.setattr(model_registry, "get_model", lambda *_: model)
    monkeypatch.setattr(model_registry, "get_version", lambda *_: published)
    frame = object()
    loaded_sources = []

    def get_source(request_model, version, request_source, *_):
        loaded_sources.append((request_model, version, request_source))
        return frame, {"artifact_sha256": digest}

    monkeypatch.setattr(model_registry, "get_published_source", get_source)
    captured = {}

    @contextmanager
    def query_slot():
        yield

    def run_query(**kwargs):
        captured.update(kwargs)
        assert kwargs["source_loader"](source_id) is frame
        return {"records": [], "totals": {}}

    monkeypatch.setattr(dashboard_intelligence.analytics_engine, "query_slot", query_slot)
    monkeypatch.setattr(dashboard_intelligence.analytics_engine, "run_query", run_query)
    query = {"measure_ids": ["sales"], "dimension_ids": [], "filters": [], "limit": 20}

    result = dashboard_intelligence.execute_published_query(
        model_id, 2, "owner", model["company_id"], digest, query,
    )

    assert result["model"]["version"] == 2
    assert captured["project_id"] == f"published:{model_id}:{digest}"
    assert loaded_sources == [(model_id, 2, source_id)]
    with pytest.raises(dashboard_intelligence.DashboardIntelligenceError) as error:
        captured["source_loader"]("not-in-snapshot")
    assert error.value.status_code == 404


def test_wrong_snapshot_hash_rejects_before_analytics_execution(monkeypatch):
    model_id, _, digest, model, published = _published_payload()
    monkeypatch.setattr(model_registry, "get_model", lambda *_: model)
    monkeypatch.setattr(model_registry, "get_version", lambda *_: published)
    monkeypatch.setattr(dashboard_intelligence.analytics_engine, "run_query", lambda **_: pytest.fail("No debe ejecutar"))

    with pytest.raises(dashboard_intelligence.DashboardIntelligenceError) as error:
        dashboard_intelligence.execute_published_query(
            model_id, 2, "owner", model["company_id"], "b" * 64,
            {"measure_ids": ["sales"], "dimension_ids": []},
        )

    assert digest != "b" * 64
    assert error.value.status_code == 409


def test_saved_definition_validates_shared_filters_in_each_widget_query(monkeypatch):
    model_id, _, digest, model, published = _published_payload()
    monkeypatch.setattr(model_registry, "get_model", lambda *_: model)
    monkeypatch.setattr(model_registry, "get_version", lambda *_: published)
    captured = []
    monkeypatch.setattr(
        dashboard_intelligence.analytics_engine,
        "build_query_plan",
        lambda catalog, relationships, sources, query: captured.append(query),
    )
    definition = {
        "widgets": [{"widget_id": "w1", "title": "Ventas", "query": {
            "measure_ids": ["sales"], "dimension_ids": [], "filters": [],
        }}],
        "layout": [],
        "shared_filters": [{"dimension_id": "family", "operator": "eq", "value": "Filtros"}],
    }

    validated = dashboard_intelligence._validated_definition(
        model_id, 2, "owner", model["company_id"], digest, definition,
    )

    assert captured[0]["filters"] == definition["shared_filters"]
    assert validated["widgets"][0]["query"]["filters"] == []
    assert validated["shared_filters"] == definition["shared_filters"]