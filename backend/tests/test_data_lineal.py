from fastapi.testclient import TestClient
import pandas as pd
import pytest

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import (
    DataSessionError,
    MAX_USER_DATASETS,
    create_data_session,
    delete_data_session,
    get_data_session,
)


CSV_CONTENT = (
    "SKU,Producto,Stock\n"
    "A-1,Widget uno,8\n"
    "A-2,Widget dos,7\n"
    "A-3,Widget tres,6\n"
    "A-4,Widget cuatro,5\n"
    "A-5,Otro producto,4\n"
).encode()


def _upload_dataset() -> str:
    response = TestClient(app).post(
        "/api/v1/data/preview",
        files={"file": ("inventario.csv", CSV_CONTENT, "text/csv")},
    )
    assert response.status_code == 200
    return response.json()["dataset_id"]


def test_data_query_searches_all_rows_and_paginates() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        dataset_id = _upload_dataset()
        response = TestClient(app).post(
            "/api/v1/data/query",
            json={"dataset_id": dataset_id, "search": "widget", "page": 2, "page_size": 2},
        )
        delete_response = TestClient(app).delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_rows"] == 4
    assert payload["page"] == 2
    assert payload["page_size"] == 2
    assert [row["SKU"] for row in payload["records"]] == ["A-3", "A-4"]
    assert delete_response.status_code == 204


def test_data_query_and_export_are_scoped_to_the_uploading_user() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "owner-1", "email": "owner@example.com"}
    try:
        dataset_id = _upload_dataset()
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    app.dependency_overrides[get_current_user] = lambda: {"id": "other-user", "email": "other@example.com"}
    try:
        client = TestClient(app)
        query_response = client.post(
            "/api/v1/data/query",
            json={"dataset_id": dataset_id, "search": "widget", "page": 1, "page_size": 25},
        )
        export_response = client.post(
            "/api/v1/data/export",
            json={"dataset_id": dataset_id, "search": "widget"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert query_response.status_code == 404
    assert export_response.status_code == 404

    app.dependency_overrides[get_current_user] = lambda: {"id": "owner-1", "email": "owner@example.com"}
    try:
        delete_response = TestClient(app).delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert delete_response.status_code == 204


def test_data_export_includes_all_matching_rows_not_only_the_current_page() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    try:
        dataset_id = _upload_dataset()
        response = TestClient(app).post(
            "/api/v1/data/export",
            json={"dataset_id": dataset_id, "search": "widget"},
        )
        delete_response = TestClient(app).delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    exported = response.content.decode("utf-8-sig")
    assert "A-1" in exported and "A-4" in exported
    assert "A-5" not in exported
    assert exported.count("\n") == 5
    assert delete_response.status_code == 204


def test_data_export_streams_large_sources_without_repeating_the_header() -> None:
    app.dependency_overrides[get_current_user] = lambda: {"id": "user-1", "email": "user@example.com"}
    dataset_id = create_data_session(
        "user-1",
        "large.csv",
        pd.DataFrame({"SKU": [f"A-{index}" for index in range(5_002)]}),
    )
    try:
        response = TestClient(app).post(
            "/api/v1/data/export",
            json={"dataset_id": dataset_id, "search": ""},
        )
        delete_response = TestClient(app).delete(f"/api/v1/data/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    lines = response.content.decode("utf-8-sig").splitlines()
    assert response.status_code == 200
    assert len(lines) == 5_003
    assert lines.count("SKU") == 1
    assert delete_response.status_code == 204


def test_dataset_remains_available_until_explicit_cleanup() -> None:
    dataset_id = create_data_session("persistent-user", "source.csv", pd.DataFrame({"SKU": ["A-1"]}))
    try:
        assert get_data_session(dataset_id, "persistent-user").dataframe["SKU"].tolist() == ["A-1"]
    finally:
        assert delete_data_session(dataset_id, "persistent-user")

    with pytest.raises(DataSessionError):
        get_data_session(dataset_id, "persistent-user")


def test_temporary_dataset_count_is_limited_per_user() -> None:
    dataset_ids = [
        create_data_session("capacity-user", f"{index}.csv", pd.DataFrame({"SKU": [str(index)]}))
        for index in range(MAX_USER_DATASETS)
    ]
    overflow_id = None
    try:
        overflow_id = create_data_session(
            "capacity-user", "overflow.csv", pd.DataFrame({"SKU": ["overflow"]}),
        )
        with pytest.raises(DataSessionError):
            get_data_session(dataset_ids[0], "capacity-user")
        assert get_data_session(overflow_id, "capacity-user").filename == "overflow.csv"
    finally:
        for dataset_id in dataset_ids + ([overflow_id] if overflow_id else []):
            delete_data_session(dataset_id, "capacity-user")


