from __future__ import annotations

from uuid import uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import app
from backend.api.routes import projected as projected_routes
from backend.schemas.projected import ProjectedCalculateRequest
from backend.security import get_current_user
from backend.services import model_registry
from backend.services.projected import validate_projected_source
from backend.services.projected_sessions import delete_projected_result, get_projected_result


def _published_source() -> pd.DataFrame:
    return pd.DataFrame({
        "Código artículo": ["001-A", "002-B"],
        "Existencias": [0, 25],
        **{f"M.{12 - month}": [month + 2, month + 1] for month in range(12)},
    })


def _published_request(model_id: str, source_id: str, digest: str) -> dict:
    return {
        "source_type": "published_model",
        "model_id": model_id,
        "model_version": 2,
        "source_id": source_id,
        "expected_snapshot_sha256": digest,
        "mapping": {"codigo": "Código artículo", "stock": "Existencias"},
        "config": {"hist": 12},
    }


def test_published_model_source_reuses_projected_calculation_and_preserves_codes(monkeypatch) -> None:
    owner_id = str(uuid4())
    model_id = str(uuid4())
    source_id = str(uuid4())
    digest = "a" * 64
    company_id = str(uuid4())
    frame = _published_source()
    model = {"model_id": model_id, "name": "Abastecimiento", "status": "published", "current_version": 2}
    publication = {
        "model": model,
        "version": 2,
        "snapshot_sha256": digest,
        "snapshot": {
            "semantic_catalog": {
                "tables": [{"source_id": source_id, "name": "Inventario consolidado"}],
                "dimensions": [],
                "hierarchies": [],
                "measures": [],
            },
            "sources": [{
                "source_id": source_id,
                "logical_name": "Inventario consolidado",
                "rows": len(frame),
                "columns": list(frame.columns),
                "artifact_format": "parquet",
                "artifact_sha256": digest,
            }],
        },
    }
    monkeypatch.setattr(model_registry, "get_model", lambda *_: model)
    monkeypatch.setattr(model_registry, "get_version", lambda *_: publication)
    monkeypatch.setattr(model_registry, "get_published_source", lambda *_: (frame, {
        "model_id": model_id,
        "model_name": model["name"],
        "model_version": 2,
        "source_id": source_id,
        "source_name": "Inventario consolidado",
        "snapshot_sha256": digest,
        "read_only_origin": True,
    }))
    monkeypatch.setattr(projected_routes, "verify_projected_company", lambda *_: None)
    monkeypatch.setattr(projected_routes, "record_projected_run", lambda *_: None)
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "planner@example.test"}
    client = TestClient(app)
    response = client.post(
        "/api/v1/projected/calculate",
        json={**_published_request(model_id, source_id, digest), "company_id": company_id},
    )

    result_id = response.json().get("result_id") if response.status_code == 200 else None
    try:
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["source_type"] == "published_model"
        assert payload["model"]["model_id"] == model_id
        assert payload["model"]["version"] == 2
        assert payload["model"]["snapshot_sha256"] == digest
        result = get_projected_result(result_id, owner_id)
        assert "001-A" in result.dataframe["Código"].astype(str).tolist()
        assert result.provenance["model_version"] == 2
    finally:
        if result_id:
            delete_projected_result(result_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)


def test_published_model_request_requires_complete_version_reference() -> None:
    with pytest.raises(ValidationError):
        ProjectedCalculateRequest.model_validate({
            "source_type": "published_model",
            "mapping": {"codigo": "SKU"},
        })

    with pytest.raises(ValidationError):
        ProjectedCalculateRequest.model_validate({
            **_published_request(str(uuid4()), str(uuid4()), "a" * 64),
            "dataset_id": "some-temporary-dataset",
        })


def test_duplicate_product_rows_require_explicit_granularity_confirmation(monkeypatch) -> None:
    model_id, source_id = str(uuid4()), str(uuid4())
    frame = _published_source()
    frame.loc[1, "Código artículo"] = "001-A"
    monkeypatch.setattr(
        "backend.services.projected_procurement._load_published_source",
        lambda *_args: (frame, {"logical_name": "Inventario"}, {"model_id": model_id}),
    )
    request = ProjectedCalculateRequest.model_validate({
        **_published_request(model_id, source_id, "a" * 64),
        "config": {"hist": 12},
    })

    validation = validate_projected_source(request, str(uuid4()))

    assert validation["valid"] is False
    assert any("confirmación explícita de la granularidad" in warning for warning in validation["warnings"])
    confirmed = request.model_copy(update={
        "config": request.config.model_copy(update={"confirmar_granularidad_aditiva": True}),
    })
    assert validate_projected_source(confirmed, str(uuid4()))["valid"] is True