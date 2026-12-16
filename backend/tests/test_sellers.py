from __future__ import annotations

import pandas as pd
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.related_tables import delete_connection, register_test_engine


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "sellers@example.com"}
    return TestClient(app)


def _commercial_data() -> pd.DataFrame:
    return pd.DataFrame({
        "Vendedor": ["Ana", "Luis", "Ana"],
        "Fecha": ["2025-12-03", "2026-01-02", "2026-01-12"],
        "Neto": [20, 15, 45],
        "Cantidad": [2, 1, 3],
        "Factura": ["F-1", "F-2", "F-3"],
        "Cliente": ["C-1", "C-2", "C-3"],
    })


def test_sellers_mapping_endpoint_suggests_real_legacy_fields() -> None:
    client = _client_for("sellers-map-owner")
    try:
        response = client.post("/api/v1/sellers/mapping", json={
            "block": "comercial",
            "columns": ["vendedor_nombre", "fecha_factura", "total_venta", "sku"],
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["mapping"]["vendedor"] == "vendedor_nombre"
    assert payload["mapping"]["fecha_venta"] == "fecha_factura"
    assert payload["mapping"]["importe_venta"] == "total_venta"
    assert payload["fields"][0]["key"] == "vendedor"


def test_commercial_analysis_matches_legacy_monthly_metrics_and_ranking() -> None:
    owner_id = "sellers-commercial-owner"
    dataframe = _commercial_data()
    dataset_id = create_data_session(owner_id, "ventas.csv", dataframe)
    client = _client_for(owner_id)
    try:
        response = client.post("/api/v1/sellers/analyze", json={
            "block": "comercial",
            "source_type": "dataset",
            "dataset_id": dataset_id,
            "mapping": {
                "vendedor": "Vendedor",
                "fecha_venta": "Fecha",
                "importe_venta": "Neto",
                "cantidad": "Cantidad",
                "operacion": "Factura",
                "cliente": "Cliente",
            },
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["rows"] == 3
    assert payload["commercial"]["metrics"] == {
        "units_total": 6,
        "units_average": 3,
        "units_coverage": 2,
        "sales_total": 80,
        "sales_average": 40,
        "sales_coverage": 2,
    }
    assert payload["commercial"]["monthly"][-1] == {
        "month": "M.1", "units": 4, "net_sales": 60,
    }
    assert payload["commercial"]["ranking"][:2] == [
        {"Vendedor": "Ana", "Ventas netas": 65, "Unidades": 5},
        {"Vendedor": "Luis", "Ventas netas": 15, "Unidades": 1},
    ]
    assert payload["validation"]["faltantes_obligatorios"] == []


def test_supplier_analysis_returns_only_real_purchase_aggregates() -> None:
    owner_id = "sellers-supplier-owner"
    dataframe = pd.DataFrame({
        "Proveedor": ["Acme", "Acme", "Beta"],
        "Fecha": ["2026-01-03", "2026-01-04", "2026-01-05"],
        "Importe": [10, 4, 6],
        "Unidades": [2, 1, 2],
    })
    dataset_id = create_data_session(owner_id, "compras.csv", dataframe)
    client = _client_for(owner_id)
    try:
        response = client.post("/api/v1/sellers/analyze", json={
            "block": "proveedores",
            "source_type": "dataset",
            "dataset_id": dataset_id,
            "mapping": {
                "proveedor": "Proveedor",
                "fecha_compra": "Fecha",
                "importe_compra": "Importe",
                "cantidad": "Unidades",
            },
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200
    payload = response.json()
    assert payload["suppliers"]["metrics"] == {
        "purchases_total": 20,
        "units_total": 5,
        "active_suppliers": 2,
    }
    assert payload["suppliers"]["ranking"][0] == {
        "Proveedor": "Acme", "Compras": 14, "Unidades": 3,
    }


def test_sql_source_is_limited_and_isolated_to_connection_owner(monkeypatch) -> None:
    owner_id = "sellers-sql-owner"
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    sales = Table(
        "sales",
        metadata,
        Column("seller", String),
        Column("sale_date", String),
        Column("amount", Integer),
        Column("quantity", Integer),
        Column("private_note", String),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(sales.insert(), [
            {"seller": "Ana", "sale_date": "2026-01-01", "amount": 10, "quantity": 1, "private_note": "hidden"},
            {"seller": "Luis", "sale_date": "2026-01-02", "amount": 20, "quantity": 2, "private_note": "hidden"},
            {"seller": "Ana", "sale_date": "2026-01-03", "amount": 30, "quantity": 3, "private_note": "hidden"},
        ])
    connection_id = register_test_engine(owner_id, engine)
    monkeypatch.setattr("backend.services.sellers.MAX_SQL_ANALYSIS_ROWS", 2)
    client = _client_for(owner_id)
    try:
        response = client.post("/api/v1/sellers/analyze", json={
            "block": "comercial",
            "source_type": "sql",
            "connection_id": connection_id,
            "table": "sales",
            "mapping": {
                "vendedor": "seller",
                "fecha_venta": "sale_date",
                "importe_venta": "amount",
                "cantidad": "quantity",
            },
        })
        assert response.status_code == 200
        payload = response.json()
        assert payload["rows"] == 2
        assert payload["more_rows_available"] is True
        assert "private_note" not in payload["columns"]

        other_client = _client_for("sellers-other-owner")
        denied = other_client.post("/api/v1/sellers/analyze", json={
            "block": "comercial",
            "source_type": "sql",
            "connection_id": connection_id,
            "table": "sales",
            "mapping": {"vendedor": "seller", "fecha_venta": "sale_date", "importe_venta": "amount"},
        })
        assert denied.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, owner_id)


def test_analysis_rejects_columns_outside_the_selected_dataset() -> None:
    owner_id = "sellers-invalid-owner"
    dataset_id = create_data_session(owner_id, "ventas.csv", _commercial_data())
    client = _client_for(owner_id)
    try:
        response = client.post("/api/v1/sellers/analyze", json={
            "block": "comercial",
            "source_type": "dataset",
            "dataset_id": dataset_id,
            "mapping": {
                "vendedor": "Vendedor",
                "fecha_venta": "Fecha",
                "importe_venta": "secret_column",
            },
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 422
