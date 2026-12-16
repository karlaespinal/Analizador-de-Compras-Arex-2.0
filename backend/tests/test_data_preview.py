from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import delete_data_session
from backend.services.data_preview import MAX_UPLOAD_BYTES, DataPreviewError, crear_vista_previa


@pytest.fixture
def preview_dataset_cleanup():
    dataset_ids = []
    try:
        yield dataset_ids
    finally:
        for dataset_id in dataset_ids:
            delete_data_session(dataset_id, "user-1")


def test_preview_requires_a_supabase_session() -> None:
    response = TestClient(app).post(
        "/api/v1/data/preview",
        files={"file": ("stock.csv", b"SKU,Stock actual\nA-1,4\n", "text/csv")},
    )

    assert response.status_code == 401


def test_preview_reads_csv_with_legacy_normalization_and_detects_roles(preview_dataset_cleanup: list[str]) -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/data/preview",
            files={
                "file": (
                    "inventario.csv",
                    "SKU;Stock actual;Costo unitario\nA-1;8;2.5\nA-2;0;4.0\n".encode(),
                    "text/csv",
                ),
            },
            data={"header_row": "1"},
        )
        if response.status_code == 200:
            preview_dataset_cleanup.append(response.json()["dataset_id"])
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["filename"] == "inventario.csv"
    assert payload["rows"] == 2
    assert payload["columns"] == ["SKU", "Stock actual", "Costo unitario"]
    assert payload["mapping"]["codigo"] == "SKU"
    assert payload["mapping"]["stock"] == "Stock actual"
    assert len(payload["preview"]) == 2
    assert payload["preview_limit"] == 100
    assert payload["sheets"] == []


def test_preview_rejects_an_unsupported_file_type() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/data/preview",
            files={"file": ("inventory.json", b"{}", "application/json")},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 415
    assert "Formato no compatible" in response.json()["detail"]


def test_preview_reads_the_selected_excel_sheet_and_header_row(preview_dataset_cleanup: list[str]) -> None:
    workbook = BytesIO()
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        pd.DataFrame([["Reporte", None], ["SKU", "Stock actual"], ["A-1", 4]]).to_excel(
            writer,
            sheet_name="Inventario",
            index=False,
            header=False,
        )
        pd.DataFrame([["No usar"]]).to_excel(writer, sheet_name="Otra", index=False, header=False)

    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/data/preview",
            files={"file": ("inventario.xlsx", workbook.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"sheet": "Inventario", "header_row": "2"},
        )
        if response.status_code == 200:
            preview_dataset_cleanup.append(response.json()["dataset_id"])
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["sheets"] == ["Inventario", "Otra"]
    assert payload["selected_sheet"] == "Inventario"
    assert payload["header_row"] == 2
    assert payload["columns"] == ["SKU", "Stock actual"]
    assert payload["preview"] == [{"SKU": "A-1", "Stock actual": 4}]


def test_preview_rejects_oversized_content_before_parsing() -> None:
    with pytest.raises(DataPreviewError) as error:
        crear_vista_previa("inventory.csv", b"x" * (MAX_UPLOAD_BYTES + 1))

    assert error.value.status_code == 413
