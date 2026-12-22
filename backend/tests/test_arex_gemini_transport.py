"""Pruebas de la serialización HTTP real del SDK con respuestas locales."""
import json
import httpx
import pandas as pd
import pytest
from google import genai
from google.genai import types

from backend.services.arex import stream_arex_response_with_tools
from backend.services.arex_agent.context import Context
from backend.services.arex_agent.gemini import native_config
from backend.services.arex_agent.registry import decode_maps
from backend.services.arex_tools import AREX_TOOL_DECLARATIONS, discard_projected_proposal
from backend.services.data_sessions import create_data_session, delete_data_session

CATALOG = {item["name"]: item for item in AREX_TOOL_DECLARATIONS}


def test_native_sdk_contract():
    config = native_config(types, CATALOG)
    declarations = config.tools[0].function_declarations
    assert {d.name for d in declarations} == set(CATALOG)
    for declaration in declarations:
        assert declaration.parameters_json_schema is None
        if declaration.parameters:
            schema = declaration.parameters.model_dump_json(exclude_none=True)
            assert "anyOf" not in schema and "any_of" not in schema
    args = {"filters": [{"column": "Stock", "operator": "lt", "value": "json:10"},
                        {"column": "SKU", "value": "0007"}]}
    parsed = decode_maps(CATALOG["buscar_articulos"]["parameters_json_schema"], args)
    assert [f["value"] for f in parsed["filters"]] == [10, "0007"]


@pytest.fixture
def conversation(monkeypatch):
    owner = "gemini-http"
    key = create_data_session(owner, "test.csv", pd.DataFrame({"SKU": ["A", "B"], "Stock": [2, 5]}))
    context = Context(owner, key, None, conversation_id="local")
    original = genai.Client

    def run(handler):
        transport = httpx.MockTransport(handler)
        options = types.HttpOptions(client_args={"transport": transport})
        monkeypatch.setattr(genai, "Client", lambda **kwargs: original(**{**kwargs, "http_options": options}))
        return list(stream_arex_response_with_tools(
            "¿Qué stock tienen?", [{"role": "user", "content": "Busca A y B"},
                                    {"role": "assistant", "content": "Encontrados"}],
            "fake-key", "gemini-3.5-flash-lite", owner_id=owner, dataset_id=key,
            company_id=None, context=context,
        ))

    try:
        yield context, run
    finally:
        delete_data_session(key, owner)


def rejected(message="Invalid function declaration"):
    return httpx.Response(400, json={"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": message}})


def response(part):
    return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [part]}}]})


@pytest.mark.parametrize("fail_after_read", [False, True])
def test_recovers_without_replaying_read(conversation, fail_after_read):
    _, run = conversation
    requests = []

    def handle(request):
        data = json.loads(request.content)
        requests.append(data)
        if "tools" in data:
            declarations = data["tools"][0]["functionDeclarations"]
            assert any("parameters" in d for d in declarations)
            assert not any("parameters_json_schema" in d for d in declarations)
            if fail_after_read and len(requests) == 1:
                return response({"functionCall": {"name": "buscar_articulos", "args": {}, "id": "r1"},
                                 "thoughtSignature": "YWJj"})
            if fail_after_read:
                assert data["contents"][-1]["parts"][0]["functionResponse"]["id"] == "r1"
                assert data["contents"][-2]["parts"][0]["thoughtSignature"] == "YWJj"
            return rejected()
        assert len(data["contents"]) == 1
        payload = json.loads(data["contents"][0]["parts"][0]["text"])
        assert payload["history"][0]["content"] == "Busca A y B"
        if not payload["completed"]:
            assert not fail_after_read
            return response({"text": json.dumps({"tool": "buscar_articulos", "args": {}})})
        assert len(payload["completed"]) == 1
        rows = payload["completed"][0]["result"]["sample"]
        assert [row["Stock"] for row in rows] == [2, 5]
        return response({"text": json.dumps({"answer": "A tiene 2 y B tiene 5."})})

    events = run(handle)
    assert len(requests) == 3
    assert [e["tool"]["state"] for e in events if "tool" in e] == ["running", "completed"]
    assert [e["text"] for e in events if "text" in e] == ["A tiene 2 y B tiene 5."]
    assert len([e for e in events if e["type"] == "ui"]) == 1


def test_compatibility_keeps_confirmation(conversation):
    ctx, run = conversation

    def handle(request):
        if "tools" in json.loads(request.content):
            return rejected()
        op = dict(op="update_row", column="Stock", value="json:12", where_column="SKU", where_value="A")
        return response({"text": json.dumps({"tool": "editar_datos", "args": {"operaciones": [op]}})})

    events = run(handle)
    proposal = events[-1]["action"]
    assert proposal["after_sample"][0]["Stock"] == 12
    assert ctx.dataset().dataframe.Stock.tolist() == [2, 5]
    assert discard_projected_proposal(proposal["proposal_id"], ctx.owner)


@pytest.mark.parametrize("message,count", [("API_KEY_INVALID", 1), ("rejected", 2)])
def test_failure_is_bounded(conversation, message, count):
    _, run = conversation
    attempts = []

    def handle(request):
        attempts.append(request)
        return rejected(message)

    with pytest.raises(genai.errors.ClientError):
        run(handle)
    assert len(attempts) == count
