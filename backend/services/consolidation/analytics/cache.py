"""Caché analítica pequeña, acotada y aislada por proyecto/empresa/revisión."""

from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from hashlib import sha256
import json
from sys import getsizeof
from threading import RLock
from time import monotonic
from typing import Any

MAX_CACHE_ENTRIES = 64
CACHE_TTL_SECONDS = 90
MAX_CACHE_ENTRY_BYTES = 1 * 1024 * 1024
MAX_CACHE_TOTAL_BYTES = 16 * 1024 * 1024
_entries: OrderedDict[str, tuple[float, int, dict[str, Any]]] = OrderedDict()
_total_bytes = 0
_lock = RLock()


def _key(scope: dict[str, Any], query: dict[str, Any]) -> str:
    payload = json.dumps({"scope": scope, "query": query}, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return sha256(payload.encode("utf-8")).hexdigest()


def get(scope: dict[str, Any], query: dict[str, Any]) -> dict[str, Any] | None:
    global _total_bytes
    key = _key(scope, query)
    with _lock:
        entry = _entries.get(key)
        if entry is None:
            return None
        expires_at, _, value = entry
        if expires_at <= monotonic():
            expired = _entries.pop(key, None)
            if expired:
                _total_bytes -= expired[1]
            return None
        _entries.move_to_end(key)
        return deepcopy(value)


def put(scope: dict[str, Any], query: dict[str, Any], value: dict[str, Any]) -> None:
    global _total_bytes
    key = _key(scope, query)
    serialized_size = len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))
    estimated_size = serialized_size + getsizeof(value)
    if estimated_size > MAX_CACHE_ENTRY_BYTES:
        return
    with _lock:
        previous = _entries.pop(key, None)
        if previous:
            _total_bytes -= previous[1]
        _entries[key] = (monotonic() + CACHE_TTL_SECONDS, estimated_size, deepcopy(value))
        _total_bytes += estimated_size
        _entries.move_to_end(key)
        while len(_entries) > MAX_CACHE_ENTRIES or _total_bytes > MAX_CACHE_TOTAL_BYTES:
            _, (_, size, _) = _entries.popitem(last=False)
            _total_bytes -= size


def clear() -> None:
    global _total_bytes
    with _lock:
        _entries.clear()
        _total_bytes = 0