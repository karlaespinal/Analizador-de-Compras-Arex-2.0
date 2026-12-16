from io import BytesIO

import pandas as pd
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session


def test_dashboard_summary_requires_a_supabase_session() -> None:
    response = TestClient(app).post(
        "/api/v1/dashboard/summary",
        files={"file": ("stock.csv", b"SKU,Stock actual\nA-1,4\n", "text/csv")},
    )

    assert response.status_code == 401


def test_dashboard_summary_uses_real_inventory_metrics() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/summary",
            files={
                "file": (
                    "inventario.csv",
                    (
                        "SKU;Stock actual;Stock mínimo;Stock máximo;Costo unitario\n"
                        "A-1;0;2;10;5\n"
                        "A-2;1;3;10;4\n"
                        "A-3;20;2;10;2\n"
                        "A-4;6;2;10;3\n"
                    ).encode(),
                    "text/csv",
                ),
            },
            data={"header_row": "1"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["filename"] == "inventario.csv"
    assert payload["rows"] == 4
    assert payload["summary"] == {
        "skus": 4,
        "valor_inventario": 62.0,
        "rotura": 1,
        "bajo_minimo": 1,
        "sobrestock": 1,
    }
    assert payload["stock_distribution"] == {
        "Óptimo": 1,
        "Bajo mínimo": 1,
        "Rotura": 1,
        "Sobrestock": 1,
    }
    assert payload["mapping"]["stock"] == "Stock actual"


def test_dashboard_summary_returns_only_sku_count_when_inventory_columns_are_absent() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/dashboard/summary",
            files={"file": ("catalogo.csv", b"Nombre,Marca\nUno,A\nDos,B\n", "text/csv")},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"] == {"skus": 2}
    assert payload["stock_distribution"] == {}


def test_dashboard_analysis_uses_the_existing_data_lineal_session() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "analysis-user", "email": "analysis@example.com"}
    client = TestClient(app)
    try:
        upload = client.post(
            "/api/v1/data/preview",
            files={
                "file": (
                    "inventario.csv",
                    (
                        "SKU,Descripción,Grupo,Procedencia,Proveedor,Stock actual,Stock mínimo,Stock máximo,"
                        "Costo unitario,Lead time,M.12,M.11,M.1,Categoría ABC,Tendencia\n"
                        "A-1,Artículo uno,Grupo A,Local,Proveedor X,0,2,10,5,12,3,4,8,A,A Alza\n"
                        "A-2,Artículo dos,Grupo B,Internacional,Proveedor Y,7,2,10,4,20,2,1,1,B,Ventas Bajas\n"
                    ).encode(),
                    "text/csv",
                ),
            },
        )
        assert upload.status_code == 200
        dataset_id = upload.json()["dataset_id"]

        response = client.post(
            "/api/v1/dashboard/analysis",
            json={"dataset_id": dataset_id, "granularity": "Mensual"},
        )
        client.delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source_id"] == dataset_id
    assert payload["categories"]["resumen"]["kpis"]["rotura"] == 1
    assert payload["categories"]["ventas"]["charts"]["historical_sales"]["data"][0] == {
        "label": "M.12",
        "value": 5.0,
    }
    assert payload["categories"]["inventario"]["charts"]["stock_state"]["available"] is True
    assert payload["categories"]["proveedores"]["charts"]["lead_time"]["data"][0]["label"] == "Proveedor Y"
    assert payload["categories"]["vendedores"]["available"] is False


def test_dashboard_analysis_applies_manual_mapping_for_unrecognized_headers() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "mapping-user", "email": "mapping@example.com"}
    client = TestClient(app)
    try:
        upload = client.post(
            "/api/v1/data/preview",
            files={"file": ("custom.csv", b"RawQty,UnitCost,RawFamily,ItemKey\n5,4,Family A,X\n3,10,Family B,Y\n", "text/csv")},
        )
        assert upload.status_code == 200
        dataset_id = upload.json()["dataset_id"]
        unmapped = client.post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
        assert unmapped.status_code == 200
        assert unmapped.json()["categories"]["inventario"]["charts"]["stock_state"]["available"] is False
        response = client.post(
            "/api/v1/dashboard/analysis",
            json={
                "dataset_id": dataset_id,
                "mapping": {"stock": "RawQty", "costo": "UnitCost", "grupo": "RawFamily", "codigo": "ItemKey"},
            },
        )
        client.delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["mapping"]["stock"] == "RawQty"
    assert payload["categories"]["inventario"]["kpis"]["stock_total"] == 8
    assert payload["categories"]["finanzas"]["kpis"]["inventory_value"] == 50
    assert payload["categories"]["inventario"]["charts"]["inventory_by_group"]["data"][0] == {
        "label": "Family B",
        "value": 30.0,
    }


def test_dashboard_omits_empty_charts_for_sales_only_source_with_null_inventory() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "null-user", "email": "null@example.com"}
    client = TestClient(app)
    try:
        upload = client.post(
            "/api/v1/data/preview",
            files={"file": ("ventas.csv", b"M.12,M.11,M.1\n3,,8\n,2,\n", "text/csv")},
        )
        assert upload.status_code == 200
        dataset_id = upload.json()["dataset_id"]
        response = client.post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
        client.delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    categories = response.json()["categories"]
    assert categories["ventas"]["charts"]["historical_sales"]["available"] is True
    assert categories["inventario"]["charts"]["stock_state"]["available"] is False
    assert "stock_total" not in categories["inventario"]["kpis"]


def test_dashboard_cache_invalidates_after_data_editor_update() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "update-user", "email": "update@example.com"}
    client = TestClient(app)
    try:
        upload = client.post(
            "/api/v1/data/preview",
            files={"file": ("stock.csv", "SKU,Stock actual,Stock m\u00ednimo\nA,0,1\nB,5,1\n".encode("utf-8"), "text/csv")},
        )
        assert upload.status_code == 200
        dataset_id = upload.json()["dataset_id"]
        first = client.post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
        edit = client.post(
            f"/api/v1/data/editor/{dataset_id}/operations",
            json={
                "operation": "reemplazar_valores",
                "parameters": {"columnas": ["Stock actual"], "valor_anterior": "0", "valor_nuevo": "4"},
                "expected_version": 0,
            },
        )
        second = client.post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
        client.delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert first.status_code == 200
    assert edit.status_code == 200, edit.text
    assert second.status_code == 200, second.text
    assert first.json()["categories"]["resumen"]["kpis"]["rotura"] == 1
    assert second.json()["version"] == 1
    assert second.json()["categories"]["resumen"]["kpis"]["rotura"] == 0


def test_dashboard_analysis_does_not_expose_another_users_dataset() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "dataset-owner", "email": "owner@example.com"}
    owner_client = TestClient(app)
    upload = owner_client.post(
        "/api/v1/data/preview",
        files={"file": ("stock.csv", b"SKU,Stock actual\nA,4\n", "text/csv")},
    )
    assert upload.status_code == 200
    dataset_id = upload.json()["dataset_id"]
    app.dependency_overrides[get_current_user] = lambda: {"id": "other-user", "email": "other@example.com"}
    try:
        response = TestClient(app).post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
    finally:
        app.dependency_overrides[get_current_user] = lambda: {"id": "dataset-owner", "email": "owner@example.com"}
        owner_client.delete(f"/api/v1/data/{dataset_id}")
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 404


def test_dashboard_analysis_processes_an_excel_inventory_source() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "excel-user", "email": "excel@example.com"}
    client = TestClient(app)
    workbook = BytesIO()
    with pd.ExcelWriter(workbook, engine="openpyxl") as writer:
        pd.DataFrame({"SKU": ["X-1", "X-2"], "Stock actual": [4, 0], "Costo unitario": [3, 5]}).to_excel(
            writer, sheet_name="Inventario", index=False,
        )
    try:
        upload = client.post(
            "/api/v1/data/preview",
            files={"file": ("inventario.xlsx", workbook.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"sheet": "Inventario"},
        )
        assert upload.status_code == 200, upload.text
        dataset_id = upload.json()["dataset_id"]
        response = client.post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
        client.delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200, response.text
    assert response.json()["categories"]["inventario"]["kpis"]["skus"] == 2
    assert response.json()["categories"]["resumen"]["kpis"]["valor_inventario"] == 12


def test_dashboard_analysis_handles_twenty_thousand_rows_with_aggregated_response() -> None:
    owner_id = "large-dashboard-user"
    dataframe = pd.DataFrame({
        "SKU": [f"SKU-{index}" for index in range(20_000)],
        "Stock actual": range(20_000),
        "Costo unitario": [2] * 20_000,
        "Grupo": [f"Grupo-{index % 10}" for index in range(20_000)],
        "M.1": [index % 8 for index in range(20_000)],
    })
    dataset_id = create_data_session(owner_id, "large-stock.csv", dataframe)
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "large@example.com"}
    try:
        response = TestClient(app).post("/api/v1/dashboard/analysis", json={"dataset_id": dataset_id})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200, response.text
    assert response.json()["rows"] == 20_000
    assert response.json()["categories"]["inventario"]["charts"]["inventory_by_group"]["available"] is True
    assert len(response.content) < 100_000