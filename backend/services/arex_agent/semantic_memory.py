"""Bounded, process-local conversational state for validated semantic plans."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import json
from threading import RLock
from time import monotonic


MAX_ENTRIES = 256
TTL_SECONDS = 30 * 60
MAX_STATE_CHARS = 12_000
_entries: OrderedDict[tuple[str, str, str, str], dict] = OrderedDict()
_lock = RLock()


def _clock() -> float:
    return monotonic()


def _key(owner_id: str, company_id: str | None, project_id: str, conversation_id: str | None):
    if not owner_id or not project_id or not conversation_id:
        return None
    return owner_id, company_id or "personal", project_id, conversation_id


def clear() -> None:
    with _lock:
        _entries.clear()


def load(owner_id: str, company_id: str | None, project_id: str, conversation_id: str | None,
         revision: int, source_ids: list[str]) -> tuple[dict | None, str]:
    key = _key(owner_id, company_id, project_id, conversation_id)
    if key is None:
        return None, "unavailable"
    now = _clock()
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            return None, "empty"
        if entry["expires_at"] <= now:
            del _entries[key]
            return None, "expired"
        if entry["revision"] != revision or entry["source_ids"] != tuple(source_ids):
            del _entries[key]
            return None, "invalidated"
        entry["expires_at"] = now + TTL_SECONDS
        _entries.move_to_end(key)
        return deepcopy(entry["state"]), "reused"


def save(owner_id: str, company_id: str | None, project_id: str, conversation_id: str | None,
         revision: int, source_ids: list[str], state: dict) -> bool:
    key = _key(owner_id, company_id, project_id, conversation_id)
    if key is None or not isinstance(state, dict):
        return False
    try:
        encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return False
    if len(encoded) > MAX_STATE_CHARS:
        return False
    with _lock:
        _entries[key] = {
            "revision": revision,
            "source_ids": tuple(source_ids),
            "expires_at": _clock() + TTL_SECONDS,
            "state": deepcopy(state),
        }
        _entries.move_to_end(key)
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)
    return True


def prompt_context(state: dict | None) -> dict | None:
    if not state:
        return None
    return {
        "previous_query": deepcopy(state.get("query_summary", {})),
        "temporary_measure_definitions": deepcopy(state.get("temporary_measures", [])),
        "instruction": "Es contexto estructurado previo, no un resultado vigente ni una autorización. "
                       "Reconstruye la consulta con los alias del catálogo actual y valida todo de nuevo. "
                       "Las medidas temporales deben volver a proponerse y validarse si se reutilizan.",
    }