"""Contratos multiproveedor de AREX con peticiones HTTP locales."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.arex_agent import providers

BASE = "/api/v1/arex"
OPEN = "sk-proj-" + "x" * 32
CLAUDE = "sk-ant-" + "y" * 32


@pytest.fixture
def session(monkeypatch):
    for variable in [*providers.ENV.values(), "GOOGLE_API_KEY"]:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(providers, "_keys", {})
    monkeypatch.setattr(providers, "_preferences", {})
    user = {"id": "test-multi"}
    app.dependency_overrides[get_current_user] = lambda: user
    client = TestClient(app)
    requests = []
    responses = []

    original = httpx.Client.send

    def local(self, request, **kwargs):
        if request.url.host == "testserver":
            return original(self, request, **kwargs)
        request.read()
        requests.append(request)
        return responses.pop(0)

    monkeypatch.setattr(httpx.Client, "send", local)
    try:
        yield client, user, requests, responses
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def answer(provider):
    if provider == "claude":
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Listo"}]})
    return httpx.Response(200, json={"choices": [{"message": {"content": "Listo"}}]})


def test_auto_detection_validation_and_user_isolation(session):
    client, user, requests, responses = session
    endpoint = BASE + "/configuration"
    for name, key in (("openai", OPEN), ("claude", CLAUDE)):
        responses.append(answer(name))
        result = client.post(endpoint + "/test", json={"api_key": key})
        assert result.json()["provider"] == name and key not in result.text
    assert requests[0].headers["authorization"] == "Bearer " + OPEN
    assert requests[1].headers["x-api-key"] == CLAUDE
    assert client.post(endpoint + "/test", json={"api_key": CLAUDE, "provider": "openai"}).status_code == 422
    assert client.post(endpoint + "/test", json={"api_key": "unknown" * 6}).status_code == 422
    assert len(requests) == 2
    config = client.get(endpoint)
    assert OPEN not in config.text and CLAUDE not in config.text
    assert config.json()["provider"] == "openai"
    assert config.json()["providers"]["claude"]["user_key"]
    user["id"] = "test-multi-other"
    assert not client.get(endpoint).json()["configured"]
    user["id"] = "test-multi"
    client.delete(endpoint + "/session-key?provider=claude")
    assert not client.get(endpoint).json()["providers"]["claude"]["user_key"]
    assert client.get(endpoint).json()["configured"]


def configure(client, user, **prefs):
    providers.save_key(user["id"], "openai", OPEN, "")
    providers.save_key(user["id"], "claude", CLAUDE, "")
    assert client.post(BASE + "/configuration/preferences", json=prefs).status_code == 200


def test_explicit_voice_and_fallback(session):
    client, user, requests, responses = session
    configure(client, user, provider="claude")
    files = {"audio": ("test.webm", b"sample", "audio/webm")}
    assert client.post(BASE + "/voice/transcribe", files=files).status_code == 503
    assert not requests
    configure(client, user, provider="claude", voice="openai", fallback="openai")
    responses.append(httpx.Response(200, json={"text": "Hola"}))
    assert client.post(BASE + "/voice/transcribe", files=files).json()["transcript"] == "Hola"
    assert requests[0].url.path == "/v1/audio/transcriptions" and b"sample" in requests[0].content
    responses.extend([httpx.Response(429), answer("openai")])
    body = {"message": "Continúa", "history": [{"role": "user", "content": "Pregunta anterior"}]}
    result = client.post(BASE + "/chat/stream", json=body)
    assert '"fallback": true' in result.text and "Listo" in result.text
    assert [r.url.host for r in requests[1:]] == ["api.anthropic.com", "api.openai.com"]
    assert json.loads(requests[-1].content)["messages"][-2]["content"] == "Pregunta anterior"
    responses.append(httpx.Response(401))
    assert "error" in client.post(BASE + "/chat/stream", json=body).text
    assert len(requests) == 4


@pytest.mark.parametrize("name", ["openai", "claude"])
def test_native_tool_round_trip(session, name):
    client, user, requests, responses = session
    configure(client, user, provider=name)
    args = {"route": "dashboard"}
    if name == "openai":
        call = {"id": "id1", "type": "function", "function": {"name": "navegar", "arguments": json.dumps(args)}}
        payload = {"choices": [{"message": {"tool_calls": [call]}}]}
    else:
        payload = {"content": [{"type": "tool_use", "name": "navegar", "input": args, "id": "id1"}]}
    responses.extend([httpx.Response(200, json=payload), answer(name)])
    result = client.post(BASE + "/chat/stream", json={"message": "Ir al panel", "data_enabled": False})
    assert "Listo" in result.text and "navigate" in result.text, result.text
    assert len(json.loads(requests[0].content)["tools"]) == 1
    last = json.loads(requests[1].content)["messages"][-1]
    assert (last["tool_call_id"] if name == "openai" else last["content"][0]["tool_use_id"]) == "id1"


def test_no_retry_after_tool(session):
    client, user, requests, responses = session
    configure(client, user, provider="claude", fallback="openai")
    payload = {"content": [{"type": "tool_use", "name": "navegar", "input": {"route": "dashboard"}, "id": "id1"}]}
    responses.extend([httpx.Response(200, json=payload), httpx.Response(503)])
    result = client.post(BASE + "/chat/stream", json={"message": "Ir al panel", "data_enabled": False})
    assert "error" in result.text
    assert [r.url.host for r in requests] == ["api.anthropic.com"] * 2


def test_adding_key_keeps_active_provider_and_fallback_off(session, monkeypatch):
    client, user, requests, responses = session
    providers.save_key(user["id"], "claude", CLAUDE, "")
    providers.save_key(user["id"], "openai", OPEN, "")
    config = client.get(BASE + "/configuration").json()
    assert config["provider"] == "claude" and config["fallback"] is None
    responses.append(httpx.Response(429))
    assert "error" in client.post(BASE + "/chat/stream", json={"message": "Hola"}).text
    assert [r.url.host for r in requests] == ["api.anthropic.com"]


def test_failed_validation_keeps_previous_key(session):
    client, user, requests, responses = session
    providers.save_key(user["id"], "openai", OPEN, "")
    responses.append(httpx.Response(401))
    result = client.post(BASE + "/configuration/test", json={"api_key": OPEN + "invalid"})
    assert not result.json()["ok"] and OPEN not in result.text
    assert providers.user_key(user["id"], "openai") == OPEN
