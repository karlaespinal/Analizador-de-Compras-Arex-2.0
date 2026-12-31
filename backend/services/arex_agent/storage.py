"""Persistencia privada en PostgreSQL de Supabase. La conexión existe solo en FastAPI."""
from contextlib import contextmanager
from contextvars import ContextVar
import os
import logging
from time import monotonic
from functools import lru_cache
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from sqlalchemy.pool import QueuePool
from sqlalchemy.exc import TimeoutError as PoolTimeout


request_id = ContextVar("arex_request_id", default="-")
_log = logging.getLogger(__name__)


class StorageError(ValueError):
    def __init__(self, message, status_code=503):
        self.status_code = status_code
        self.detail = message
        super().__init__(message)


@lru_cache(maxsize=1)
def _pool(dsn):
    def connect():
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        if params.get("host") not in {"127.0.0.1", "::1", "localhost"}:
            if params.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
                params["sslmode"] = "require"
        params["connect_timeout"] = 5
        return psycopg.connect(**params, prepare_threshold=None)

    return QueuePool(connect, pool_size=4, max_overflow=4, recycle=240, timeout=5)


@contextmanager
def connection():
    handle = _pool(os.environ["AREX_AGENT_DATABASE_URL"]).connect()
    db = handle.driver_connection
    try:
        yield db
        db.commit()
    finally:
        if db.closed:
            handle.invalidate()
        handle.close()  # QueuePool revierte transacciones no confirmadas.


def enabled():
    if os.getenv("AREX_AGENT_DATABASE_URL", "").strip():
        return True
    if os.getenv("AREX_AGENT_REQUIRE_DATABASE") == "1":
        raise StorageError("Falta configurar el almacenamiento de AREX en Supabase.")
    return False


_current = ContextVar("arex_transaction", default=None)


@contextmanager
def transaction(owner, company, *, exclusive=False):
    current = _current.get()
    if current:
        if current[:2] != (owner, company) or exclusive:
            raise StorageError("Ámbito de transacción incompatible.", 409)
        yield current[2:]
        return
    try:
        actor = str(UUID(owner))
        scope = "company:" + str(UUID(company)) if company else "user:" + actor
    except (ValueError, TypeError) as exc:
        raise StorageError("Identidad o empresa inválida.", 403) from exc
    started = monotonic()
    stage = "connect"
    try:
        with connection() as db:
            stage = "role"
            db.execute("set local role arex_agent_runtime")
            db.execute("set local statement_timeout = '6s'")
            db.execute("select set_config('arex.actor', %s, true), set_config('arex.scope', %s, true)",
                       (actor, scope))
            stage = "membership"
            level = db.execute("select arex_agent.access_level()").fetchone()[0]
            if not level:
                raise StorageError("Sin acceso al ámbito de AREX.", 403)
            stage = "lock"
            if exclusive:
                db.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (scope,))
            else:
                db.execute("select pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (scope,))
            token = _current.set((owner, company, db, scope))
            try:
                stage = "operation"
                yield db, scope
                stage = "commit"
            finally:
                _current.reset(token)
    except (psycopg.Error, PoolTimeout) as exc:
        code = getattr(exc, "sqlstate", None)
        # Nunca incluir el DSN, SQL, mensaje del driver, parámetros o datos de sesión.
        _log.warning("request=%s stage=%s error=%s sqlstate=%s elapsed_ms=%d",
                     request_id.get(), stage, "PoolTimeout" if isinstance(exc, PoolTimeout) else type(exc).__name__,
                     code or "-", (monotonic() - started) * 1000)
        if isinstance(exc, psycopg.errors.UniqueViolation):
            raise StorageError("Operación ya procesada o versión consumida. Actualiza los datos.", 409) from None
        if isinstance(exc, psycopg.errors.InsufficientPrivilege):
            if stage == "role":
                raise StorageError("El servidor no pudo asumir el rol de ejecución de AREX.", 503) from None
            raise StorageError("Permisos insuficientes para la operación en Supabase.", 403) from None
        if isinstance(exc, PoolTimeout):
            message = "Todas las conexiones de AREX están ocupadas. Inténtalo de nuevo en unos segundos."
        elif code == "57014":
            message = "PostgreSQL canceló la operación. Revisa el tiempo de ejecución."
        elif code in {"42P01", "42703", "42883", "3F000"}:
            message = "Esta función no está disponible temporalmente. Si el problema continúa, comunica la referencia a soporte."
        elif stage == "connect" or (code or "").startswith("08"):
            message = "No se pudo establecer o mantener la conexión con PostgreSQL."
        else:
            message = "PostgreSQL no pudo completar la operación. Consulta el registro de AREX."
        raise StorageError(message) from None


def capabilities(owner, company, options=None, expected=None):
    with transaction(owner, company, exclusive=options is not None) as (db, scope):
        row = db.execute("select options, revision from arex_agent.capabilities where scope=%s",
                         (scope,)).fetchone()
        values, version = row or ({}, 0)
        if options is not None:
            if expected != version:
                raise StorageError("Las capacidades cambiaron. Actualiza Configuraciones.", 409)
            db.execute("""insert into arex_agent.capabilities(scope,options,changed_by)
                          values (%s,%s,%s) on conflict(scope) do update set
                          options=excluded.options, changed_by=excluded.changed_by, changed_at=now(),
                          revision=arex_agent.capabilities.revision+1""", (scope, Jsonb(options), owner))
            values, version = options, version + 1
        return values, version


def append(owner, company, event):
    with transaction(owner, company) as (db, scope):
        db.execute("insert into arex_agent.events(scope,actor,event) values (%s,%s,%s)",
                   (scope, owner, Jsonb(event)))


def history(owner, company):
    with transaction(owner, company) as (db, scope):
        return [row[0] for row in db.execute(
            "select event from arex_agent.events where scope=%s and actor=%s order by id desc limit 100",
            (scope, owner))]


def reserve(owner, company, target, version, operation_id):
    with transaction(owner, company) as (db, scope):
        db.execute("""insert into arex_agent.commits(scope,actor,target,version,operation_id)
                      values (%s,%s,%s,%s,%s)""", (scope, owner, target, version, operation_id))
