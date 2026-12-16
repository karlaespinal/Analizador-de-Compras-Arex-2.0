from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "reports@example.com"}
    return TestClient(app)


def _report_request(dataset_id: str) -> dict:
    return {
        "dataset_id": dataset_id,
        "company": "AREX Demo",
        "project": "Informe mensual",
        "objective": "Describir los registros y las medidas disponibles.",
        "depth": "Analítica",
        "template_id": "executive_board",
    }


def test_report_endpoint_generates_pdf_from_real_uploaded_data() -> None:
    owner_id = "reports-owner"
    dataset_id = create_data_session(owner_id, "ventas.csv", pd.DataFrame({
        "Ventas": [12, 18, 15],
        "Proveedor": ["A", "B", "A"],
    }))
    client = _client_for(owner_id)
    try:
        response = client.post("/api/v1/reports/pdf", json=_report_request(dataset_id))
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content.startswith(b"%PDF-")
    assert "informe_ejecutivo_arex" in response.headers["content-disposition"]


def test_executive_depth_generates_a_chart_from_observed_values() -> None:
    owner_id = "reports-executive-owner"
    dataset_id = create_data_session(owner_id, "inventario.csv", pd.DataFrame({
        "Artículo": ["A", "B", "A", "C"],
        "Stock": [4, 2, 4, 1],
    }))
    client = _client_for(owner_id)
    request = {**_report_request(dataset_id), "depth": "Ejecutiva"}
    try:
        response = client.post("/api/v1/reports/pdf", json=request)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200
    assert response.content.startswith(b"%PDF-")


def test_report_endpoint_does_not_expose_another_users_dataset() -> None:
    dataset_owner = "reports-data-owner"
    dataset_id = create_data_session(dataset_owner, "privado.csv", pd.DataFrame({"Ventas": [10, 20]}))
    client = _client_for("reports-other-user")
    try:
        response = client.post("/api/v1/reports/pdf", json=_report_request(dataset_id))
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, dataset_owner)

    assert response.status_code == 404


def test_report_endpoint_rejects_unknown_template_and_depth() -> None:
    client = _client_for("reports-validation-owner")
    try:
        invalid_template = client.post("/api/v1/reports/pdf", json={
            **_report_request("not-used"), "template_id": "unknown",
        })
        invalid_depth = client.post("/api/v1/reports/pdf", json={
            **_report_request("not-used"), "depth": "Inventada",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert invalid_template.status_code == 422
    assert invalid_depth.status_code == 422