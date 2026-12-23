"""Offline checks for Docker's public config, Supabase SDK and BYOK scope."""
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api.routes import arex
from backend.config import get_supabase_credentials
from backend.main import app
from backend.security import get_current_user
from backend.services import projected_settings
from backend.services.arex_agent import context, providers
from infra.start import public_config


def test_public_config_and_supabase_sdk(monkeypatch):
    from supabase import create_client

    url = "https://example.invalid"
    key = "sb_publishable_" + "test"
    monkeypatch.setenv("SUPABASE_URL", url)
    monkeypatch.setenv("SUPABASE_ANON_KEY", key)
    credentials = get_supabase_credentials()
    assert credentials == (url, key)
    assert key in public_config(*credentials)
    for invalid in ("sb_secret_" + "test", "a.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.b"):
        with pytest.raises(ValueError):
            public_config(url, invalid)

    def local(self, request, **kwargs):
        assert request.url.path == "/auth/v1/user"
        assert request.headers["apikey"] == key
        assert request.headers["authorization"] == "Bearer synthetic-user"
        return httpx.Response(200, request=request, json={
            "id": "user-a", "aud": "authenticated", "app_metadata": {},
            "user_metadata": {}, "created_at": "2026-01-01T00:00:00Z",
        })

    monkeypatch.setattr(httpx.Client, "send", local)
    assert create_client(*credentials).auth.get_user("synthetic-user").user.id == "user-a"


def test_byok_scope_and_membership(monkeypatch):
    for name in (*providers.ENV.values(), "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(providers, "_keys", {})
    monkeypatch.setattr(providers, "_preferences", {})
    monkeypatch.setattr(arex, "_request_times_by_user", {})
    a, b = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222")
    memberships = {"first": {a, b}, "second": {b}}
    user = {"id": "first", "access_token": "first"}
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)

    def client_for(token):
        def rpc(name, args=None):
            if name == "obtener_contexto_usuario":
                rows = [{"empresa_id": company, "activo": True, "rol": {"codigo": "analista"}}
                        for company in memberships[token]]
                return SimpleNamespace(execute=lambda: SimpleNamespace(data={"membresias": rows}))
            assert name == "es_miembro_empresa"
            allowed = args["p_empresa_id"] in memberships[token]
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=allowed))
        return SimpleNamespace(rpc=rpc)

    monkeypatch.setattr(projected_settings, "_client_for_user", client_for)
    monkeypatch.setattr(context, "_client_for_user", client_for)
    observed = []

    def stream(message, history, key, model, **scope):
        observed.append((scope["owner_id"], scope["company_id"], key))
        yield {"type": "text", "text": "ok"}

    monkeypatch.setattr(arex, "stream_arex_response_with_tools", stream)
    client = TestClient(app)

    def chat(company):
        return client.post("/api/v1/arex/chat/stream", json={
            "message": "Hola", "history": [], "company_id": company,
        })

    providers.save_key("first", "gemini", "synthetic-first", "")
    assert chat(a).status_code == 200
    assert chat(b).status_code == 200
    user.update(id="second", access_token="second")
    assert chat(b).status_code == 503
    providers.save_key("second", "gemini", "synthetic-second", "")
    assert chat(a).status_code == 403
    assert chat(b).status_code == 200
    assert "synthetic" not in client.get("/api/v1/arex/configuration").text
    assert observed == [
        ("first", a, "synthetic-first"),
        ("first", b, "synthetic-first"),
        ("second", b, "synthetic-second"),
    ]
