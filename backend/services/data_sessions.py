"""Almacenamiento temporal, acotado y aislado por usuario para Datos lineal."""

from __future__ import annotations

import logging
import os
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from typing import ContextManager, Iterator
from uuid import uuid4

import numpy as np
import pandas as pd

MIB = 1024 * 1024


def _limit(name: str, default: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if 0 < value <= maximum else default


# 768 MiB reserves 7/8 of standard-2 for parsing, analytics, other caches and runtime.
MAX_CACHE_MEMORY_BYTES = _limit("AREX_DATA_CACHE_MIB", 768, 1536) * MIB
MAX_DATASET_MEMORY_BYTES = min(MAX_CACHE_MEMORY_BYTES, _limit("AREX_DATASET_MIB", 96, 192) * MIB)
MAX_USER_MEMORY_BYTES = min(MAX_CACHE_MEMORY_BYTES, _limit("AREX_DATA_USER_MIB", 384, 1536) * MIB)
MAX_COMPANY_MEMORY_BYTES = min(MAX_CACHE_MEMORY_BYTES, _limit("AREX_DATA_COMPANY_MIB", 512, 1536) * MIB)
MAX_EDIT_SESSION_MEMORY_BYTES = 3 * MAX_DATASET_MEMORY_BYTES
MAX_ACTIVE_DATASETS = _limit("AREX_DATASETS_TOTAL", 24, 128)
MAX_USER_DATASETS = min(MAX_ACTIVE_DATASETS, _limit("AREX_DATASETS_PER_USER", 4, 16))
IDLE_SECONDS = _limit("AREX_DATA_IDLE_MINUTES", 30, 1440) * 60
_UNSET = object()
_logger = logging.getLogger(__name__)
_active_data_sessions: ContextVar[frozenset[str]] = ContextVar("active_data_sessions", default=frozenset())

# FastAPI propagates this request-local check into its worker threads.
# Internal service calls outside HTTP still require the explicit owner.
_scope: ContextVar[Callable[[str], str | None] | None] = ContextVar("dataset_scope", default=None)


@contextmanager
def dataset_scope(authorize: Callable[[str], str | None]):
    token = _scope.set(authorize)
    try:
        yield
    finally:
        _scope.reset(token)


class DataSessionError(ValueError):
    """Error seguro al acceder a una carga temporal."""

    def __init__(self, detail: str, status_code: int = 404) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class DataSession:
    dataset_id: str
    owner_id: str
    filename: str
    dataframe: pd.DataFrame
    memory_bytes: int
    original_dataframe: pd.DataFrame | None = None
    undo_dataframe: pd.DataFrame | None = None
    edit_history: list[dict] = field(default_factory=list)
    edit_version: int = 0
    company_id: str | None = None
    charts: list[dict] = field(default_factory=list)
    chart_version: int = 0
    projected_id: str | None = None
    last_used: float = field(default_factory=lambda: monotonic())
    active_operations: int = 0
    stream_pins: int = 0
    pending_delete: bool = False
    import_id: str | None = None
    import_digest: bytes | None = None
    original_hash: bytes | None = None
    provenance: dict | None = None
    drive_pending: dict | None = field(default=None, repr=False)
    operation_lock: RLock = field(default_factory=RLock, repr=False, compare=False)


_sessions: OrderedDict[str, DataSession] = OrderedDict()
_lock = RLock()


@dataclass(eq=False)
class PendingUpload:
    owner_id: str
    company_id: str | None
    import_id: str | None
    cancelled: bool = False


_uploads: set[PendingUpload] = set()
_current_upload: ContextVar[PendingUpload | None] = ContextVar("current_upload", default=None)


@contextmanager
def track_upload(owner_id: str, company_id: str | None, import_id: str | None):
    upload = PendingUpload(owner_id, company_id, import_id)
    with _lock:
        _uploads.add(upload)
    token = _current_upload.set(upload)
    try:
        yield
    finally:
        _current_upload.reset(token)
        with _lock:
            _uploads.discard(upload)


def _cached_memory_bytes() -> int:
    return sum(session.memory_bytes for session in _sessions.values())


def _log_metrics_locked(event: str, removed: int = 0) -> None:
    _logger.info(
        "data_sessions_metrics event=%s source_count=%d memory_bytes=%d active_operations=%d "
        "pending_deletions=%d removed=%d",
        event,
        len(_sessions),
        _cached_memory_bytes(),
        sum(session.active_operations for session in _sessions.values()),
        sum(session.pending_delete for session in _sessions.values()),
        removed,
    )


def _session_memory_bytes(
    dataframe: pd.DataFrame,
    original_dataframe: pd.DataFrame | None,
    undo_dataframe: pd.DataFrame | None,
) -> int:
    frames = {id(frame): frame for frame in (dataframe, original_dataframe, undo_dataframe) if frame is not None}
    return sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in frames.values())


def _purge_expired_locked(now: float) -> int:
    cutoff = now - IDLE_SECONDS
    expired = [
        key for key, session in _sessions.items()
        if session.active_operations == 0 and not session.pending_delete and session.last_used <= cutoff
    ]
    for key in expired:
        del _sessions[key]
    return len(expired)


def purge_expired_sessions() -> int:
    """Elimina cargas vencidas que no estén siendo utilizadas por una operación."""
    with _lock:
        removed = _purge_expired_locked(monotonic())
        if removed:
            _log_metrics_locked("expired", removed)
        return removed


def _missing() -> DataSessionError:
    return DataSessionError("La fuente caducó o ya no está disponible. Vuelve a cargar el archivo.")


def _matches(
    session: DataSession | None,
    owner: str,
    company: str | None,
    *,
    enforce_company: bool,
) -> bool:
    return bool(
        session and (
            not session.pending_delete
            or session.dataset_id in _active_data_sessions.get()
        ) and session.owner_id == owner
        and (not enforce_company or session.company_id == company)
    )


def _capacity_violations(
    sessions: list[DataSession],
    owner_id: str,
    company_id: str | None,
    *,
    added_count: int,
    added_memory: int,
    updated_session: DataSession | None = None,
    updated_memory: int | None = None,
) -> list[str]:
    def memory_of(session: DataSession) -> int:
        if session is updated_session and updated_memory is not None:
            return updated_memory
        return session.memory_bytes

    user_sessions = [session for session in sessions if session.owner_id == owner_id]
    total_memory = sum(memory_of(session) for session in sessions) + added_memory
    user_memory = sum(memory_of(session) for session in user_sessions) + added_memory
    violations = []
    if len(user_sessions) + added_count > MAX_USER_DATASETS:
        violations.append("user_count")
    if user_memory > MAX_USER_MEMORY_BYTES:
        violations.append("user_memory")
    if company_id is not None:
        company_memory = sum(
            memory_of(session) for session in sessions if session.company_id == company_id
        ) + added_memory
        if company_memory > MAX_COMPANY_MEMORY_BYTES:
            violations.append("company_memory")
    if len(sessions) + added_count > MAX_ACTIVE_DATASETS:
        violations.append("total_count")
    if total_memory > MAX_CACHE_MEMORY_BYTES:
        violations.append("total_memory")
    return violations


def _capacity_error(reason: str) -> DataSessionError:
    details = {
        "user_count": (
            f"Tu cuenta alcanzó el límite de {MAX_USER_DATASETS} fuentes y las restantes están en uso. "
            "Espera a que terminen las operaciones o libera una fuente e inténtalo de nuevo."
        ),
        "user_memory": (
            f"Las fuentes de tu cuenta superarían el límite de {MAX_USER_MEMORY_BYTES // MIB} MiB. "
            "Exporta o libera una fuente y vuelve a intentarlo."
        ),
        "company_memory": (
            f"Las fuentes de esta empresa superarían el límite de {MAX_COMPANY_MEMORY_BYTES // MIB} MiB. "
            "Libera una fuente inactiva o vuelve a intentarlo cuando termine una operación."
        ),
        "total_count": (
            f"El contenedor alcanzó el límite de {MAX_ACTIVE_DATASETS} fuentes y no hay fuentes inactivas "
            "disponibles para liberar. Inténtalo cuando terminen las operaciones activas."
        ),
        "total_memory": (
            f"No hay espacio en los {MAX_CACHE_MEMORY_BYTES // MIB} MiB compartidos para esta fuente. "
            "Libera una fuente o reduce filas y columnas antes de volver a intentarlo."
        ),
    }
    return DataSessionError(details[reason], 503)


def _plan_evictions(
    sessions: list[DataSession],
    owner_id: str,
    company_id: str | None,
    *,
    added_count: int,
    added_memory: int,
    protected_ids: set[str],
    updated_session: DataSession | None = None,
    updated_memory: int | None = None,
) -> list[DataSession]:
    remaining = list(sessions)
    victims = []
    while True:
        violations = _capacity_violations(
            remaining,
            owner_id,
            company_id,
            added_count=added_count,
            added_memory=added_memory,
            updated_session=updated_session,
            updated_memory=updated_memory,
        )
        if not violations:
            return victims

        victim = None
        for reason in violations:
            for candidate in remaining:
                if (
                    candidate.dataset_id in protected_ids
                    or candidate.active_operations
                    or candidate.pending_delete
                ):
                    continue
                if reason.startswith("user_") and candidate.owner_id != owner_id:
                    continue
                if reason == "company_memory" and candidate.company_id != company_id:
                    continue
                victim = candidate
                break
            if victim:
                break
        if victim is None:
            _log_metrics_locked("rejected_" + violations[0])
            raise _capacity_error(violations[0])
        remaining.remove(victim)
        victims.append(victim)


def create_data_session(
    owner_id: str, filename: str, dataframe: pd.DataFrame, company_id: str | None = None,
    *, replace_dataset_id: str | None = None,
    import_id: str | None = None, import_digest: bytes | None = None, original_hash: bytes | None = None,
    provenance: dict | None = None, allow_eviction: bool = True,
    original_frame: pd.DataFrame | None = None, drive_pending: dict | None = None,
) -> str:
    """Commit a validated upload under a new ID, crediting only its own previous source."""
    authorize = _scope.get()
    if authorize and authorize(owner_id) != company_id:
        raise DataSessionError("La empresa activa cambió. Vuelve a seleccionar la fuente.", 403)
    memory_bytes = int(dataframe.memory_usage(index=True, deep=True).sum())
    if memory_bytes > MAX_DATASET_MEMORY_BYTES:
        raise DataSessionError(
            f"La fuente ocupa más de {MAX_DATASET_MEMORY_BYTES // MIB} MiB al procesarse. Reduce filas o columnas.", 413,
        )

    if original_frame is not None:
        memory_bytes = _session_memory_bytes(dataframe,original_frame,None)
        if memory_bytes > MAX_EDIT_SESSION_MEMORY_BYTES:
            raise DataSessionError("La fuente y sus transformaciones superan el límite de memoria.",413)
    with _lock:
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        upload = _current_upload.get()
        if upload and upload.cancelled:
            raise DataSessionError("La sesión se cerró durante la carga.", 409)
        # A retry can arrive after the original replacement consumed its old ID.
        # Keep the key on the source itself so TTL, LRU and deletion also forget it.
        if import_id:
            for item in _sessions.values():
                if (item.owner_id, item.company_id, item.import_id) != (owner_id, company_id, import_id):
                    continue
                if item.import_digest != import_digest or item.pending_delete or item.edit_version:
                    raise DataSessionError("La importación cambió o está en proceso de eliminación.", 409)
                return item.dataset_id
        previous = _sessions.get(replace_dataset_id) if replace_dataset_id else None
        if replace_dataset_id and (
            not previous or previous.pending_delete
            or previous.owner_id != owner_id or previous.company_id != company_id
        ):
            raise _missing()
        if previous and previous.active_operations:
            raise DataSessionError(
                "La fuente que quieres sustituir está siendo utilizada. Espera a que termine la operación y reintenta.",
                409,
            )
        candidates = [item for item in _sessions.values() if item is not previous]
        victims = _plan_evictions(
            candidates,
            owner_id,
            company_id,
            added_count=1,
            added_memory=memory_bytes,
            protected_ids=set() if allow_eviction else set(_sessions),
        )
        dataset_id = str(uuid4())
        session = DataSession(
            import_id=import_id, import_digest=import_digest, original_hash=original_hash,
            dataset_id=dataset_id, owner_id=owner_id, company_id=company_id,
            filename=filename, dataframe=dataframe, memory_bytes=memory_bytes,
            provenance=provenance.copy() if provenance else None,
            original_dataframe=original_frame, drive_pending=drive_pending,
        )
        _sessions[dataset_id] = session
        for victim in victims:
            _sessions.pop(victim.dataset_id, None)
        if previous:
            del _sessions[previous.dataset_id]
        _log_metrics_locked("created", len(victims) + int(previous is not None))
        return dataset_id


def list_data_sessions(owner_id: str) -> list[dict]:
    """List only metadata in the current scope, without extending lifetimes."""
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        return [
            {"dataset_id": item.dataset_id, "filename": item.filename, "import_id": item.import_id,
             "version": item.edit_version, "published": bool(item.projected_id),
             "memory_bytes": item.memory_bytes, "idle_seconds": int(monotonic() - item.last_used),
             **({"provenance": item.provenance.copy()} if item.provenance else {})}
            for item in _sessions.values()
            if not item.pending_delete and not item.drive_pending and _matches(item, owner_id, company, enforce_company=authorize is not None)
        ]


def source_snapshot(owner_id: str) -> dict:
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        return {
            "sources": list_data_sessions(owner_id),
            "idle_minutes": IDLE_SECONDS // 60,
            "metrics": data_session_usage(owner_id),
            "processing": [item.import_id for item in _uploads
                           if item.owner_id == owner_id and item.company_id == company and item.import_id],
        }


def data_session_usage(owner_id: str) -> dict[str, int | None]:
    """Devuelve métricas agregadas solo para el usuario y el ámbito autorizados."""
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        owned = [item for item in _sessions.values() if item.owner_id == owner_id]
        visible = [
            item for item in owned
            if not item.pending_delete and (not authorize or item.company_id == company)
        ]
        company_sources = [item for item in _sessions.values() if item.company_id == company] if company else []
        return {
            "source_count": len(visible),
            "memory_bytes": sum(item.memory_bytes for item in visible),
            "user_source_count": len(owned),
            "user_memory_bytes": sum(item.memory_bytes for item in owned),
            "pending_source_count": sum(item.pending_delete for item in owned),
            "pending_memory_bytes": sum(item.memory_bytes for item in owned if item.pending_delete),
            "user_memory_limit_bytes": MAX_USER_MEMORY_BYTES,
            "company_memory_bytes": sum(item.memory_bytes for item in company_sources),
            "company_memory_limit_bytes": MAX_COMPANY_MEMORY_BYTES if company else None,
        }


def get_data_session(dataset_id: str, owner_id: str) -> DataSession:
    """Obtiene una fuente activa del propietario."""
    with access_data_session(dataset_id, owner_id) as session:
        return session


def access_data_session(
    dataset_id: str,
    owner_id: str,
    *,
    company_id=_UNSET,
) -> ContextManager[DataSession]:
    """Mantiene una referencia protegida durante una operación sin bloquear otras fuentes."""
    return _access_data_session(dataset_id, owner_id, company_id)


@contextmanager
def pin_data_session(
    dataset_id: str,
    owner_id: str,
    *,
    company_id=_UNSET,
) -> Iterator[DataSession]:
    """Retiene una fuente durante una respuesta en streaming sin bloquear otros hilos."""
    authorize = _scope.get()
    if company_id is _UNSET:
        company = authorize(owner_id) if authorize else None
        enforce_company = authorize is not None
    else:
        company = company_id
        enforce_company = True
    with _lock:
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        session = _sessions.get(dataset_id)
        if not _matches(session, owner_id, company, enforce_company=enforce_company):
            raise _missing()
        session.last_used = monotonic()
        session.active_operations += 1
        session.stream_pins += 1
        _sessions.move_to_end(dataset_id)
    try:
        yield session
    finally:
        with _lock:
            session.active_operations -= 1
            session.stream_pins -= 1
            session.last_used = monotonic()
            if session.pending_delete and session.active_operations == 0:
                if _sessions.get(dataset_id) is session:
                    _sessions.pop(dataset_id, None)
                    _log_metrics_locked("deleted_after_stream", 1)


@contextmanager
def _access_data_session(dataset_id: str, owner_id: str, company_override) -> Iterator[DataSession]:
    authorize = _scope.get()
    if company_override is _UNSET:
        company = authorize(owner_id) if authorize else None
        enforce_company = authorize is not None
    else:
        company = company_override
        enforce_company = True
    with _lock:
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        session = _sessions.get(dataset_id)
        if not _matches(session, owner_id, company, enforce_company=enforce_company):
            raise _missing()
        session.last_used = monotonic()
        session.active_operations += 1
        _sessions.move_to_end(dataset_id)
    try:
        with session.operation_lock:
            token = _active_data_sessions.set(_active_data_sessions.get() | {dataset_id})
            try:
                yield session
            finally:
                _active_data_sessions.reset(token)
    finally:
        with _lock:
            session.active_operations -= 1
            session.last_used = monotonic()
            if session.pending_delete and session.active_operations == 0:
                if _sessions.get(dataset_id) is session:
                    _sessions.pop(dataset_id, None)
                    _log_metrics_locked("deleted_after_use", 1)


def update_data_session_frames(
    session: DataSession,
    dataframe: pd.DataFrame,
    original_dataframe: pd.DataFrame | None,
    undo_dataframe: pd.DataFrame | None,
) -> None:
    """Actualiza los snapshots solo si caben dentro de los límites temporales."""
    current_bytes = int(dataframe.memory_usage(index=True, deep=True).sum())
    if current_bytes > MAX_DATASET_MEMORY_BYTES:
        raise DataSessionError(f"La transformación supera el límite de {MAX_DATASET_MEMORY_BYTES // MIB} MiB en memoria.", 413)

    memory_bytes = _session_memory_bytes(dataframe, original_dataframe, undo_dataframe)
    if memory_bytes > MAX_EDIT_SESSION_MEMORY_BYTES:
        raise DataSessionError("La edición supera el límite de memoria temporal permitido.", 413)

    with _lock:
        if _sessions.get(session.dataset_id) is not session:
            raise _missing()
        if session.stream_pins:
            raise DataSessionError(
                "La fuente se está exportando o transmitiendo. Espera a que termine y vuelve a intentar la edición.",
                409,
            )
        session.last_used = monotonic()
        expired = _purge_expired_locked(monotonic())
        if expired:
            _log_metrics_locked("expired", expired)
        victims = _plan_evictions(
            list(_sessions.values()),
            session.owner_id,
            session.company_id,
            added_count=0,
            added_memory=0,
            protected_ids=set(_sessions) if (session.provenance or {}).get("google_data") else {session.dataset_id},
            updated_session=session,
            updated_memory=memory_bytes,
        )
        for victim in victims:
            _sessions.pop(victim.dataset_id, None)
        session.dataframe = dataframe
        session.original_dataframe = original_dataframe
        session.undo_dataframe = undo_dataframe
        session.memory_bytes = memory_bytes
        _log_metrics_locked("updated", len(victims))


def delete_data_session(dataset_id: str, owner_id: str, *, company_id=_UNSET) -> bool:
    return request_data_deletion(dataset_id, owner_id, company_id=company_id) != "absent"


def request_data_deletion(dataset_id: str, owner_id: str, *, company_id=_UNSET) -> str:
    """Report the outcome under the same lock, without revealing other scopes."""
    authorize = _scope.get()
    if company_id is _UNSET:
        company = authorize(owner_id) if authorize else None
        enforce_company = authorize is not None
    else:
        company = company_id
        enforce_company = True
    with _lock:
        session = _sessions.get(dataset_id)
        if not session or session.owner_id != owner_id or (enforce_company and session.company_id != company):
            return "absent"
        if session.active_operations:
            session.pending_delete = True
        else:
            _sessions.pop(dataset_id, None)
        _log_metrics_locked("delete_requested", int(not session.active_operations))
        return "pending" if session.active_operations else "deleted"


def delete_owner_data_sessions(owner_id: str) -> int:
    """Solicita la liberación de todas las fuentes del usuario al cerrar sesión."""
    with _lock:
        for upload in _uploads:
            if upload.owner_id == owner_id:
                upload.cancelled = True
        targets = [item for item in _sessions.values() if item.owner_id == owner_id]
        removed = 0
        for session in targets:
            if session.active_operations:
                session.pending_delete = True
            else:
                _sessions.pop(session.dataset_id, None)
                removed += 1
        if targets:
            _log_metrics_locked("owner_logout", removed)
        return len(targets)


def matching_row_positions(dataframe: pd.DataFrame, search: str) -> np.ndarray | None:
    """Devuelve posiciones coincidentes sin duplicar la tabla filtrada en memoria."""
    term = search.strip()
    if not term:
        return None

    matches = pd.Series(False, index=dataframe.index)
    for column in dataframe.columns:
        values = dataframe[column].astype("string")
        matches |= values.str.contains(term, case=False, regex=False, na=False)
    return np.flatnonzero(matches.to_numpy(dtype=bool))
