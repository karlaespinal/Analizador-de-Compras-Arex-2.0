from __future__ import annotations

from uuid import uuid4

import pandas as pd
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.consolidation_analytics import AnalyticsIndicatorDraftCreateRequest
from backend.security import get_current_user
from backend.services.consolidation import projects as project_service
from backend.services.consolidation.analytics import indicator_drafts
from backend.services.consolidation.analytics.catalog import empty_catalog


def test_indicator_draft_api_validates_revision_and_persists_only_executable_definitions(monkeypatch):
    owner_id = str(uuid4())
    project_id = str(uuid4())
    revision = {"value": 7, "mode": "persistent"}
    frame = pd.DataFrame({"Venta_Neta": [100, 200], "Moneda": ["DOP", "DOP"], "Familia": ["A", "B"]})
    source_id = "sales-source"
    sources = [{"source_id": source_id, "logical_name": "Ventas", "columns": list(frame.columns), "rows": 2}]
    saved = []
    draft_id = str(uuid4())

    monkeypatch.setattr(project_service, "get_project", lambda *_: {"storage_mode": revision["mode"]})
    monkeypatch.setattr(project_service, "get_semantic_catalog", lambda *_: {
        "revision": revision["value"], "catalog": empty_catalog(),
    })
    monkeypatch.setattr(project_service, "list_project_sources", lambda *_: sources)
    monkeypatch.setattr(project_service, "list_project_relationships", lambda *_: [])
    monkeypatch.setattr(
        "backend.api.routes.consolidation._source_loader", lambda *_: {source_id: frame}.__getitem__,
    )

    def create(_owner, _company, _project, *, name, project_revision, items):
        item = {"draft_id": draft_id, "project_id": project_id, "name": name,
                "project_revision": project_revision, "definition": {"items": items},
                "revision": 1, "status": "draft", "stale": False}
        saved[:] = [item]
        return dict(item)

    def list_drafts(_owner, _company, _project, current_revision):
        return {"project_id": project_id, "project_revision": current_revision,
                "items": [{**item, "stale": item["project_revision"] != current_revision} for item in saved]}

    def update(_owner, _company, _project, _draft_id, *, expected_draft_revision, name, project_revision, items):
        if not saved or saved[0]["revision"] != expected_draft_revision:
            raise indicator_drafts.IndicatorDraftError("conflicto de revisión", 409)
        saved[0].update({"name": name, "project_revision": project_revision,
                         "definition": {"items": items}, "revision": expected_draft_revision + 1})
        return dict(saved[0])

    def delete(_owner, _company, _project, _draft_id, expected_revision):
        if not saved or saved[0]["revision"] != expected_revision:
            raise indicator_drafts.IndicatorDraftError("conflicto de revisión", 409)
        saved.clear()

    monkeypatch.setattr(indicator_drafts, "create_indicator_draft", create)
    monkeypatch.setattr(indicator_drafts, "list_indicator_drafts", list_drafts)
    monkeypatch.setattr(indicator_drafts, "update_indicator_draft", update)
    monkeypatch.setattr(indicator_drafts, "delete_indicator_draft", delete)
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "draft-test@example.org"}
    client = TestClient(app)
    base = f"/api/v1/consolidation/projects/{project_id}/analytics/indicator-drafts"
    try:
        from backend.services.consolidation.analytics.indicator_availability import prepare_project_indicators

        def candidate_for(current_revision):
            prepared = prepare_project_indicators(
                catalog=empty_catalog(), sources=sources, relationships=[],
                source_loader={source_id: frame}.__getitem__, project_id=project_id, owner_id=owner_id,
                company_id=None, revision=current_revision,
            )
            return next(item for item in prepared.payload["templates"] if item["id"] == "sales.net")["candidates"][0]

        candidate = candidate_for(7)
        payload = {
            "expected_project_revision": 7, "name": "Ventas iniciales",
            "items": [{"candidate_id": candidate["candidate_id"], "dimension_id": None, "visualization": "table"}],
        }
        assert AnalyticsIndicatorDraftCreateRequest.model_validate(payload).items
        created = client.post(base, json=payload)
        assert created.status_code == 201, created.text
        normalized = created.json()["definition"]["items"][0]
        assert normalized["dimension_id"] == candidate["default_dimension_id"]
        assert set(normalized) == {"candidate_id", "dimension_id", "visualization"}
        invalid_candidate = {**payload, "items": [{"candidate_id": "not-current", "visualization": "table"}]}
        assert client.post(base, json=invalid_candidate).status_code == 409

        reopened = client.get(base)
        assert reopened.status_code == 200 and not reopened.json()["items"][0]["stale"]
        revision["value"] = 8
        assert client.get(base).json()["items"][0]["stale"]
        assert client.post(base, json=payload).status_code == 409

        current_candidate = candidate_for(8)
        updated = client.put(f"{base}/{draft_id}", json={
            **payload,
            "expected_project_revision": 8,
            "expected_draft_revision": 1,
            "name": "Ventas actualizadas",
            "items": [{"candidate_id": current_candidate["candidate_id"], "dimension_id": None,
                       "visualization": "kpi"}],
        })
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        assert not updated.json()["stale"]
        assert client.delete(f"{base}/{draft_id}?expected_revision=2").status_code == 204
        assert client.get(base).json()["items"] == []

        revision["mode"] = "temporary"
        assert client.get(base).status_code == 409
    finally:
        app.dependency_overrides.pop(get_current_user, None)