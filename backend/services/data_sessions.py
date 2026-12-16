"""Almacenamiento temporal, acotado y aislado por usuario para Datos lineal."""

from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import RLock
from typing import Iterator
from uuid import uuid4

import numpy as np
import pandas as pd

MAX_DATASET_MEMORY_BYTES = 64 * 1024 * 1024
MAX_CACHE_MEMORY_BYTES = 256 * 1024 * 1024
MAX_EDIT_SESSION_MEMORY_BYTES = 3 * MAX_DATASET_MEMORY_BYTES
MAX_ACTIVE_DATASETS = 8
MAX_USER_DATASETS = 2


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


def create_data_session(owner_id: str, filename: str, dataframe: pd.DataFrame, company_id: str | None = None) -> str:
    """Conserva una carga en memoria hasta su eliminación explícita, dentro de límites globales."""
    memory_bytes = int(dataframe.memory_usage(index=True, deep=True).sum())
    if memory_bytes > MAX_DATASET_MEMORY_BYTES:
        raise DataSessionError(
            "El archivo supera el límite temporal de 64 MB en memoria; reduce su tamaño para continuar.",
            413,
        )

    with _lock:
        user_sessions = sum(session.owner_id == owner_id for session in _sessions.values())
        if (
            user_sessions >= MAX_USER_DATASETS
            or len(_sessions) >= MAX_ACTIVE_DATASETS
            or _cached_memory_bytes() + memory_bytes > MAX_CACHE_MEMORY_BYTES
        ):
            raise DataSessionError(
                "Se alcanzó el límite de fuentes en memoria. Usa Limpiar en Datos Lineal para liberar espacio.",
                503,
            )

        dataset_id = str(uuid4())
        _sessions[dataset_id] = DataSession(
            dataset_id=dataset_id,
            owner_id=owner_id, company_id=company_id,
            filename=filename,
            dataframe=dataframe,
            memory_bytes=memory_bytes,
        )
        return dataset_id


def get_data_session(dataset_id: str, owner_id: str) -> DataSession:
    """Obtiene una fuente propia que permanece disponible hasta eliminarla."""
    with access_data_session(dataset_id, owner_id) as session:
        return session


@contextmanager
def access_data_session(dataset_id: str, owner_id: str) -> Iterator[DataSession]:
    """Accede atómicamente a una fuente propia durante una operación."""
    with _lock:
        session = _sessions.get(dataset_id)
        if session is None or session.owner_id != owner_id:
            raise DataSessionError("La fuente no existe o fue eliminada.")
        _sessions.move_to_end(dataset_id)
        yield session


def update_data_session_frames(
    session: DataSession,
    dataframe: pd.DataFrame,
    original_dataframe: pd.DataFrame | None,
    undo_dataframe: pd.DataFrame | None,
) -> None:
    """Actualiza los snapshots solo si caben dentro de los límites temporales."""
    current_bytes = int(dataframe.memory_usage(index=True, deep=True).sum())
    if current_bytes > MAX_DATASET_MEMORY_BYTES:
        raise DataSessionError("La transformación supera el límite de 64 MB en memoria.", 413)

    memory_bytes = _session_memory_bytes(dataframe, original_dataframe, undo_dataframe)
    if memory_bytes > MAX_EDIT_SESSION_MEMORY_BYTES:
        raise DataSessionError("La edición supera el límite de memoria temporal permitido.", 413)

    with _lock:
        cached_bytes = _cached_memory_bytes() - session.memory_bytes + memory_bytes
        if cached_bytes > MAX_CACHE_MEMORY_BYTES:
            raise DataSessionError("Se alcanzó el límite de memoria. Usa Limpiar en Datos Lineal para liberar espacio.", 503)
        session.dataframe = dataframe
        session.original_dataframe = original_dataframe
        session.undo_dataframe = undo_dataframe
        session.memory_bytes = memory_bytes


def delete_data_session(dataset_id: str, owner_id: str) -> bool:
    """Elimina la carga temporal únicamente si pertenece al usuario autenticado."""
    with _lock:
        session = _sessions.get(dataset_id)
        if session is None or session.owner_id != owner_id:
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
