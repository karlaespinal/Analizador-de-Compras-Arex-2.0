from fastapi.testclient import TestClient

from backend.main import app


def test_local_arex_diagnostic_reports_gate_and_safe_capabilities(monkeypatch):
    monkeypatch.setenv("AREX_F6_LOCAL", "1")
    client = TestClient(app, base_url="http://127.0.0.1:8010", client=("127.0.0.1", 50000))

    response = client.get("/api/v1/arex/f6-local")

    assert response.status_code == 200
    body = response.json()
    assert body["environment"] == "local-loopback"
    assert body["gate_enabled"] is True
    assert body["planner_available"] is True
    assert body["discovery_available"] is True
    assert body["analytics_engine_available"] is True
    assert body["conversation_memory"]["scope"] == "proceso local; sin memoria compartida entre workers"
    assert body["provider_requirements"]["explicit_consent_per_request"] is True
    assert body["provider_requirements"]["personal_api_key"] is True
    assert "GEMINI_API_KEY" not in str(body)


def test_local_arex_diagnostic_reports_disabled_gate_and_rejects_remote_client(monkeypatch):
    monkeypatch.delenv("AREX_F6_LOCAL", raising=False)
    local_client = TestClient(app, base_url="http://127.0.0.1:8010", client=("127.0.0.1", 50000))
    remote_client = TestClient(app, base_url="http://127.0.0.1:8010", client=("192.0.2.10", 50000))

    assert local_client.get("/api/v1/arex/f6-local").json()["gate_enabled"] is False
    assert remote_client.get("/api/v1/arex/f6-local").status_code == 404