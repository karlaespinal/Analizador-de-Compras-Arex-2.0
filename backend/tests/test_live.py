from datetime import date, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, Date, Integer, MetaData, String, Table, create_engine
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.related_tables import delete_connection, register_test_engine


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "live@example.com"}
    return TestClient(app)


def test_live_analyzes_uploaded_dataset_with_legacy_metrics_and_auto_mapping() -> None:
    owner_id = "live-upload-owner"
    dataframe = pd.DataFrame({
        "Fecha de venta": ["2025-01-01", "2025-01-02", "2025-02-01"],
        "SKU": ["A-1", "A-1", "B-2"],
        "Unidades vendidas": [2, 3, 5],
    })
    dataset_id = create_data_session(owner_id, "ventas.csv", dataframe)
    client = _client_for(owner_id)
    try:
        response = client.post(
            "/api/v1/live/analyze",
            json={"source_type": "dataset", "dataset_id": dataset_id},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200
    result = response.json()
    assert result["summary"]["filas_ventas"] == 3
    assert result["summary"]["unidades"] == 10
    assert result["fields"] == {
        "date": "Fecha de venta",
        "article": "SKU",
        "quantity": "Unidades vendidas",
    }
    assert result["source"] == "ventas.csv"
    assert result["more_rows_available"] is False
    assert result["purchase_zone"][0]["demanda_objetivo"] > 0


def test_live_dataset_isolated_by_authenticated_user() -> None:
    dataset_id = create_data_session(
        "live-dataset-owner",
        "ventas.csv",
        pd.DataFrame({"fecha": ["2025-01-01"], "sku": ["A"], "cantidad": [1]}),
    )
    client = _client_for("live-other-owner")
    try:
        response = client.post(
            "/api/v1/live/analyze",
            json={"source_type": "dataset", "dataset_id": dataset_id},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, "live-dataset-owner")

    assert response.status_code == 404


def test_live_sql_reads_only_recent_bounded_rows_from_owned_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    owner_id = "live-sql-owner"
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    sales = Table(
        "sales",
        metadata,
        Column("sale_date", Date, nullable=False),
        Column("sku", String, nullable=False),
        Column("units", Integer, nullable=False),
    )
    metadata.create_all(engine)
    start = date(2025, 1, 1)
    with engine.begin() as connection:
        connection.execute(sales.insert(), [
            {"sale_date": start + timedelta(days=index), "sku": f"SKU-{index}", "units": index + 1}
            for index in range(5)
        ])
    connection_id = register_test_engine(owner_id, engine)
    monkeypatch.setattr("backend.services.live.MAX_SQL_ANALYSIS_ROWS", 3)
    client = _client_for(owner_id)
    try:
        response = client.post(
            "/api/v1/live/analyze",
            json={
                "source_type": "sql",
                "connection_id": connection_id,
                "table": "sales",
                "date_column": "sale_date",
                "article_column": "sku",
                "quantity_column": "units",
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, owner_id)

    assert response.status_code == 200
    result = response.json()
    assert result["source_rows"] == 3
    assert result["more_rows_available"] is True
    assert result["summary"]["unidades"] == 12
    assert result["summary"]["ultima_venta"] == "2025-01-05"


def test_live_sql_rejects_columns_outside_the_selected_table() -> None:
    owner_id = "live-invalid-column-owner"
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    sales = Table(
        "sales",
        metadata,
        Column("sale_date", Date, nullable=False),
        Column("sku", String, nullable=False),
        Column("units", Integer, nullable=False),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(sales.insert(), [{"sale_date": date(2025, 1, 1), "sku": "A", "units": 1}])
    connection_id = register_test_engine(owner_id, engine)
    client = _client_for(owner_id)
    try:
        response = client.post(
            "/api/v1/live/analyze",
            json={
                "source_type": "sql",
                "connection_id": connection_id,
                "table": "sales",
                "date_column": "sale_date",
                "article_column": "sku",
                "quantity_column": "not_a_column",
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, owner_id)

    assert response.status_code == 422


def test_live_api_requires_authentication() -> None:
    response = TestClient(app).post(
        "/api/v1/live/analyze",
        json={"source_type": "dataset", "dataset_id": "some-dataset"},
    )

    assert response.status_code == 401