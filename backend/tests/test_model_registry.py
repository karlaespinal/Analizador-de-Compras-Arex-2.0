from contextlib import contextmanager
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import app
from backend.schemas.model_registry import ModelRegistryDraftRequest
from backend.services import model_registry
from backend.services.consolidation import storage as consolidation_storage


def _validation_snapshot(*, quality_rules=None):
    return {
        "project_id": "project-1", "storage_mode": "persistent", "revision": 7,
        "name": "Ventas", "description": "", "created_at": "2026-12-21T00:00:00Z",
        "updated_at": "2026-12-21T00:00:00Z",
        "model": {"tables": [{"source_id": "source-1"}], "viewport": {"zoom": 1}},
        "sources": [{"source_id": "source-1", "durable": True}], "relationships": [], "pipelines": [],
        "quality_rules": quality_rules or [], "semantic_catalog": {},
    }


def test_model_registry_routes_are_mounted_and_require_authentication():
    client = TestClient(app)

    response = client.get("/api/v1/consolidation/models")
    schema = client.get("/openapi.json").json()

    assert response.status_code == 401
    assert "/api/v1/consolidation/models" in schema["paths"]
    assert "/api/v1/consolidation/models/{model_id}/publish" in schema["paths"]
    assert "/api/v1/consolidation/models/{model_id}/versions/{version}/sources/{source_id}/consume" in schema["paths"]
    assert "/api/v1/consolidation/models/{model_id}/versions/{version}/context" in schema["paths"]


def test_model_registry_draft_contract_rejects_empty_text_and_unknown_fields():
    with pytest.raises(ValidationError):
        ModelRegistryDraftRequest(expected_project_revision=1, name="  ", category="ventas")
    with pytest.raises(ValidationError):
        ModelRegistryDraftRequest(expected_project_revision=1, name="Modelo", category="ventas", owner_id="forged")


def test_snapshot_hash_is_canonical_and_rejects_non_finite_values():
    left = model_registry._canonical_json({"b": 2, "a": [1, "á"]})
    right = model_registry._canonical_json({"a": [1, "á"], "b": 2})

    assert left == right
    with pytest.raises(model_registry.ModelRegistryError):
        model_registry._canonical_json({"measure": float("nan")})


def test_data_context_contains_authorized_semantics_but_no_dataset_rows(monkeypatch):
    monkeypatch.setattr(model_registry, "get_version", lambda *_: {
        "model": {"name": "Ventas", "category": "ventas", "source_project_id": "project-1"},
        "version": 2, "snapshot_sha256": "a" * 64,
        "snapshot": {
            "project": {"revision": 9},
            "sources": [{"source_id": "source-1", "logical_name": "Ventas", "rows": 100,
                         "columns": ["sku", "amount"], "artifact_sha256": "b" * 64}],
            "relationships": [{"relationship_id": "rel-1", "status": "confirmed"}],
            "semantic_catalog": {"dimensions": [{"dimension_id": "family"}],
                                 "hierarchies": [], "measures": [{"measure_id": "net_sales"}]},
        },
    })

    context = model_registry.get_data_context("model-1", 2, "user-1", "company-1")

    assert context["company_id"] == "company-1"
    assert context["model"]["version"] == 2
    assert context["measures"][0]["measure_id"] == "net_sales"
    assert context["sources"][0]["rows"] == 100
    assert "records" not in context
    assert context["access_restrictions"]["requires_active_company_membership"]


def test_validation_blocks_many_to_many_pending_relationships_and_invalid_semantic_catalog(monkeypatch):
    snapshot = _validation_snapshot()
    monkeypatch.setattr(model_registry.projects, "get_model_registry_project_snapshot", lambda *_: snapshot)
    monkeypatch.setattr(model_registry.modeler, "validate_model", lambda *_: {
        "findings": [
            {"code": "many_to_many", "severity": "warning", "message": "N:N"},
            {"code": "relationship_pending", "severity": "warning", "message": "Pendiente"},
            {"code": "table_disconnected", "severity": "warning", "message": "Desconectada"},
        ],
        "summary": {},
    })
    monkeypatch.setattr(model_registry, "catalogue_payload", lambda *_: {"measures": [], "dimensions": []})
    monkeypatch.setattr(model_registry, "validate_catalog", lambda catalog, _sources: catalog)
    monkeypatch.setattr(model_registry, "_quality_results", lambda *_: {"sources": [], "blockers": [], "warnings": []})
    monkeypatch.setattr(model_registry.mdm_storage, "list_domains", lambda *_: [])

    report = model_registry.build_validation("project-1", "owner", None)

    assert not report["valid"]
    assert {item["code"] for item in report["blockers"]} == {"many_to_many", "relationship_pending"}
    assert {item["code"] for item in report["warnings"]} == {"table_disconnected", "no_measures", "no_dimensions"}


def test_blocking_quality_failure_prevents_model_validation(monkeypatch):
    snapshot = _validation_snapshot(quality_rules=[{"source_id": "source-1", "rule_id": "required", "active": True}])
    monkeypatch.setattr(model_registry.projects, "get_model_registry_project_snapshot", lambda *_: snapshot)
    monkeypatch.setattr(model_registry.modeler, "validate_model", lambda *_: {"findings": [], "summary": {}})
    monkeypatch.setattr(model_registry, "catalogue_payload", lambda *_: {"measures": [], "dimensions": []})
    monkeypatch.setattr(model_registry, "validate_catalog", lambda catalog, _sources: catalog)
    monkeypatch.setattr(model_registry.mdm_storage, "list_domains", lambda *_: [])

    @contextmanager
    def source_access(*_):
        yield SimpleNamespace(), pd.DataFrame({"sku": ["A"]})

    monkeypatch.setattr(model_registry.projects, "access_source", source_access)
    monkeypatch.setattr(model_registry, "analyze_quality", lambda *_args, **_kwargs: {
        "analysis_mode": "complete", "rows": 1, "rules_total": 1, "rules_passed": 0,
        "rules_failed": 1, "rules": [{"rule_id": "required", "name": "Obligatorio", "passed": False,
                                      "failed_rows": 1, "severity": "blocking"}],
    })

    report = model_registry.build_validation("project-1", "owner", None)

    assert not report["valid"]
    assert report["blockers"][0]["code"] == "quality_rule_failed"
    assert report["blockers"][0]["failed_rows"] == 1


def test_invalid_semantic_measure_blocks_model_validation(monkeypatch):
    snapshot = _validation_snapshot()
    monkeypatch.setattr(model_registry.projects, "get_model_registry_project_snapshot", lambda *_: snapshot)
    monkeypatch.setattr(model_registry.modeler, "validate_model", lambda *_: {"findings": [], "summary": {}})
    monkeypatch.setattr(model_registry, "catalogue_payload", lambda *_: {"tables": [], "measures": [], "dimensions": []})
    monkeypatch.setattr(model_registry, "validate_catalog", lambda *_: (_ for _ in ()).throw(
        model_registry.AnalyticsCatalogError("Medida inválida"),
    ))
    monkeypatch.setattr(model_registry, "_quality_results", lambda *_: {"sources": [], "blockers": [], "warnings": []})
    monkeypatch.setattr(model_registry.mdm_storage, "list_domains", lambda *_: [])

    report = model_registry.build_validation("project-1", "owner", None)

    assert not report["valid"]
    assert report["blockers"][0]["code"] == "semantic_catalog_invalid"
    assert report["blockers"][0]["message"] == "Medida inválida"


def test_published_manifest_has_restore_metadata_and_semantic_hash(monkeypatch):
    frame = pd.DataFrame({"sku": pd.Series(["0007", "AB-01"], dtype="string"), "quantity": [2, 5]})
    source = SimpleNamespace(
        logical_name="Productos", filename="products.csv", source_kind="upload", version=1,
        dataset_id=None, dataset_version=None,
    )

    @contextmanager
    def source_access(*_):
        yield source, frame

    monkeypatch.setattr(model_registry.projects, "access_source", source_access)
    monkeypatch.setattr(model_registry, "catalogue_payload", lambda *_: {"measures": [], "dimensions": []})
    snapshot = {
        "revision": 3, "project_id": "project-1", "name": "Productos", "description": "",
        "created_at": "now", "updated_at": "now", "sources": [{"source_id": "source-1"}],
        "model": {"tables": []}, "relationships": [], "pipelines": [], "quality_rules": [],
        "semantic_catalog": {},
    }

    manifest, artifacts = model_registry._project_manifest("project-1", "owner", None, snapshot)
    digest, artifact, metadata = artifacts[0]
    restored = consolidation_storage.restore_snapshot(artifact, metadata)

    assert manifest["sources"][0]["project_revision"] == 3
    assert metadata["artifact_sha256"] == digest
    assert metadata["semantic_sha256"]
    assert metadata["artifact_format"] in {"parquet", "xlsx"}
    assert str(restored["sku"].dtype) == "string"
    assert restored["sku"].tolist() == ["0007", "AB-01"]
    assert restored["quantity"].tolist() == [2, 5]


def test_projected_model_source_preview_is_not_a_direct_or_unauthenticated_route():
    client = TestClient(app)
    response = client.get(
        "/api/v1/consolidation/models/00000000-0000-4000-8000-000000000001/versions/1/"
        "sources/00000000-0000-4000-8000-000000000002/preview"
    )

    assert response.status_code == 401