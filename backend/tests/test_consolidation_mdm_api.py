import pytest
from fastapi.testclient import TestClient
from uuid import UUID, uuid4

from app import app
from backend.security import get_current_user
from backend.api.routes import consolidation as consolidation_routes
from backend.schemas.consolidation_mdm import MdmPublishRequest, MdmRunCancelRequest
from backend.services.consolidation import mdm_storage, storage as project_storage
from fastapi import HTTPException


def test_mdm_routes_are_registered_on_public_app_and_require_authentication():
    client = TestClient(app)
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert {"get"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains"].keys()
    assert {"post"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains"].keys()
    assert {"put"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}"].keys()
    assert {"post"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs"].keys()
    assert "202" in paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs"]["post"]["responses"]
    assert {"get"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}"].keys()
    assert {"post"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/cancel"].keys()
    assert {"get"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates"].keys()
    assert {"post"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates/{candidate_id}/decision"].keys()
    assert {"delete"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/relations/{relation_id}"].keys()
    assert {"delete"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/dictionary/{entry_id}"].keys()
    assert {"post"} <= paths["/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/publish"].keys()
    assert not any("service_role" in str(operation).casefold() for path in paths.values() for operation in path.values())

    domains = client.get("/api/v1/consolidation/projects/00000000-0000-4000-8000-000000000001/mdm/domains")
    create = client.post("/api/v1/consolidation/projects/00000000-0000-4000-8000-000000000001/mdm/domains", json={})
    assert domains.status_code == 401
    assert create.status_code == 401


def test_candidate_run_endpoint_enqueues_work_and_returns_before_worker_runs(monkeypatch):
    user_id = str(uuid4())
    project_id, domain_id = str(uuid4()), str(uuid4())
    worker_callbacks = []
    app.dependency_overrides[get_current_user] = lambda: {"id": user_id}
    monkeypatch.setattr(consolidation_routes.project_service, "get_project", lambda *_: {"storage_mode": "persistent"})
    monkeypatch.setattr(consolidation_routes.mdm_storage, "get_domain", lambda *_: {
        "domain_id": domain_id, "revision": 4, "source_mappings": [], "attributes": [],
    })
    monkeypatch.setattr(consolidation_routes.mdm_storage, "create_pending_run", lambda *args: {
        "run_id": args[2], "domain_id": domain_id, "revision": 4, "status": "pending",
        "stage": "queued", "progress": 0,
    })
    monkeypatch.setattr(consolidation_routes.mdm_jobs, "submit", lambda run_id, domain_key, worker: worker_callbacks.append((run_id, domain_key, worker)))
    try:
        with TestClient(app) as client:
            response = client.post(
                f"/api/v1/consolidation/projects/{project_id}/mdm/domains/{domain_id}/runs",
                json={"expected_revision": 4},
            )
        assert response.status_code == 202
        assert response.json()["status"] == "pending"
        assert len(worker_callbacks) == 1
        assert worker_callbacks[0][0] == response.json()["run_id"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_failed_publication_metadata_compensates_new_derived_source(monkeypatch):
    user_id, project_id, domain_id = str(uuid4()), str(uuid4()), str(uuid4())
    removed = []
    monkeypatch.setattr(consolidation_routes, "_mdm_project", lambda *_: None)
    monkeypatch.setattr(consolidation_routes.mdm_storage, "get_domain", lambda *_: {
        "domain_id": domain_id, "revision": 3, "name": "Productos", "attributes": [], "source_mappings": [],
    })
    monkeypatch.setattr(consolidation_routes.mdm_storage, "list_golden_records", lambda *_args, **_kwargs: {
        "total": 0, "records": [],
    })
    monkeypatch.setattr(consolidation_routes.mdm_storage, "get_latest_completed_run", lambda *_: {
        "revision": 3, "source_fingerprints": {},
    })
    monkeypatch.setattr(consolidation_routes, "_mdm_current_fingerprints", lambda *_: {})
    monkeypatch.setattr(project_storage, "semantic_fingerprint", lambda _dataframe: "a" * 64)
    monkeypatch.setattr(consolidation_routes.project_service, "publish_master_data_source", lambda *_, **kwargs: {
        "source_id": kwargs["source_id"], "dataset_version": 1,
    })
    monkeypatch.setattr(consolidation_routes.mdm_storage, "save_publication", lambda *_args, **_kwargs: (_ for _ in ()).throw(
        mdm_storage.MdmStorageError("fallo transaccional simulado", 409),
    ))
    monkeypatch.setattr(consolidation_routes.project_service, "remove_master_data_source",
                        lambda *args: removed.append(args) or True)
    with pytest.raises(HTTPException) as error:
        consolidation_routes.publish_mdm_dataset(
            project_id, domain_id, MdmPublishRequest(expected_revision=3), None, {"id": user_id},
        )
    assert error.value.status_code == 409
    assert len(removed) == 1
    assert removed[0][0:3] == (project_id, user_id, None)
    assert removed[0][4] == 1


def test_cancel_run_persists_request_before_signalling_local_worker(monkeypatch):
    user_id, project_id, domain_id, run_id = (str(uuid4()) for _ in range(4))
    calls = []
    monkeypatch.setattr(consolidation_routes, "_mdm_project", lambda *_: None)
    monkeypatch.setattr(consolidation_routes.mdm_jobs, "is_active", lambda _run_id: True)
    monkeypatch.setattr(consolidation_routes.mdm_storage, "request_run_cancellation", lambda *args: {
        "run_id": run_id, "status": "cancellation_requested", "stage": "cancellation_requested",
    })
    monkeypatch.setattr(consolidation_routes.mdm_jobs, "request_cancel", lambda identifier: calls.append(identifier) or True)
    response = consolidation_routes.cancel_mdm_run(
        project_id, domain_id, run_id,
        MdmRunCancelRequest(reason="prueba de cancelación"), None, {"id": user_id},
    )
    assert response["status"] == "cancellation_requested"
    assert calls == [run_id]


def test_candidate_review_filters_are_validated_and_forwarded(monkeypatch):
    user_id, project_id, domain_id, run_id, source_id = (str(uuid4()) for _ in range(5))
    captured = {}
    monkeypatch.setattr(consolidation_routes, "_mdm_project", lambda *_: None)
    monkeypatch.setattr(consolidation_routes.mdm_storage, "get_domain", lambda *_: {"revision": 2})
    monkeypatch.setattr(consolidation_routes.mdm_storage, "get_run", lambda *_: {"status": "completed"})
    monkeypatch.setattr(consolidation_routes, "_mdm_assert_run_current", lambda *_: None)
    monkeypatch.setattr(consolidation_routes.mdm_storage, "list_candidates", lambda *args, **kwargs: captured.update(kwargs) or {"total": 0, "candidates": []})

    response = consolidation_routes.read_mdm_candidates(
        project_id, domain_id, run_id, offset=25, limit=25, status="pending", search="filtro",
        strategy="ngram", has_contradiction=True, source_id=UUID(source_id), min_score=0.6, max_score=0.9,
        company_id=None, current_user={"id": user_id},
    )
    assert response["total"] == 0
    assert captured == {
        "offset": 25, "limit": 25, "status": "pending", "search": "filtro", "strategy": "ngram",
        "has_contradiction": True, "source_id": source_id, "min_score": 0.6, "max_score": 0.9,
    }
    with pytest.raises(HTTPException) as error:
        consolidation_routes.read_mdm_candidates(
            project_id, domain_id, run_id, offset=0, limit=25, min_score=0.9, max_score=0.2,
            company_id=None, current_user={"id": user_id},
        )
    assert error.value.status_code == 422
