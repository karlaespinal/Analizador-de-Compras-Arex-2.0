from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pandas as pd
import pytest
from sqlalchemy import create_engine
from fastapi.testclient import TestClient

from backend import dataset_access
from backend.main import app
from backend.security import get_current_user
from backend.services import dashboard as dashboard_store
from backend.services import related_tables as connection_store
from backend.services import data_sessions as store
from backend.services.projected_settings import ProjectedSettingsError


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(store, "_sessions", OrderedDict())


def frame(size=1):
    return pd.DataFrame({"SKU": ["A"] * size, "Stock": [7] * size})


def test_inactivity_renewed_by_reads_not_listing(monkeypatch):
    now = 0
    monkeypatch.setattr(store, "monotonic", lambda: now)
    monkeypatch.setattr(store, "IDLE_SECONDS", 60)
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 2)
    stale = store.create_data_session("me", "old.csv", frame())
    active = store.create_data_session("me", "active.csv", frame())
    now = 59
    assert len(store.list_data_sessions("me")) == 2
    store.get_data_session(active, "me")
    now = 60
    store.create_data_session("me", "next.csv", frame())
    with pytest.raises(store.DataSessionError, match="caducó"):
        store.get_data_session(stale, "me")
    now = 119
    with pytest.raises(store.DataSessionError):
        store.get_data_session(active, "me")
    now = 120
    assert store.purge_expired_sessions() == 1
    assert not store._sessions


def test_count_and_memory_limits_credit_previous_only(monkeypatch):
    data = frame()
    size = int(data.memory_usage(index=True, deep=True).sum())
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 1)
    monkeypatch.setattr(store, "MAX_ACTIVE_DATASETS", 2)
    monkeypatch.setattr(store, "MAX_CACHE_MEMORY_BYTES", 2 * size)
    old = store.create_data_session("me", "old.csv", data)
    other = store.create_data_session("other", "two.csv", data.copy())
    extra = store.create_data_session("me", "extra.csv", data)
    assert old not in store._sessions
    third = store.create_data_session("third", "three.csv", data)
    assert other not in store._sessions
    with pytest.raises(store.DataSessionError, match="No hay espacio"):
        store.create_data_session("me", "large.csv", frame(100), replace_dataset_id=extra)
    assert store.get_data_session(extra, "me").filename == "extra.csv"
    new = store.create_data_session("me", "new.csv", data, replace_dataset_id=extra)
    assert new != extra and extra not in store._sessions
    assert len(store._sessions) == 2
    assert third in store._sessions


def test_parallel_replacements_commit_once():
    old = store.create_data_session("me", "old.csv", frame())

    def replace(index):
        try:
            return store.create_data_session("me", str(index), frame(), replace_dataset_id=old)
        except store.DataSessionError as exc:
            assert exc.status_code == 404
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(replace, range(4)))
    assert ids.count(None) == 3
    assert list(store._sessions) == [key for key in ids if key]


def test_capacity_pressure_evicts_least_recently_used_idle_source(monkeypatch):
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 2)
    monkeypatch.setattr(store, "MAX_ACTIVE_DATASETS", 3)
    oldest = store.create_data_session("me", "oldest.csv", frame())
    recently_used = store.create_data_session("me", "recent.csv", frame())
    store.get_data_session(oldest, "me")

    newest = store.create_data_session("me", "newest.csv", frame())

    assert oldest in store._sessions
    assert recently_used not in store._sessions
    assert newest in store._sessions


def test_consecutive_20k_source_loads_are_bounded_across_multiple_users(monkeypatch):
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 4)
    monkeypatch.setattr(store, "MAX_ACTIVE_DATASETS", 24)
    dataframe = pd.DataFrame({f"Column {index}": ["A"] * 20_000 for index in range(32)})

    loaded = [
        store.create_data_session("load-user", f"load-{index}.xlsx", dataframe.copy(deep=True))
        for index in range(6)
    ]
    other_user = [
        store.create_data_session("other-user", f"other-{index}.xlsx", dataframe.copy(deep=True))
        for index in range(2)
    ]

    assert all(dataset_id not in store._sessions for dataset_id in loaded[:2])
    assert all(dataset_id in store._sessions for dataset_id in loaded[2:] + other_user)
    usage = store.data_session_usage("load-user")
    assert usage["user_source_count"] == 4
    assert usage["user_memory_bytes"] > 0


def test_company_memory_limit_is_shared_across_users_and_scoped_in_metrics(monkeypatch):
    size = int(frame().memory_usage(index=True, deep=True).sum())
    monkeypatch.setattr(store, "MAX_COMPANY_MEMORY_BYTES", size)
    monkeypatch.setattr(store, "MAX_USER_MEMORY_BYTES", 10 * size)
    monkeypatch.setattr(store, "MAX_CACHE_MEMORY_BYTES", 10 * size)
    first = store.create_data_session("first", "team-a.csv", frame(), "team-a")
    other_company = store.create_data_session("second", "team-b.csv", frame(), "team-b")

    replacement = store.create_data_session("second", "team-a-new.csv", frame(), "team-a")

    assert first not in store._sessions
    assert other_company in store._sessions
    assert replacement in store._sessions
    with store.dataset_scope(lambda _owner: "team-a"):
        usage = store.data_session_usage("second")
    assert usage["source_count"] == 1
    assert usage["user_source_count"] == 2
    assert usage["company_memory_bytes"] == size


def test_active_source_cannot_be_evicted_and_delete_waits_for_last_operation(monkeypatch):
    from threading import Event

    monkeypatch.setattr(store, "MAX_ACTIVE_DATASETS", 1)
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 1)
    dataset_id = store.create_data_session("me", "active.csv", frame())
    entered = Event()
    release = Event()

    def operation():
        with store.access_data_session(dataset_id, "me"):
            entered.set()
            assert release.wait(5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        active = pool.submit(operation)
        assert entered.wait(5)
        assert store.delete_data_session(dataset_id, "me")
        assert dataset_id in store._sessions
        assert store.list_data_sessions("me") == []
        with pytest.raises(store.DataSessionError, match="operaciones activas"):
            store.create_data_session("other", "next.csv", frame())
        release.set()
        active.result(timeout=5)

    assert dataset_id not in store._sessions
    replacement = store.create_data_session("other", "next.csv", frame())
    assert replacement in store._sessions


def test_stream_pin_blocks_updates_and_defers_deletion():
    dataset_id = store.create_data_session("me", "stream.csv", frame())
    session = store._sessions[dataset_id]

    with store.pin_data_session(dataset_id, "me"):
        with pytest.raises(store.DataSessionError, match="se está exportando"):
            store.update_data_session_frames(session, frame(2), None, None)
        assert store.delete_data_session(dataset_id, "me")
        assert dataset_id in store._sessions

    assert dataset_id not in store._sessions


def test_expiration_sweep_skips_a_source_in_active_use(monkeypatch):
    now = 0
    monkeypatch.setattr(store, "monotonic", lambda: now)
    monkeypatch.setattr(store, "IDLE_SECONDS", 60)
    dataset_id = store.create_data_session("me", "active.csv", frame())

    with store.access_data_session(dataset_id, "me"):
        now = 120
        assert store.purge_expired_sessions() == 0
        assert dataset_id in store._sessions

    assert store.purge_expired_sessions() == 0
    assert dataset_id in store._sessions


def test_excel_replacement_and_isolation(monkeypatch):
    user = {"id": "first"}
    memberships = {"first": {"a", "b"}, "second": {"a"}}

    def verify(current, company):
        if company not in memberships[current["id"]]:
            raise ProjectedSettingsError("Acceso denegado", 403)

    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(dataset_access, "verify_projected_company", verify)
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 1)
    book = BytesIO()
    frame().to_excel(book, index=False)
    with TestClient(app) as client:
        def upload(company, replace=None, bad=False):
            fields = {"company_id": company}
            if replace:
                fields["replace_dataset_id"] = replace
            return client.post("/api/v1/data/preview", headers={"X-AREX-Company": company},
                               files={"file": ("stock.xlsx", b"bad" if bad else book.getvalue())}, data=fields)

        original = upload("a").json()["dataset_id"]
        path = f"/api/v1/data/metadata/{original}"
        assert upload("a", original, bad=True).status_code == 422
        assert client.get(path).status_code == 404
        for owner, company in [("first", "b"), ("second", "a")]:
            user["id"] = owner
            headers = {"X-AREX-Company": company}
            assert client.get(path, headers=headers).status_code == 404
            assert client.get("/api/v1/data/sources", headers=headers).json()["sources"] == []
            assert client.post("/api/v1/dashboard/analysis", headers=headers,
                               json={"dataset_id": original}).status_code == 404
            assert client.post("/api/v1/data/export", headers=headers,
                               json={"dataset_id": original}).status_code == 404
            assert upload(company, original).status_code == 404
            assert client.delete(f"/api/v1/data/{original}", headers=headers).status_code == 204
        user["id"] = "first"
        headers = {"X-AREX-Company": "a"}
        assert client.get(path, headers=headers).status_code == 200
        memberships["first"].remove("a")
        assert client.get(path, headers=headers).status_code == 403
        assert upload("a", original).status_code == 403
        memberships["first"].add("a")
        new = upload("a", original).json()["dataset_id"]
        assert new != original
        assert client.get(path, headers=headers).status_code == 404
        sources = client.get("/api/v1/data/sources", headers=headers).json()["sources"]
        assert [s["dataset_id"] for s in sources] == [new]
        assert client.delete(f"/api/v1/data/{new}", headers=headers).status_code == 204
        assert not store._sessions


def test_logout_endpoint_releases_only_the_authenticated_users_sources(monkeypatch):
    user = {"id": "logout-user"}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    own = [
        store.create_data_session("logout-user", "personal.csv", frame()),
        store.create_data_session("logout-user", "company.csv", frame(), "company-a"),
    ]
    other = store.create_data_session("other-user", "other.csv", frame())
    connection_id = connection_store.register_test_engine("logout-user", create_engine("sqlite://"))
    dashboard_key = ("logout-user", "dataset", 0)
    dashboard_store._analysis_cache[dashboard_key] = {"status": "ok"}

    with TestClient(app) as client:
        response = client.delete("/api/v1/data/sources")

    assert response.status_code == 204
    assert all(dataset_id not in store._sessions for dataset_id in own)
    assert other in store._sessions
    assert connection_id not in connection_store._connections
    assert dashboard_key not in dashboard_store._analysis_cache


def test_logout_defers_sql_engine_disposal_until_active_query_finishes():
    connection_id = connection_store.register_test_engine("sql-user", create_engine("sqlite://"))

    with connection_store.access_connection(connection_id, "sql-user") as connection:
        assert connection_store.delete_owner_connections("sql-user") == 1
        assert connection.pending_delete
        with pytest.raises(connection_store.RelatedConnectionError):
            with connection_store.access_connection(connection_id, "sql-user"):
                pass

    assert connection_id not in connection_store._connections


def test_import_retry_after_replacement_and_scoped_delete(monkeypatch):
    from uuid import uuid4

    user = {"id": "me"}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    monkeypatch.setattr(dataset_access, "verify_projected_company", lambda *_: None)
    old = store.create_data_session("me", "old.csv", frame(), "a")
    fields = {"company_id": "a", "replace_dataset_id": old, "import_id": str(uuid4())}
    headers = {"X-AREX-Company": "a", "Prefer": "return=representation"}
    with TestClient(app) as client:
        def upload(value=1):
            return client.post("/api/v1/data/preview", headers=headers, data=fields,
                               files={"file": ("data.csv", f"SKU,Qty\na,{value}\n".encode())})

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(upload, [1, 1]))
        assert first.status_code == second.status_code == 200
        key = first.json()["dataset_id"]
        assert second.json()["dataset_id"] == upload().json()["dataset_id"] == key
        assert upload(2).status_code == 409
        assert list(store._sessions) == [key]
        path = "/api/v1/data/" + key
        assert client.delete(path, headers={**headers, "X-AREX-Company": "b"}).json() == {"status": "absent"}
        user["id"] = "other"
        assert client.delete(path, headers=headers).json() == {"status": "absent"}
        user["id"] = "me"
        with store.pin_data_session(key, "me", company_id="a"):
            for _ in range(2):
                response = client.delete(path, headers=headers)
                assert response.status_code == 202 and response.json()["status"] == "pending"
            assert client.get("/api/v1/data/metadata/" + key, headers=headers).status_code == 404
            usage = client.get("/api/v1/data/sources", headers=headers).json()["metrics"]
            assert usage["pending_source_count"] == 1
            assert usage["pending_memory_bytes"] == usage["user_memory_bytes"] > 0
        assert not store._sessions
        assert client.delete(path, headers=headers).json() == {"status": "absent"}


def test_failed_session_construction_preserves_eviction_candidates(monkeypatch):
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 1)
    first = store.create_data_session("me", "old.csv", frame())

    def fail(**kwargs):
        raise MemoryError()

    monkeypatch.setattr(store, "DataSession", fail)
    with pytest.raises(MemoryError):
        store.create_data_session("me", "new.csv", frame())
    assert list(store._sessions) == [first]


def test_logout_during_parsing_cancels_only_owned_uploads():
    with store.track_upload("me", "a", "request"):
        with store.dataset_scope(lambda _: "a"):
            assert store.source_snapshot("me")["processing"] == ["request"]
            assert store.source_snapshot("other")["processing"] == []
        store.delete_owner_data_sessions("other")
        with store.track_upload("other", None, "second"):
            store.delete_owner_data_sessions("me")
            other = store.create_data_session("other", "ok.csv", frame())
        with pytest.raises(store.DataSessionError, match="cerró"):
            store.create_data_session("me", "late.csv", frame(), "a")
    assert not store._uploads
    assert list(store._sessions) == [other]


def test_export_disconnect_before_first_chunk_releases_pending_source():
    import asyncio

    from backend.api.routes.data import export_data
    from backend.schemas.data_lineal import DataExportRequest

    key = store.create_data_session("me", "data.csv", frame())
    response = export_data(DataExportRequest(dataset_id=key), company_id=None, current_user={"id": "me"})
    assert store.request_data_deletion(key, "me") == "pending"

    async def disconnect(message):
        raise RuntimeError("disconnected")

    with pytest.raises(RuntimeError, match="disconnected"):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, disconnect))
    assert not store._sessions
