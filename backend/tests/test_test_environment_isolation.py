"""Comprueba que las pruebas unitarias no alcanzan credenciales o PostgreSQL reales."""

import os

import pytest

from backend.tests._integration_safety import is_local_postgres_dsn
from backend.services.arex_agent import storage


def test_unit_tests_do_not_load_external_credentials():
    for key in (
        "AREX_AGENT_DATABASE_URL",
        "AREX_AGENT_REQUIRE_DATABASE",
        "SUPABASE_URL",
        "SUPABASE_ANON_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
    ):
        assert os.environ.get(key, "") == ""


def test_unit_tests_block_postgresql_connections():
    with pytest.raises(RuntimeError, match="solo está disponible en la prueba de integración opt-in"):
        with storage.connection():
            pytest.fail("Una prueba unitaria no debe abrir una conexión PostgreSQL.")


def test_storage_still_rejects_non_uuid_identity_before_connecting(monkeypatch):
    monkeypatch.setenv(
        "AREX_AGENT_DATABASE_URL",
        "postgresql://unit-test:unit-test@127.0.0.1:1/arex_test",
    )

    with pytest.raises(storage.StorageError, match="Identidad o empresa inválida"):
        with storage.transaction("arex-operations-test", None):
            pytest.fail("Una identidad no UUID no debe abrir una conexión.")


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://test:test@127.0.0.1:54322/postgres",
        "postgres://test:test@localhost:5432/arex_test",
        "postgresql://test:test@[::1]:5432/arex_test",
    ],
)
def test_integration_dsn_accepts_loopback_only(database_url):
    assert is_local_postgres_dsn(database_url)


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://test:test@db.production.example/postgres",
        "postgresql://test:test@arex.supabase.co/postgres",
        "not-a-postgres-url",
    ],
)
def test_integration_dsn_rejects_remote_or_invalid_hosts(database_url):
    assert not is_local_postgres_dsn(database_url)