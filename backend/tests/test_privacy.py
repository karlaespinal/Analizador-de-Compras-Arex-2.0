"""Regresión del límite entre la sesión autenticada y los módulos empresariales."""
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.security import get_authenticated_user
from backend.services import privacy

BASE = "/api/v1/privacy/"
BODY = {"accepted": True, "policy_version": "1.0"}
WHEN = "2026-12-22T15:00:00+00:00"


@pytest.fixture
def gate(monkeypatch):
    app = create_app()
    identity = {"id": "alice", "access_token": "alice"}
    app.dependency_overrides[get_authenticated_user] = lambda: identity
    records = {}

    def serve(request):
        user = request.headers["authorization"].split()[1]
        if user == "offline":
            raise httpx.ConnectError("private error")
        if user == "invalid":
            return httpx.Response(200, json=[{"user_id": "alice", "accepted_at": WHEN, "policy_version": "1.0"}])
        if request.method == "POST":
            assert request.url.path == "/rest/v1/rpc/accept_arex_privacy"
            assert request.content == b'{"p_version":"1.0"}'
            records.setdefault(user, {"user_id": user, "policy_version": "1.0", "accepted_at": WHEN})
        else:
            assert request.url.params["user_id"] == "eq." + user
        return httpx.Response(200, json=[records[user]] if user in records else [])

    monkeypatch.setattr(privacy, "get_supabase_credentials", lambda: ("https://example.invalid", "public"))
    with httpx.Client(transport=httpx.MockTransport(serve)) as transport, TestClient(app) as client:
        monkeypatch.setattr(privacy, "_transport", lambda: transport)
        yield client, identity, records


def test_auth_required():
    with TestClient(create_app()) as client:
        assert client.get(BASE + "status").status_code == 401
        assert client.post(BASE + "accept", json=BODY).status_code == 401


def test_access_and_repeat(gate):
    client, user, records = gate
    assert client.get(BASE + "status").json()["accepted"] is False
    assert client.get("/api/v1/health").status_code == 200
    for path in ("companies/context", "preferences/appearance", "data/sources", "consolidation/projects"):
        assert client.get("/api/v1/" + path).status_code == 403
    assert client.post("/api/v1/dashboard/analysis", json={}).status_code == 403
    first = client.post(BASE + "accept", json=BODY)
    assert first.status_code == 200 and first.json()["accepted"]
    assert "no-store" in first.headers["cache-control"]
    assert first.json() == client.post(BASE + "accept", json=BODY).json()
    assert first.json() == client.get(BASE + "status").json()
    assert client.get("/api/v1/data/sources").status_code == 200
    user.update(id="bob", access_token="bob")
    assert client.get(BASE + "status").json()["accepted"] is False
    assert client.get("/api/v1/data/sources").status_code == 403
    assert list(records) == ["alice"]


@pytest.mark.parametrize("change", [{"accepted": False}, {"accepted": 1}, {"user_id": "bob"},
                                    {"accepted_at": WHEN}, {"policy_version": "2.0"}])
def test_explicit_consent_only(gate, change):
    client, _, records = gate
    response = client.post(BASE + "accept", json={**BODY, **change})
    assert response.status_code == (409 if "policy_version" in change else 422)
    assert not records


@pytest.mark.parametrize("name", ["invalid", "offline"])
def test_fail_closed(gate, name):
    client, identity, _ = gate
    identity.update(id=name, access_token=name)
    for result in (client.get(BASE + "status"), client.post(BASE + "accept", json=BODY),
                   client.get("/api/v1/data/sources")):
        assert result.status_code == 503 and "private error" not in result.text


def test_all_business_routes_require_acceptance(gate):
    import re

    client, _, _ = gate
    tested = 0
    for path, operations in client.app.openapi()["paths"].items():
        if path == "/api/v1/integrations/google/callback":
            # The provider redirects without Supabase headers. Only /finish can bind a grant.
            assert set(operations) == {"get"}
            result = client.get(path,params={"state":"invalid","code":"private-code"})
            assert result.status_code == 400 and "private-code" not in result.text
            assert result.headers["cache-control"] == "private, no-store"
            finish = client.post("/api/v1/integrations/google/finish")
            assert finish.status_code == 403 and finish.headers.get("x-arex-privacy") == "pending"
            continue
        if path in {"/api/v1/health", "/api/v1/arex/f6-local", BASE + "accept", BASE + "status"}:
            continue
        url = re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", path)
        for method in operations.keys() & {"get", "post", "put", "patch", "delete"}:
            response = client.request(method.upper(), url)
            assert response.status_code == 403 and response.headers.get("x-arex-privacy") == "pending", (method, path)
            tested += 1
    assert tested > 100
    print(f"Business operations checked: {tested}")


@pytest.mark.parametrize(("status", "code", "expected"), [
    (401, "PGRST301", 401), (403, "42501", 403), (404, "PGRST202", 503),
    (404, "PGRST205", 503), (502, "private-error-body", 503),
])
def test_privacy_upstream_is_correlated_and_private(gate, monkeypatch, caplog, status, code, expected):
    client, _, records = gate

    def unavailable(request):
        return httpx.Response(status, json={"code": code, "message": "private-error-body"})

    with httpx.Client(transport=httpx.MockTransport(unavailable)) as transport:
        monkeypatch.setattr(privacy, "_transport", lambda: transport)
        for response in (client.get(BASE + "status"), client.post(BASE + "accept", json=BODY),
                         client.get("/api/v1/consolidation/projects")):
            assert response.status_code == expected
            assert "X-AREX-Privacy" not in response.headers
            assert response.headers["X-AREX-Request-ID"] in caplog.text
            assert "no-store" in response.headers["Cache-Control"]
            assert "private-error-body" not in caplog.text + response.text
    assert not records
    assert "stage=privacy_status" in caplog.text and "stage=privacy_accept" in caplog.text


def test_privacy_does_not_echo_unexpected_fields(gate):
    client, _, _ = gate
    result = client.post(BASE + "accept", json={**BODY, "unexpected": "sensitive-example"})
    assert result.status_code == 422
    assert "sensitive-example" not in result.text


@pytest.mark.parametrize(("code", "status"), [
    ("42501", 403), ("PGRST301", 401), ("22P02", 422), ("PGRST202", 503), ("unknown", 503),
])
def test_company_checks_reject_without_exposing_provider_data(code, status, caplog):
    from backend.services.projected_settings import ProjectedSettingsError, _verify_company

    class Company:
        def rpc(self, *_):
            failure = ValueError("sensitive-example")
            failure.code = code
            raise failure

    with pytest.raises(ProjectedSettingsError) as failure:
        _verify_company(Company(), "synthetic")
    assert failure.value.status_code == status
    assert "sensitive-example" not in caplog.text + str(failure.value)
    assert "stage=company_membership" in caplog.text
