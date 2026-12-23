"""Only Supabase-authenticated non-recovery sessions can enter the private API."""
import base64
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
import supabase
from fastapi.testclient import TestClient

from backend import security
from backend.main import app


@pytest.mark.parametrize(("methods", "expected"), [
    (["recovery"], 403),
    (["totp", "recovery"], 403),
    (["password"], 200),
    (["rejected"], 401),
])
def test_recovery_token_cannot_open_private_api(monkeypatch, methods, expected):
    payload = json.dumps({"amr": [{"method": method} for method in methods]}).encode()
    token = "header." + base64.urlsafe_b64encode(payload).decode().rstrip("=") + ".test"
    checked = []

    def get_user(bearer):
        checked.append(bearer == token)
        if methods == ["rejected"]:
            raise ValueError("Invalid test session")
        return SimpleNamespace(user=SimpleNamespace(id="test-user"))

    monkeypatch.setattr(security, "get_supabase_credentials", lambda: ("test", "test"))
    monkeypatch.setattr(supabase, "create_client", lambda *_: SimpleNamespace(
        auth=SimpleNamespace(get_user=get_user)))
    # A valid password session still needs a previously recorded acceptance.
    receipts = []

    def receipt(user):
        receipts.append(user["id"])
        return datetime(2026, 12, 22, tzinfo=timezone.utc)

    monkeypatch.setattr(security.privacy, "receipt", receipt)
    result = TestClient(app).get("/api/v1/arex/configuration", headers={"Authorization": f"Bearer {token}"})
    assert checked == [True]
    assert receipts == (["test-user"] if methods == ["password"] else [])
    assert result.status_code == expected
    assert token not in result.text


@pytest.mark.parametrize(("case", "expected"), [("expired", 401), ("unavailable", 503), ("timeout", 503)])
def test_auth_outage_is_not_reported_as_expired_session(monkeypatch, caplog, case, expected):
    import httpx
    from supabase_auth.errors import AuthApiError, AuthRetryableError

    def unavailable(token):
        raise {"expired": AuthApiError("private-example", 401, None),
               "unavailable": AuthRetryableError("private-example", 503),
               "timeout": httpx.ReadTimeout("private-example")}[case]

    monkeypatch.setattr(security, "get_supabase_credentials", lambda: ("test", "test"))
    monkeypatch.setattr(supabase, "create_client", lambda *_: SimpleNamespace(
        auth=SimpleNamespace(get_user=unavailable)))
    with TestClient(app) as client:
        response = client.get("/api/v1/consolidation/projects", headers={"Authorization": "Bearer fake-jwt"})
    assert response.status_code == expected
    assert ("WWW-Authenticate" in response.headers) == (expected == 401)
    assert response.headers["X-AREX-Request-ID"] in caplog.text
    assert "private-example" not in response.text + caplog.text
    assert "fake-jwt" not in caplog.text and "stage=auth" in caplog.text
