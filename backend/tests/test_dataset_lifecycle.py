from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import dataset_access
from backend.main import app
from backend.security import get_current_user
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
    store.create_data_session("other", "two.csv", data.copy())
    with pytest.raises(store.DataSessionError, match="Tu cuenta"):
        store.create_data_session("me", "extra.csv", data)
    with pytest.raises(store.DataSessionError, match="límite compartido"):
        store.create_data_session("third", "three.csv", data)
    with pytest.raises(store.DataSessionError, match="No hay espacio"):
        store.create_data_session("me", "large.csv", frame(4), replace_dataset_id=old)
    assert store.get_data_session(old, "me").filename == "old.csv"
    new = store.create_data_session("me", "new.csv", data, replace_dataset_id=old)
    assert new != old and old not in store._sessions
    assert len(store._sessions) == 2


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
