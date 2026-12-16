from __future__ import annotations

from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session
from backend.services import data_sessions as data_session_store
from backend.services import integration as integration_store


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "integration@example.com"}
    return TestClient(app)


def _uploaded_files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [
        ("files", ("stock.csv", b"SKU;Stock\nA;2\nB;5\n", "text/csv")),
        ("files", ("costs.csv", b"Code;Cost\nA;10\nA;11\nB;20\n", "text/csv")),
    ]


def test_integration_session_diagnoses_joins_pages_and_exports_real_data() -> None:
    client = _client_for("integration-owner")
    try:
        created = client.post("/api/v1/integrations/sessions", files=_uploaded_files())
        assert created.status_code == 201
        session = created.json()
        stock = next(source for source in session["sources"] if source["filename"] == "stock.csv")
        costs = next(source for source in session["sources"] if source["filename"] == "costs.csv")

        request = {
            "principal_source_id": stock["source_id"],
            "method": "left",
            "normalize": True,
            "sources": [{
                "source_id": costs["source_id"],
                "connectors": [{"principal_column": "SKU", "source_column": "Code"}],
                "columns": ["Cost"],
                "duplicate_policy": "first",
            }],
        }
        diagnosed = client.post(
            f"/api/v1/integrations/sessions/{session['integration_id']}/diagnose",
            json=request,
        )
        assert diagnosed.status_code == 200
        assert diagnosed.json()["diagnostics"][0]["coincidencias_principal"] == 2
        assert diagnosed.json()["diagnostics"][0]["grupos_duplicados"] == 1

        executed = client.post(
            f"/api/v1/integrations/sessions/{session['integration_id']}/execute",
            json=request,
        )
        assert executed.status_code == 200
        assert executed.json()["rows"] == 2
        assert executed.json()["columns"] == ["SKU", "Stock", "Cost"]
        assert [row["Cost"] for row in executed.json()["records"]] == ["10", "20"]

        published = client.post(f"/api/v1/integrations/sessions/{session['integration_id']}/publish")
        assert published.status_code == 200, published.text
        dashboard = client.post("/api/v1/dashboard/analysis", json={"dataset_id": published.json()["dataset_id"]})
        assert dashboard.status_code == 200, dashboard.text
        assert dashboard.json()["source_id"] == published.json()["dataset_id"]
        client.delete(f"/api/v1/data/{published.json()['dataset_id']}")

        page = client.get(
            f"/api/v1/integrations/sessions/{session['integration_id']}/result",
            params={"page": 2, "page_size": 1},
        )
        assert page.status_code == 200
        assert page.json()["records"][0]["SKU"] == "B"

        csv_export = client.get(
            f"/api/v1/integrations/sessions/{session['integration_id']}/export",
            params={"format": "csv"},
        )
        xlsx_export = client.get(
            f"/api/v1/integrations/sessions/{session['integration_id']}/export",
            params={"format": "xlsx"},
        )
        assert csv_export.status_code == 200
        assert b"SKU,Stock,Cost" in csv_export.content
        assert xlsx_export.status_code == 200
        assert xlsx_export.content.startswith(b"PK")
    finally:
        if "session" in locals():
            client.delete(f"/api/v1/integrations/sessions/{session['integration_id']}")
        app.dependency_overrides.pop(get_current_user, None)


def test_integration_session_reads_selected_excel_sheet_and_header_row() -> None:
    workbook = BytesIO()
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        pd.DataFrame({"unused": ["x"]}).to_excel(writer, sheet_name="First", index=False)
        pd.DataFrame([["Report", None], ["SKU", "Stock"], ["A", 3]]).to_excel(
            writer, sheet_name="Inventory", index=False, header=False,
        )
    client = _client_for("integration-sheet-owner")
    files = _uploaded_files() + [
        ("files", ("book.xlsx", workbook.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
    ]
    try:
        created = client.post("/api/v1/integrations/sessions", files=files)
        assert created.status_code == 201
        session = created.json()
        source = next(item for item in session["sources"] if item["filename"] == "book.xlsx")
        updated = client.patch(
            f"/api/v1/integrations/sessions/{session['integration_id']}/sources/{source['source_id']}",
            json={"sheet": "Inventory", "header_row": 2},
        )
        assert updated.status_code == 200
        assert updated.json()["columns"] == ["SKU", "Stock"]
        assert updated.json()["preview"][0]["Stock"] == 3
    finally:
        if "session" in locals():
            client.delete(f"/api/v1/integrations/sessions/{session['integration_id']}")
        app.dependency_overrides.pop(get_current_user, None)


def test_integration_session_is_private_to_authenticated_owner() -> None:
    owner_client = _client_for("integration-private-owner")
    created = owner_client.post("/api/v1/integrations/sessions", files=_uploaded_files())
    assert created.status_code == 201
    session_id = created.json()["integration_id"]

    other_client = _client_for("integration-other-owner")
    try:
        response = other_client.get(f"/api/v1/integrations/sessions/{session_id}")
        assert response.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: {"id": "integration-private-owner", "email": "integration@example.com"}
        owner_client.delete(f"/api/v1/integrations/sessions/{session_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_integration_session_rejects_single_file_upload() -> None:
    client = _client_for("integration-validation-owner")
    try:
        response = client.post(
            "/api/v1/integrations/sessions",
            files=[("files", ("only.csv", b"SKU\nA\n", "text/csv"))],
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 422


def test_integration_expiry_and_logout_preserve_an_active_operation(monkeypatch) -> None:
    now = 0
    monkeypatch.setattr(integration_store, "monotonic", lambda: now)
    monkeypatch.setattr(integration_store, "SESSION_TTL_SECONDS", 60)
    owner = "integration-active-owner"
    created = integration_store.create_integration_session(owner, [
        ("stock.csv", b"SKU;Stock\nA;2\n"),
        ("costs.csv", b"Code;Cost\nA;10\n"),
    ])
    integration_id = created["integration_id"]

    with integration_store._access(integration_id, owner) as session:
        now = 61
        integration_store._remove_expired(now)
        assert integration_id in integration_store._sessions
        assert integration_store.delete_owner_integration_sessions(owner) == 1
        assert session.pending_delete
        with pytest.raises(integration_store.IntegrationSessionError):
            integration_store.get_integration_session(integration_id, owner)

    assert integration_id not in integration_store._sessions


def test_logout_clears_integration_files_and_its_published_source() -> None:
    owner = "integration-logout-owner"
    client = _client_for(owner)
    created = client.post("/api/v1/integrations/sessions", files=_uploaded_files())
    assert created.status_code == 201
    integration_id = created.json()["integration_id"]
    dataset_id = create_data_session(
        owner,
        "published.csv",
        pd.DataFrame({"SKU": ["A"]}),
        "company-a",
    )
    integration_store._sessions[integration_id].published_dataset_id = dataset_id

    try:
        response = client.delete("/api/v1/data/sources")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 204
    assert integration_id not in integration_store._sessions
    assert dataset_id not in data_session_store._sessions


