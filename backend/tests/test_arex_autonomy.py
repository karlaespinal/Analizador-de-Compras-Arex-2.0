"""Autorización persistente de planificación F6, con cliente y RLS simulados."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.api.routes import arex
from backend.main import app
from backend.security import get_current_user
from backend.services.arex_agent import autonomy


class PreferenceStore:
    def __init__(self):
        self.memberships = set()
        self.rows = {}
        self.tokens = {}

    def client(self):
        return StoreClient(self)


class StoreQuery:
    def __init__(self, client):
        self.client = client
        self.filters = {}
        self.payload = None

    def select(self, _columns):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def limit(self, _limit):
        return self

    def upsert(self, payload, on_conflict=None):
        self.payload = payload
        self.on_conflict = on_conflict
        return self

    def execute(self):
        actor = self.client.store.tokens[self.client.token]
        user_id = self.filters.get("usuario_id", actor)
        company_id = self.filters.get("empresa_id")
        if self.payload is not None:
            assert self.payload["usuario_id"] == actor
            assert self.payload["empresa_id"] in {
                company for user, company in self.client.store.memberships if user == actor
            }
            assert self.on_conflict == "usuario_id,empresa_id"
            self.client.store.rows[(actor, self.payload["empresa_id"])] = deepcopy(self.payload["preferencias"])
            return SimpleNamespace(data=[])
        if user_id != actor or company_id not in {
            company for user, company in self.client.store.memberships if user == actor
        }:
            return SimpleNamespace(data=[])
        preferences = self.client.store.rows.get((actor, company_id))
        return SimpleNamespace(data=[{"preferencias": deepcopy(preferences)}] if preferences is not None else [])


class StoreClient:
    def __init__(self, store):
        self.store = store
        self.token = None
        self.postgrest = SimpleNamespace(auth=self._auth)

    def _auth(self, token):
        self.token = token

    def rpc(self, _name, args):
        actor = self.store.tokens[self.token]
        return SimpleNamespace(execute=lambda: SimpleNamespace(
            data=(actor, args["p_empresa_id"]) in self.store.memberships,
        ))

    def table(self, _name):
        return StoreQuery(self)


@pytest.fixture
def store(monkeypatch):
    value = PreferenceStore()
    monkeypatch.setattr(autonomy, "get_supabase_credentials", lambda: ("https://local.invalid", "anon-test"))
    monkeypatch.setattr(autonomy, "create_client", lambda *_: value.client())
    return value


def actor(store, user_id=None):
    user_id = user_id or str(uuid4())
    token = "token-" + user_id
    store.tokens[token] = user_id
    return {"id": user_id, "access_token": token}


def test_authorization_is_persisted_scoped_and_invalidated_by_provider_or_model(store):
    user = actor(store)
    company = str(uuid4())
    other_company = str(uuid4())
    other_user = actor(store)
    store.memberships.update({(user["id"], company), (user["id"], other_company),
                              (other_user["id"], company)})
    store.rows[(user["id"], company)] = {"arex_projected": {"default_config": {"hist": 12}}}

    granted = autonomy.update_authorization(
        user, company, enabled=True, explicit_consent=True, consent_version=autonomy.CONSENT_VERSION,
        provider="openai", model="test-model", personal_key=True,
    )
    assert granted["status"] == "authorized" and granted["authorized"]
    record = store.rows[(user["id"], company)]
    assert record["arex_projected"] == {"default_config": {"hist": 12}}
    assert record[autonomy.PREFERENCE_KEY]["granted_at"]
    assert "api_key" not in record[autonomy.PREFERENCE_KEY]
    assert record[autonomy.PREFERENCE_KEY]["excluded_categories"] == autonomy.EXCLUDED_CATEGORIES

    assert autonomy.read_authorization(user, company, "openai", "test-model", True)["authorized"]
    assert not autonomy.read_authorization(user, other_company, "openai", "test-model", True)["authorized"]
    assert not autonomy.read_authorization(other_user, company, "openai", "test-model", True)["authorized"]
    assert autonomy.read_authorization(user, company, "gemini", "different-model", True)["status"] == "renew_consent"

    revoked = autonomy.update_authorization(
        user, company, enabled=False, explicit_consent=False, consent_version=autonomy.CONSENT_VERSION,
        provider="openai", model="test-model", personal_key=True,
    )
    assert revoked["status"] == "revoked" and not revoked["authorized"]
    assert revoked["revoked_at"]
    assert not autonomy.read_authorization(user, company, "openai", "test-model", True)["authorized"]


@pytest.mark.parametrize(("explicit", "personal_key"), [(False, True), (True, False)])
def test_authorization_requires_explicit_acceptance_and_personal_key(store, explicit, personal_key):
    user = actor(store)
    company = str(uuid4())
    store.memberships.add((user["id"], company))

    with pytest.raises(autonomy.AutonomyError) as error:
        autonomy.update_authorization(
            user, company, enabled=True, explicit_consent=explicit, consent_version=autonomy.CONSENT_VERSION,
            provider="openai", model="test-model", personal_key=personal_key,
        )

    assert error.value.status_code in {409, 422}
    assert (user["id"], company) not in store.rows


def test_authorization_routes_grant_persist_read_and_revoke(store, monkeypatch):
    user = actor(store)
    company = str(uuid4())
    store.memberships.add((user["id"], company))
    monkeypatch.setenv("AREX_F6_LOCAL", "1")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    connection = SimpleNamespace(key="sk-user-only", model="test-model")
    settings = SimpleNamespace(
        preferences=SimpleNamespace(provider="openai"),
        connections={"openai": connection}, personal={"openai"},
    )
    monkeypatch.setattr(arex, "_settings", lambda _user: settings)

    with TestClient(app) as client:
        rejected = client.put("/api/v1/arex/configuration/autonomy", json={
            "company_id": company, "enabled": True, "explicit_consent": False,
            "consent_version": autonomy.CONSENT_VERSION,
        })
        assert rejected.status_code == 422

        granted = client.put("/api/v1/arex/configuration/autonomy", json={
            "company_id": company, "enabled": True, "explicit_consent": True,
            "consent_version": autonomy.CONSENT_VERSION,
        })
        assert granted.status_code == 200 and granted.json()["authorized"]
        assert "sk-user-only" not in granted.text

        readback = client.get("/api/v1/arex/configuration/autonomy", params={"company_id": company})
        assert readback.status_code == 200 and readback.json()["status"] == "authorized"

        revoked = client.put("/api/v1/arex/configuration/autonomy", json={
            "company_id": company, "enabled": False, "explicit_consent": False,
            "consent_version": autonomy.CONSENT_VERSION,
        })
        assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"


def test_authorization_route_is_gated_to_local_f6_and_reports_personal_key_requirement(store, monkeypatch):
    user = actor(store)
    company = str(uuid4())
    store.memberships.add((user["id"], company))
    monkeypatch.delenv("AREX_F6_LOCAL", raising=False)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    connection = SimpleNamespace(key="", model="test-model")
    settings = SimpleNamespace(
        preferences=SimpleNamespace(provider="openai"), connections={"openai": connection}, personal=set(),
    )
    monkeypatch.setattr(arex, "_settings", lambda _user: settings)

    with TestClient(app) as client:
        gated = client.put("/api/v1/arex/configuration/autonomy", json={
            "company_id": company, "enabled": True, "explicit_consent": True,
            "consent_version": autonomy.CONSENT_VERSION,
        })
        assert gated.status_code == 503
        monkeypatch.setenv("AREX_F6_LOCAL", "1")
        no_key = client.put("/api/v1/arex/configuration/autonomy", json={
            "company_id": company, "enabled": True, "explicit_consent": True,
            "consent_version": autonomy.CONSENT_VERSION,
        })
        assert no_key.status_code == 409