from sqlalchemy import Column, ForeignKey, Integer, MetaData, String, Table, create_engine
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from backend.config import get_allowed_database_endpoints
from backend.main import app
from backend.security import get_current_user
from backend.services.related_tables import delete_connection, register_test_engine


def _sqlite_engine():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    items = Table(
        "items",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String, nullable=False),
    )
    movements = Table(
        "movements",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("item_id", ForeignKey("items.id"), nullable=False),
        Column("quantity", Integer, nullable=False),
    )
    large_values = Table(
        "large_values",
        metadata,
        Column("identifier", Integer, primary_key=True),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(items.insert(), [{"id": 1, "name": "Tornillo"}, {"id": 2, "name": "Tuerca"}])
        connection.execute(movements.insert(), [
            {"id": 1, "item_id": 1, "quantity": 4},
            {"id": 2, "item_id": 1, "quantity": 6},
        ])
        connection.execute(large_values.insert(), [{"identifier": 9_007_199_254_740_993}])
    return engine


def test_related_tables_requires_authentication() -> None:
    response = TestClient(app).get("/api/v1/related-tables/connections")

    assert response.status_code == 401


def test_related_catalog_pagination_join_and_manual_relation_are_user_scoped() -> None:
    engine = _sqlite_engine()
    connection_id = register_test_engine("related-owner", engine)
    app.dependency_overrides[get_current_user] = lambda: {"id": "related-owner", "email": "owner@example.com"}
    client = TestClient(app)
    try:
        catalog_response = client.get(f"/api/v1/related-tables/connections/{connection_id}/catalog")
        rows_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/tables/rows",
            json={"table": "items", "columns": ["name"], "page": 1, "page_size": 1},
        )
        invalid_columns_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/tables/rows",
            json={"table": "items", "columns": ["secret"], "page": 1, "page_size": 1},
        )
        assert catalog_response.status_code == 200
        catalog = catalog_response.json()
        relation = catalog["relations"][0]
        assert relation["tab_o"] == "movements"
        assert relation["tab_d"] == "items"

        # La unión parte de items y conserva las dos filas relacionadas (una a muchos).
        join_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/join-preview",
            json={
                "table": "items",
                "columns": ["id", "name"],
                "joins": [{"relation_id": relation["id"], "columns": ["quantity"]}],
            },
        )
        manual_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/manual-relations",
            json={
                "source_table": "movements",
                "source_columns": ["item_id"],
                "target_table": "items",
                "target_columns": ["id"],
                "name": "Relación duplicada",
            },
        )
        create_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/manual-relations",
            json={
                "source_table": "items",
                "source_columns": ["name"],
                "target_table": "movements",
                "target_columns": ["quantity"],
                "name": "Relación temporal de prueba",
            },
        )
        if create_response.status_code == 200:
            relation_id = create_response.json()["id"]
            delete_response = client.delete(
                f"/api/v1/related-tables/connections/{connection_id}/manual-relations/{relation_id}"
            )
        else:
            delete_response = None
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, "related-owner")

    assert rows_response.status_code == 200
    assert rows_response.json()["total_rows"] == 2
    assert len(rows_response.json()["records"]) == 1
    assert rows_response.json()["columns"] == ["name"]
    assert rows_response.json()["records"][0] == {"name": "Tornillo"}
    assert invalid_columns_response.status_code == 422
    assert join_response.status_code == 200
    assert join_response.json()["total_rows"] == 3
    assert [row["movements_quantity"] for row in join_response.json()["records"][:2]] == [4, 6]
    assert manual_response.status_code == 422
    assert create_response.status_code == 200
    assert delete_response is not None and delete_response.status_code == 204


def test_related_connection_session_cannot_be_read_by_another_user() -> None:
    connection_id = register_test_engine("related-owner", _sqlite_engine())
    app.dependency_overrides[get_current_user] = lambda: {"id": "other-user", "email": "other@example.com"}
    try:
        response = TestClient(app).get(f"/api/v1/related-tables/connections/{connection_id}/catalog")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, "related-owner")

    assert response.status_code == 404


def test_related_table_navigation_uses_exact_key_filters() -> None:
    connection_id = register_test_engine("navigate-owner", _sqlite_engine())
    app.dependency_overrides[get_current_user] = lambda: {"id": "navigate-owner", "email": "owner@example.com"}
    try:
        response = TestClient(app).post(
            f"/api/v1/related-tables/connections/{connection_id}/navigate",
            json={"table": "movements", "filters": {"item_id": 1}},
        )
        invalid_filter_response = TestClient(app).post(
            f"/api/v1/related-tables/connections/{connection_id}/navigate",
            json={"table": "movements", "filters": {"item_id": [1]}},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, "navigate-owner")

    assert response.status_code == 200
    assert len(response.json()["records"]) == 2
    assert {row["quantity"] for row in response.json()["records"]} == {4, 6}
    assert invalid_filter_response.status_code == 422


def test_large_sql_integer_is_serialized_without_javascript_precision_loss() -> None:
    connection_id = register_test_engine("large-id-owner", _sqlite_engine())
    app.dependency_overrides[get_current_user] = lambda: {"id": "large-id-owner", "email": "owner@example.com"}
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/tables/rows",
            json={"table": "large_values", "page": 1, "page_size": 10},
        )
        navigation_response = client.post(
            f"/api/v1/related-tables/connections/{connection_id}/navigate",
            json={"table": "large_values", "filters": {"identifier": "9007199254740993"}},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, "large-id-owner")

    assert response.status_code == 200
    assert response.json()["records"] == [{"identifier": "9007199254740993"}]
    assert navigation_response.status_code == 200
    assert navigation_response.json()["records"] == [{"identifier": "9007199254740993"}]


def test_database_endpoint_allowlist_is_case_insensitive_and_port_specific(monkeypatch) -> None:
    monkeypatch.setenv("AREX_DB_ENDPOINT_ALLOWLIST", "Db.Example.com:5432,localhost.:3306,[::1]:1521")

    assert get_allowed_database_endpoints() == {("db.example.com", 5432), ("localhost", 3306), ("::1", 1521)}


def test_connection_endpoint_rejects_non_allowlisted_host_before_connecting(monkeypatch) -> None:
    monkeypatch.setenv("AREX_DB_ENDPOINT_ALLOWLIST", "db.example.com:5432")
    app.dependency_overrides[get_current_user] = lambda: {"id": "connect-owner", "email": "owner@example.com"}
    try:
        response = TestClient(app).post(
            "/api/v1/related-tables/connections",
            json={
                "motor": "PostgreSQL",
                "host": "other.example.com",
                "port": 5432,
                "database": "inventory",
                "username": "readonly",
                "password": "not-stored",
                "extra": "",
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403
    assert "not-stored" not in response.text