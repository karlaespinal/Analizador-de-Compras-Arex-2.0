"""Proveedores de AREX y preferencias temporales por usuario."""
import os
from dataclasses import dataclass, field
from threading import RLock

import httpx

from backend.config import get_gemini_model
from backend.schemas.arex import ArexPreferences

LABELS = {"gemini": "Gemini", "openai": "OpenAI", "claude": "Claude"}
ENV = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY"}
_keys = {}
_preferences = {}
_lock = RLock()


def detect(key):
    if key.startswith(("AIza", "AQ.")):
        return "gemini"
    if key.startswith("sk-ant-"):
        return "claude"
    if key.startswith("sk-"):
        return "openai"
    return None


def models(name):
    default = model_for(name)
    options = os.getenv(f"AREX_{name.upper()}_MODELS", "").split(",")
    return list(dict.fromkeys([default] + [v.strip() for v in options if v.strip()]))


def model_for(name):
    if name == "gemini":
        return get_gemini_model()
    default = "gpt-5.4-mini" if name == "openai" else "claude-sonnet-4-6"
    return os.getenv(f"AREX_{name.upper()}_MODEL", "").strip() or default


@dataclass(frozen=True)
class Connection:
    name: str
    key: str = field(repr=False)
    selected_model: str | None = None

    @property
    def model(self):
        return self.selected_model or model_for(self.name)

    @property
    def label(self):
        return LABELS[self.name]


@dataclass(frozen=True)
class Settings:
    preferences: ArexPreferences
    connections: dict
    personal: set

    def targets(self, voice=False):
        prefs = self.preferences
        primary = prefs.provider
        if voice:
            primary = prefs.voice or primary
            if primary == "claude":
                return []
        names = [primary]
        if prefs.fallback and prefs.fallback != primary and not (voice and prefs.fallback == "claude"):
            names.append(prefs.fallback)
        return [self.connections[n] for n in names if self.connections[n].key]

    def public(self):
        providers = {}
        for name, conn in self.connections.items():
            source = "clave temporal"
            providers[name] = dict(label=conn.label, configured=bool(conn.key), model=conn.model, models=models(name),
                                   user_key=name in self.personal, key_source=source if conn.key else None)
        return {**self.preferences.model_dump(), **providers[self.preferences.provider], "providers": providers}


def user_key(user, name):
    with _lock:
        return _keys.get((user, name), "")


def settings(user, gemini_key=""):
    with _lock:
        keys = {n: _keys.get((user, n), "") for n in LABELS}
        connections = {n: Connection(n, keys[n] or (gemini_key if n == "gemini" else ""))
                       for n in LABELS}
        default = next((n for n, c in connections.items() if c.key), "gemini")
        prefs = _preferences.get(user, ArexPreferences(provider=default))
        if prefs.model:
            name = prefs.provider
            if prefs.model not in models(name):
                raise ValueError("Modelo deshabilitado.")
            connections[name] = Connection(name, connections[name].key, prefs.model)
        return Settings(prefs, connections, {n for n in LABELS if keys[n]})


def save_key(user, name, key, gemini_key):
    with _lock:
        previous = settings(user, gemini_key)
        _keys[user, name] = key
        _preferences[user] = previous.preferences if previous.targets() else ArexPreferences(provider=name)


def remove_key(user, name):
    with _lock:
        if not _keys.pop((user, name), None):
            return
        prefs = _preferences.get(user)
        if prefs:
            if prefs.provider == name:
                # No cambiar a otro proveedor sin una selección explícita.
                _preferences[user] = ArexPreferences(provider=name)
            else:
                _preferences[user] = prefs.model_copy(update={
                    "fallback": None if prefs.fallback == name else prefs.fallback,
                    "voice": None if prefs.voice == name else prefs.voice,
                })


def select(user, prefs, gemini_key):
    with _lock:
        available = settings(user, gemini_key).connections
        if prefs.model and prefs.model not in models(prefs.provider):
            raise ValueError("Modelo no permitido para este proveedor.")
        if prefs.fallback == prefs.provider:
            raise ValueError("Selecciona un respaldo distinto del proveedor principal.")
        if any(n and not available[n].key for n in (prefs.provider, prefs.fallback, prefs.voice)):
            raise ValueError("Configura las claves de los proveedores seleccionados.")
        _preferences[user] = prefs


def retryable(exc):
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return status in (408, 429, 500, 502, 503, 504, 529) or isinstance(
        exc, (httpx.TransportError, ConnectionError, TimeoutError)
    )
