from __future__ import annotations

import json
import sys
from types import ModuleType, SimpleNamespace

from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "arex@example.com"}
    return TestClient(app)


def test_arex_stream_requires_authentication() -> None:
    response = TestClient(app).post(
        "/api/v1/arex/chat/stream",
        json={"message": "Hola", "history": []},
    )

    assert response.status_code == 401


def test_arex_stream_reports_missing_server_key(monkeypatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    client = _client_for("arex-owner")
    try:
        response = client.post("/api/v1/arex/chat/stream", json={"message": "Hola", "history": []})
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 503
    assert "clave personal" in response.json()["detail"]


def test_arex_stream_delivers_gemini_chunks_as_server_sent_events(monkeypatch) -> None:
    from backend.api.routes import arex as arex_routes

    observed: dict = {}

    def fake_stream(message: str, history: list[dict], api_key: str, model: str, **scope):
        observed.update(message=message, history=history, api_key=api_key, model=model, **scope)
        yield {"type": "text", "text": "Hola "}
        yield {"type": "text", "text": "desde Arex."}
        yield {"type": "action", "action": {"proposal_id": "proposal-test"}}

    monkeypatch.setattr("backend.api.routes.arex.get_user_gemini_api_key", lambda _: "server-only-test-key")
    monkeypatch.setattr(arex_routes, "stream_arex_response_with_tools", fake_stream)
    monkeypatch.setattr(arex_routes, "company_role", lambda *_: "analista")
    monkeypatch.setattr(arex_routes, "verify_projected_company", lambda user, company_id: None)
    company_id = "11111111-1111-4111-8111-111111111111"
    client = _client_for("arex-owner")
    try:
        response = client.post(
            "/api/v1/arex/chat/stream",
            json={
                "message": "¿Qué haces?",
                "history": [{"role": "user", "content": "Hola"}, {"role": "assistant", "content": "Hola."}],
                "company_id": company_id,
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert events == [
        {"text": "Hola "}, {"text": "desde Arex."}, {"action": {"proposal_id": "proposal-test"}}, {"done": True},
    ]
    assert observed.pop("context").role == "analista"
    assert observed.pop("message").endswith("[Usuario] ¿Qué haces?")
    assert observed == {
        "history": [{"role": "user", "content": "Hola"}, {"role": "assistant", "content": "Hola."}],
        "api_key": "server-only-test-key",
        "model": "gemini-3.5-flash-lite",
        "owner_id": "arex-owner",
        "dataset_id": None,
        "company_id": company_id,
        "section": "",
    }
    assert "server-only-test-key" not in response.text


def test_arex_rejects_oversized_message_and_client_context() -> None:
    client = _client_for("arex-validation-owner")
    try:
        oversized = client.post("/api/v1/arex/chat/stream", json={"message": "x" * 4001, "history": []})
        injected_context = client.post(
            "/api/v1/arex/chat/stream",
            json={"message": "Hola", "history": [], "context": "contexto controlado por navegador"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert oversized.status_code == 422
    assert injected_context.status_code == 422


def test_arex_projected_action_applies_only_after_authenticated_confirmation() -> None:
    import pandas as pd

    from backend.services.arex_tools import discard_projected_proposal, execute_arex_tool
    from backend.services.projected_sessions import (
        create_projected_result,
        delete_projected_result,
        get_latest_projected_result,
    )

    owner_id = "arex-confirm-action-owner"
    dataframe = pd.DataFrame({"SKU": ["A-1", "B-2"], "Stock": [2, 4]})
    result = create_projected_result(owner_id, "proyectado.csv", 2, False, dataframe)
    later_result = None
    proposal = execute_arex_tool(
        "proponer_cambios_proyectado",
        {"operaciones": [{"op": "set_value", "column": "Stock", "value": 10, "where_column": "SKU", "where_value": "B-2"}]},
        owner_id, None, None,
    )
    try:
        assert get_latest_projected_result(owner_id, None).dataframe.equals(dataframe)
        client = _client_for(owner_id)
        try:
            path = f"/api/v1/arex/actions/{proposal['proposal_id']}/apply"
            for body in ({}, {"confirmation":"wrong"}, {"automatic":True, "confirmation":proposal["proposal_id"]}):
                assert client.post(path, json=body).status_code == 409
                assert get_latest_projected_result(owner_id, None).dataframe.equals(dataframe)
            response = client.post(path, json={"confirmation":proposal["proposal_id"]})
            assert response.status_code == 200
            assert get_latest_projected_result(owner_id, None).dataframe["Stock"].tolist() == [2, 10]
            later_result = create_projected_result(
                owner_id, "nuevo.csv", 1, False, pd.DataFrame({"Stock": [99]}),
            )
            stale_undo = client.post(
                "/api/v1/arex/projected/undo",
                json={"company_id": None, "result_id": response.json()["result_id"], "version": response.json()["version"]},
            )
            assert stale_undo.status_code == 409
            assert get_latest_projected_result(owner_id, None).dataframe["Stock"].tolist() == [99]
        finally:
            app.dependency_overrides.pop(get_current_user, None)
    finally:
        discard_projected_proposal(proposal["proposal_id"], owner_id)
        if later_result is not None:
            delete_projected_result(later_result.result_id, owner_id)
        delete_projected_result(result.result_id, owner_id)


def test_gemini_service_uses_web_scope_and_closes_client(monkeypatch) -> None:
    from backend.services.arex import stream_arex_response

    observed: dict = {}

    class FakeModels:
        def generate_content_stream(self, **kwargs):
            observed.update(kwargs)
            return iter([SimpleNamespace(text="Hola"), SimpleNamespace(text=" Arex")])

    class FakeClient:
        models = FakeModels()

        def __init__(self, api_key: str):
            observed["api_key"] = api_key

        def close(self):
            observed["closed"] = True

    google_module = ModuleType("google")
    google_module.genai = SimpleNamespace(Client=FakeClient)
    monkeypatch.setitem(sys.modules, "google", google_module)

    result = list(stream_arex_response(
        "Pregunta nueva",
        [{"role": "user", "content": "Hola"}, {"role": "assistant", "content": "Hola."}],
        "server-key",
        "gemini-test-model",
    ))

    assert result == ["Hola", " Arex"]
    assert observed["contents"] == [
        {"role": "user", "parts": [{"text": "Hola"}]},
        {"role": "model", "parts": [{"text": "Hola."}]},
        {"role": "user", "parts": [{"text": "Pregunta nueva"}]},
    ]
    assert "no tienes acceso a archivos" in observed["config"]["system_instruction"].lower()
    assert observed["api_key"] == "server-key"
    assert observed["model"] == "gemini-test-model"
    assert observed["closed"] is True


def test_arex_limits_requests_per_authenticated_user(monkeypatch) -> None:
    from backend.api.routes import arex as arex_routes

    monkeypatch.setattr("backend.api.routes.arex.get_user_gemini_api_key", lambda _: "configured-test-key")
    monkeypatch.setattr(arex_routes, "RATE_LIMIT_REQUESTS", 1)
    arex_routes._request_times_by_user.clear()

    def fake_stream(message: str, history: list[dict], api_key: str, model: str):
        yield "Respuesta"

    monkeypatch.setattr(arex_routes, "stream_arex_response_with_tools", lambda *args, **kwargs: iter([{"type": "text", "text": "Respuesta"}]))
    client = _client_for("arex-rate-limit-owner")
    try:
        first = client.post("/api/v1/arex/chat/stream", json={"message": "Hola", "history": []})
        second = client.post("/api/v1/arex/chat/stream", json={"message": "Otra pregunta", "history": []})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        arex_routes._request_times_by_user.clear()

    assert first.status_code == 200
    assert second.status_code == 429

def test_arex_history_requires_auth():
    assert TestClient(app).get("/api/v1/arex/history").status_code == 401


def test_chat_rejects_injected_projection_view():
    from backend.schemas.arex import ArexChatRequest
    import pytest
    for values in ({"order": "x", "script": "x"}, {"only_purchase": "false"}, {"search": "x" * 201}):
        with pytest.raises(ValueError):
            ArexChatRequest(message="Estos", projection_view=values)

