"""Aísla las pruebas unitarias de las credenciales locales y bases reales."""

from __future__ import annotations

import os

import pytest

from backend.tests._integration_safety import is_local_postgres_dsn


_INTEGRATION_ENABLED = os.environ.get("AREX_CONSOLIDATION_INTEGRATION_TESTS") == "1"
_INTEGRATION_KEYS = (
    "AREX_CONSOLIDATION_TEST_DATABASE_URL",
    "AREX_CONSOLIDATION_TEST_OWNER_ID",
    "AREX_CONSOLIDATION_TEST_COMPANY_ID",
    "AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID",
)
_INTEGRATION_SETTINGS = {key: os.environ.get(key, "") for key in _INTEGRATION_KEYS}
_ISOLATED_KEYS = (
    "AREX_AGENT_DATABASE_URL",
    "AREX_AGENT_REQUIRE_DATABASE",
    "AREX_CONSOLIDATION_INTEGRATION_TESTS",
    *_INTEGRATION_KEYS,
    "SUPABASE_URL",
    "SUPABASE_ANON_KEY",
    "SUPABASE_SERVICE_ROLE_KEY",
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_PROJECT_NUMBER", "GOOGLE_REDIRECT_URI",
    "GOOGLE_PICKER_API_KEY", "AREX_GOOGLE_CONNECTOR_ENABLED", "AREX_CONNECTOR_ENCRYPTION_KEYS", "AREX_GOOGLE_OWNER_PILOT",
)

# Empty values prevent python-dotenv's override=False from importing local .env
# credentials when application modules are imported during test collection.
for _key in _ISOLATED_KEYS:
    os.environ[_key] = ""
if _INTEGRATION_ENABLED:
    os.environ["AREX_CONSOLIDATION_INTEGRATION_TESTS"] = "1"

from backend.services.arex_agent import storage as postgres_storage


_real_connection = postgres_storage.connection


def _reject_unit_test_connection():
    raise RuntimeError("PostgreSQL solo está disponible en la prueba de integración opt-in.")


@pytest.fixture(autouse=True)
def isolate_external_services(request, monkeypatch):
    """Permite PostgreSQL únicamente a la prueba de integración marcada."""
    is_postgres_integration = request.node.get_closest_marker("postgres_integration") is not None
    if not is_postgres_integration:
        for key in _ISOLATED_KEYS:
            monkeypatch.setenv(key, "")
        monkeypatch.setattr(postgres_storage, "connection", _reject_unit_test_connection)
        return

    if not _INTEGRATION_ENABLED:
        pytest.fail("La integración PostgreSQL requiere AREX_CONSOLIDATION_INTEGRATION_TESTS=1.")

    database_url = _INTEGRATION_SETTINGS["AREX_CONSOLIDATION_TEST_DATABASE_URL"].strip()
    if not database_url:
        pytest.fail("La integración requiere AREX_CONSOLIDATION_TEST_DATABASE_URL explícita.")
    if not is_local_postgres_dsn(database_url):
        pytest.fail("El DSN de integración debe apuntar a PostgreSQL local mediante loopback.")

    required_keys = _INTEGRATION_KEYS[1:]
    missing = [key for key in required_keys if not _INTEGRATION_SETTINGS[key].strip()]
    if missing:
        pytest.fail("Faltan IDs de prueba explícitos: " + ", ".join(missing))

    monkeypatch.setenv("AREX_AGENT_DATABASE_URL", database_url)
    monkeypatch.setenv("AREX_AGENT_REQUIRE_DATABASE", "1")
    monkeypatch.setenv("AREX_CONSOLIDATION_INTEGRATION_TESTS", "1")
    for key in _INTEGRATION_KEYS:
        monkeypatch.setenv(key, _INTEGRATION_SETTINGS[key])
    monkeypatch.setattr(postgres_storage, "connection", _real_connection)
