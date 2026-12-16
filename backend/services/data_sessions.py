"""Almacenamiento temporal, acotado y aislado por usuario para Datos lineal."""

from __future__ import annotations

import os
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from typing import Iterator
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
MAX_EDIT_SESSION_MEMORY_BYTES = 3 * MAX_DATASET_MEMORY_BYTES
MAX_ACTIVE_DATASETS = _limit("AREX_DATASETS_TOTAL", 24, 128)
MAX_USER_DATASETS = min(MAX_ACTIVE_DATASETS, _limit("AREX_DATASETS_PER_USER", 4, 16))
IDLE_SECONDS = _limit("AREX_DATA_IDLE_MINUTES", 30, 1440) * 60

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


_sessions: OrderedDict[str, DataSession] = OrderedDict()
_lock = RLock()


def _cached_memory_bytes() -> int:
    return sum(session.memory_bytes for session in _sessions.values())


def _session_memory_bytes(
    dataframe: pd.DataFrame,
    original_dataframe: pd.DataFrame | None,
    undo_dataframe: pd.DataFrame | None,
) -> int:
    frames = {id(frame): frame for frame in (dataframe, original_dataframe, undo_dataframe) if frame is not None}
    return sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in frames.values())


def purge_expired_sessions() -> int:
    """Remove only idle entries. Active edits hold the same reentrant lock."""
    with _lock:
        cutoff = monotonic() - IDLE_SECONDS
        expired = [key for key, session in _sessions.items() if session.last_used <= cutoff]
        for key in expired:
            del _sessions[key]
        return len(expired)


def _missing() -> DataSessionError:
    return DataSessionError("La fuente caducó o ya no está disponible. Vuelve a cargar el archivo.")


def _matches(session: DataSession | None, owner: str, company: str | None) -> bool:
    return bool(session and session.owner_id == owner and (_scope.get() is None or session.company_id == company))


def create_data_session(
    owner_id: str, filename: str, dataframe: pd.DataFrame, company_id: str | None = None,
    *, replace_dataset_id: str | None = None,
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

    with _lock:
        purge_expired_sessions()
        previous = _sessions.get(replace_dataset_id) if replace_dataset_id else None
        if replace_dataset_id and (not previous or previous.owner_id != owner_id or previous.company_id != company_id):
            raise _missing()
        credit = int(previous is not None)
        user_count = sum(item.owner_id == owner_id for item in _sessions.values()) - credit
        if user_count >= MAX_USER_DATASETS:
            raise DataSessionError(
                f"Tu cuenta ya tiene {MAX_USER_DATASETS} fuentes activas. Libera una fuente o espera su caducidad.", 503,
            )
        if len(_sessions) - credit >= MAX_ACTIVE_DATASETS:
            raise DataSessionError(
                f"Se alcanzó el límite compartido de {MAX_ACTIVE_DATASETS} fuentes. Libera una fuente o inténtalo más tarde.", 503,
            )
        retained = _cached_memory_bytes() - (previous.memory_bytes if previous else 0)
        if retained + memory_bytes > MAX_CACHE_MEMORY_BYTES:
            raise DataSessionError(
                f"No hay espacio en los {MAX_CACHE_MEMORY_BYTES // MIB} MiB compartidos para fuentes. "
                "Reduce el archivo o libera una fuente.", 503,
            )
        dataset_id = str(uuid4())
        _sessions[dataset_id] = DataSession(
            dataset_id=dataset_id, owner_id=owner_id, company_id=company_id,
            filename=filename, dataframe=dataframe, memory_bytes=memory_bytes,
        )
        if previous:
            del _sessions[previous.dataset_id]
        return dataset_id


def list_data_sessions(owner_id: str) -> list[dict]:
    """List only metadata in the current scope, without extending lifetimes."""
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        purge_expired_sessions()
        return [
            {"dataset_id": item.dataset_id, "filename": item.filename,
             "memory_bytes": item.memory_bytes, "idle_seconds": int(monotonic() - item.last_used)}
            for item in _sessions.values() if _matches(item, owner_id, company)
        ]


def get_data_session(dataset_id: str, owner_id: str) -> DataSession:
    """Obtiene una fuente activa del propietario."""
    with access_data_session(dataset_id, owner_id) as session:
        return session


@contextmanager
def access_data_session(dataset_id: str, owner_id: str) -> Iterator[DataSession]:
    """Accede atómicamente a una fuente propia durante una operación."""
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        purge_expired_sessions()
        session = _sessions.get(dataset_id)
        if not _matches(session, owner_id, company):
            raise _missing()
        session.last_used = monotonic()
        _sessions.move_to_end(dataset_id)
        try:
            yield session
        finally:
            session.last_used = monotonic()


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
        session.last_used = monotonic()
        purge_expired_sessions()
        cached_bytes = _cached_memory_bytes() - session.memory_bytes + memory_bytes
        if cached_bytes > MAX_CACHE_MEMORY_BYTES:
            raise DataSessionError("Se alcanzó el límite de memoria. Usa Limpiar en Datos Lineal para liberar espacio.", 503)
        session.dataframe = dataframe
        session.original_dataframe = original_dataframe
        session.undo_dataframe = undo_dataframe
        session.memory_bytes = memory_bytes


def delete_data_session(dataset_id: str, owner_id: str) -> bool:
    """Elimina la carga temporal únicamente si pertenece al usuario autenticado."""
    authorize = _scope.get()
    company = authorize(owner_id) if authorize else None
    with _lock:
        session = _sessions.get(dataset_id)
        if not _matches(session, owner_id, company):
            return False
        _sessions.pop(dataset_id, None)
        return True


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
