"""Llamadas a OpenAI y Anthropic con herramientas de ejecución manual."""
import json
import os
from dataclasses import dataclass

import httpx

from core.arex_prompt import WEB_CHAT_SYSTEM_INSTRUCTION


class ProviderError(Exception):
    def __init__(self, status):
        self.status_code = status
        super().__init__(f"HTTP {status}")


@dataclass
class Call:
    id: str
    name: str
    args: dict


def _post(client, url, **kwargs):
    response = client.post(url, **kwargs)
    if not response.is_success:
        raise ProviderError(response.status_code)
    return response.json()


class Chat:
    def __init__(self, provider, key, model, history, message, system=WEB_CHAT_SYSTEM_INSTRUCTION):
        if provider not in ("openai", "claude"):
            raise ValueError("Proveedor desconocido.")
        self.openai = provider == "openai"
        self.usage = {}
        self.model = model
        self.system = system
        self.messages = [*history[-8:], {"role": "user", "content": message}]
        headers = ({"Authorization": f"Bearer {key}"} if self.openai else
                   {"x-api-key": key, "anthropic-version": "2023-06-01"})
        self.client = httpx.Client(headers=headers, timeout=60, follow_redirects=False)

    def close(self):
        self.client.close()

    def turn(self, allowed):
        tools = []
        for spec in allowed.values():
            tool = {"name": spec["name"], "description": spec["description"]}
            schema = spec["parameters_json_schema"]
            if self.openai:
                tools.append({"type": "function", "function": {**tool, "parameters": schema}})
            else:
                tools.append({**tool, "input_schema": schema})
        body = {"model": self.model}
        if tools:
            body["tools"] = tools
        if self.openai:
            body.update(messages=[{"role": "system", "content": self.system}, *self.messages],
                        max_completion_tokens=2048)
            result = _post(self.client, "https://api.openai.com/v1/chat/completions", json=body)
            self.usage = result.get("usage") or {}
            message = result["choices"][0]["message"]
            calls = [Call(c["id"], c["function"]["name"], json.loads(c["function"]["arguments"]))
                     for c in message.get("tool_calls") or []]
            if calls:
                self.messages.append({"role": "assistant", "tool_calls": message["tool_calls"]})
            return (message.get("content") or "").strip(), calls
        body.update(system=self.system, messages=self.messages, max_tokens=2048)
        result = _post(self.client, "https://api.anthropic.com/v1/messages", json=body)
        self.usage = result.get("usage") or {}
        blocks = result["content"]
        calls = [Call(b["id"], b["name"], b["input"]) for b in blocks if b["type"] == "tool_use"]
        if calls:
            self.messages.append({"role": "assistant", "content": blocks})
        return "\n".join(b["text"] for b in blocks if b["type"] == "text").strip(), calls

    def results(self, parts):
        blocks = []
        for call, result in parts:
            content = json.dumps(result, ensure_ascii=False, allow_nan=False)
            if self.openai:
                self.messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
            else:
                blocks.append({"type": "tool_result", "tool_use_id": call.id, "content": content})
        if blocks:
            self.messages.append({"role": "user", "content": blocks})


def complete(provider, key, model, message, system=WEB_CHAT_SYSTEM_INSTRUCTION):
    chat = Chat(provider, key, model, [], message, system)
    try:
        return chat.turn({})[0]
    finally:
        chat.close()


def transcribe_openai(audio, mime_type, key):
    extension = {"audio/mpeg": "mp3"}.get(mime_type, mime_type.split("/")[-1])
    model = os.getenv("AREX_OPENAI_TRANSCRIPTION_MODEL", "").strip() or "gpt-transcribe"
    with httpx.Client(headers={"Authorization": f"Bearer {key}"}, timeout=60) as client:
        response = _post(client, "https://api.openai.com/v1/audio/transcriptions",
                         data={"model": model}, files={"file": (f"arex.{extension}", audio, mime_type)})
    text = (response.get("text") or "").strip()
    if not text:
        raise ValueError("OpenAI no detectó voz inteligible en la grabación.")
    return text[:4000]
