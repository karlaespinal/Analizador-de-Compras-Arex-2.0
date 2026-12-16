"""Only Supabase-authenticated non-recovery sessions can enter the private API."""
import base64
import json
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
    result = TestClient(app).get("/api/v1/arex/configuration", headers={"Authorization": f"Bearer {token}"})
    assert checked == [True]
    assert result.status_code == expected
    assert token not in result.text
