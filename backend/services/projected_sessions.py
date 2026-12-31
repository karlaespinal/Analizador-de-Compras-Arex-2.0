"""Resultados temporales y paginados de Proyectado, aislados por usuario."""

from __future__ import annotations

import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from threading import RLock
from time import monotonic
from uuid import uuid4

import numpy as np
import pandas as pd

RESULT_TTL_SECONDS = 15 * 60
MAX_RESULT_SESSIONS = 8
MAX_USER_RESULT_SESSIONS = 2
MAX_RESULT_MEMORY_BYTES = 128 * 1024 * 1024
MAX_TOTAL_RESULT_MEMORY_BYTES = 384 * 1024 * 1024


class ProjectedResultError(ValueError):
    """Error controlado al crear o consultar un resultado temporal."""

    def __init__(self, detail: str, status_code: int = 404) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class DetailState:
    formulas: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    hidden: set[str] = field(default_factory=set)
    removed: set[str] = field(default_factory=set)
    deleted: pd.DataFrame | None = None
    description: str = ""

    def visible(self, frame):
        columns = [c for c in frame if c not in self.hidden and c not in self.removed]
        if len(columns) == len(frame.columns) and not self.labels:
            return frame
        return frame.loc[:, columns].rename(columns=self.labels)


def revision_bytes(frame, detail):
    return sum(int(item.memory_usage(index=True, deep=True).sum())
               for item in (frame, detail.deleted) if item is not None)


@dataclass
class ProjectedResultSession:
    result_id: str
    owner_id: str
    source: str
    source_rows: int
    more_rows_available: bool
    dataframe: pd.DataFrame
    memory_bytes: int
    expires_at: float
    company_id: str | None = None
    published_dataset_id: str | None = None
    detail: DetailState = field(default_factory=DetailState)
    history: tuple = ()
    input_columns: tuple = ()
    sales_columns: tuple = ()
    edit_version: int = 0
    space_input: dict | None = None
    google_data: bool = False
    source_dataset: str | None = None
    source_version: int | None = None
    config: dict | None = None
    mapping: dict | None = None
    calculated_columns: tuple = ()
    provenance: dict | None = None


_results: OrderedDict[str, ProjectedResultSession] = OrderedDict()
_lock = RLock()
_FILTER_COLUMN_ALIASES = {
    "marca": ("marca", "brand", "fabricante"),
    "categoria_abc": (
        "categoria abc", "clasificacion abc", "clasificacion abc calculada",
        "clasificacion abc representativa", "clasificacion abc del sistema",
        "abc calculada", "categoria abc representativa", "categoria abc del sistema",
        "abc representativa", "abc sistema", "abc",
    ),
    "familia": ("familia", "grupo familia", "grupo", "categoria", "family", "linea", "clase"),
}
_FILTER_LABELS = {"marca": "marca", "categoria_abc": "categoría ABC", "familia": "familia"}


def _normalized_column_name(value: object) -> str:
    normalized = unicodedata.normalize("NFKD", str(value))
    normalized = "".join(character for character in normalized if not unicodedata.combining(character))
    return " ".join(re.sub(r"[^a-zA-Z0-9]+", " ", normalized).casefold().split())


def _filter_column(dataframe: pd.DataFrame, dimension: str) -> object | None:
    columns = {_normalized_column_name(column): column for column in dataframe.columns}
    for alias in _FILTER_COLUMN_ALIASES[dimension]:
        if alias in columns:
            return columns[alias]
    return None


def _is_date_column(column: object) -> bool:
    normalized = _normalized_column_name(column)
    return "fecha" in normalized.split() or "date" in normalized.split()


def _format_date_value(value: object) -> str | None:
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        missing = False
    if value is None or (isinstance(missing, (bool, np.bool_)) and missing):
        return None

    if isinstance(value, (pd.Timestamp, np.datetime64, date, datetime)):
        return pd.Timestamp(value).strftime("%d/%m/%Y")
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return text
        parsed = pd.to_datetime(text, errors="coerce", dayfirst=True)
        if not pd.isna(parsed):
            return pd.Timestamp(parsed).strftime("%d/%m/%Y")
    return str(value)


def format_date_columns(dataframe: pd.DataFrame) -> pd.DataFrame:
    """Devuelve una copia con fechas presentables, sin alterar el resultado calculado."""
    date_columns = [column for column in dataframe.columns if _is_date_column(column)]
    if not date_columns:
        return dataframe
    formatted = dataframe.copy()
    for column in date_columns:
        formatted[column] = formatted[column].map(_format_date_value)
    return formatted


def _filter_options(
    dataframe: pd.DataFrame,
    filters: dict[str, str | None] | None = None,
) -> dict[str, list[str]]:
    options = {}
    for dimension in _FILTER_COLUMN_ALIASES:
        column = _filter_column(dataframe, dimension)
        unique_values: dict[str, str] = {}
        if column is not None:
            active_filters = dict(filters or {})
            active_filters.pop(dimension, None)
            positions = matching_positions(dataframe, "", False, active_filters)
            values = dataframe.iloc[positions][column].dropna().astype("string").str.strip()
            for value in values[values.ne("")].tolist():
                unique_values.setdefault(value.casefold(), value)
        options[dimension] = sorted(unique_values.values(), key=str.casefold)
    return options


def _remove_expired(now: float) -> None:
    for result_id, result in list(_results.items()):
        if result.expires_at <= now:
            _results.pop(result_id, None)


def purge_expired_projected_results() -> int:
    with _lock:
        before = len(_results)
        _remove_expired(monotonic())
        return before - len(_results)


def delete_owner_projected_results(owner_id: str) -> int:
    with _lock:
        targets = [key for key, result in _results.items() if result.owner_id == owner_id]
        for result_id in targets:
            _results.pop(result_id, None)
        return len(targets)


def _cached_memory_bytes() -> int:
    return sum(result.memory_bytes for result in _results.values())


def _evict_oldest_result(owner_id: str | None = None) -> bool:
    """Libera el resultado menos recientemente usado, opcionalmente del mismo usuario."""
    result_id = next(
        (key for key, result in _results.items() if owner_id is None or result.owner_id == owner_id),
        None,
    )
    if result_id is None:
        return False
    _results.pop(result_id, None)
    return True


def create_projected_result(
    owner_id: str,
    source: str,
    source_rows: int,
    more_rows_available: bool,
    dataframe: pd.DataFrame,
    company_id: str | None = None,
) -> ProjectedResultSession:
    memory_bytes = int(dataframe.memory_usage(index=True, deep=True).sum())
    if memory_bytes > MAX_RESULT_MEMORY_BYTES:
        raise ProjectedResultError("El resultado supera el límite temporal permitido de 128 MiB.", 413)

    now = monotonic()
    with _lock:
        _remove_expired(now)
        # A new projection replaces the least recently used result for this user
        # when the per-user quota is full, so abandoned sessions do not block work.
        while sum(result.owner_id == owner_id for result in _results.values()) >= MAX_USER_RESULT_SESSIONS:
            if not _evict_oldest_result(owner_id):
                break
        # Results are temporary LRU cache entries. Reclaim older entries before
        # rejecting a valid calculation due to the global session or memory limit.
        while (
            len(_results) >= MAX_RESULT_SESSIONS
            or _cached_memory_bytes() + memory_bytes > MAX_TOTAL_RESULT_MEMORY_BYTES
        ):
            if not _evict_oldest_result():
                break
        if (
            len(_results) >= MAX_RESULT_SESSIONS
            or _cached_memory_bytes() + memory_bytes > MAX_TOTAL_RESULT_MEMORY_BYTES
        ):
            raise ProjectedResultError(
                "El espacio temporal de Proyectado está ocupado. Espera unos minutos e inténtalo de nuevo.",
                503,
            )

        result = ProjectedResultSession(
            result_id=uuid4().hex,
            owner_id=owner_id,
            source=source[:200],
            source_rows=source_rows,
            more_rows_available=more_rows_available,
            dataframe=dataframe,
            memory_bytes=memory_bytes,
            expires_at=now + RESULT_TTL_SECONDS,
            company_id=company_id,
        )
        _results[result.result_id] = result
        return result


def get_latest_projected_result(owner_id: str, company_id: str | None = None) -> ProjectedResultSession:
    """Obtiene el resultado Proyectado más reciente del usuario y empresa validados."""
    now = monotonic()
    with _lock:
        _remove_expired(now)
        result = next((item for item in reversed(_results.values())
                       if item.owner_id == owner_id and item.company_id == company_id), None)
        if result is None:
            raise ProjectedResultError("No hay un resultado reciente de Proyectado para esta empresa.")
        result.expires_at = now + RESULT_TTL_SECONDS
        _results.move_to_end(result.result_id)
        return result


def replace_projected_dataframe(
    result_id: str, owner_id: str, company_id: str | None, expected_version: int, dataframe: pd.DataFrame,
    detail: DetailState | None = None, *, commit=None,
) -> ProjectedResultSession:
    """Confirma bajo bloqueo y conserva el historial que cabe en los presupuestos."""
    with _lock:
        result = get_projected_result(result_id, owner_id)
        if result.company_id != company_id:
            raise ProjectedResultError("El resultado no pertenece a la empresa activa.", 403)
        if result.edit_version != expected_version:
            raise ProjectedResultError("El resultado cambió desde que se preparó la vista previa. Vuelve a solicitar el cambio.", 409)
        detail = detail or result.detail
        new_memory = revision_bytes(dataframe, detail)
        available = min(MAX_RESULT_MEMORY_BYTES, MAX_TOTAL_RESULT_MEMORY_BYTES - _cached_memory_bytes() + result.memory_bytes)
        history = []
        for frame, state in ((result.dataframe, result.detail), *result.history[:9]):
            size = revision_bytes(frame, state)
            if new_memory + size > available:
                break
            history.append((frame, state))
            new_memory += size
        if not history:
            raise ProjectedResultError("No hay memoria suficiente para conservar el respaldo de deshacer.", 413)
        if commit:
            commit()
        result.history = tuple(history)
        result.detail = detail
        result.dataframe = dataframe
        result.memory_bytes = new_memory
        result.edit_version += 1
        result.expires_at = monotonic() + RESULT_TTL_SECONDS
        return result


def undo_projected_dataframe(
    owner_id: str, company_id: str | None, expected_result_id: str | None = None,
    expected_version: int | None = None, *, selected: bool = False, commit=None,
) -> ProjectedResultSession:
    with _lock:
        result = (get_projected_result(expected_result_id, owner_id) if selected and expected_result_id is not None
                  else get_latest_projected_result(owner_id, company_id))
        if result.company_id != company_id or (expected_result_id is not None and result.result_id != expected_result_id):
            raise ProjectedResultError("Proyectado ya tiene otro resultado; no se deshicieron cambios.", 409)
        if expected_version is not None and result.edit_version != expected_version:
            raise ProjectedResultError("Proyectado cambió desde esta edición; no se deshicieron cambios.", 409)
        if not result.history:
            raise ProjectedResultError("No hay cambios de Arex para deshacer.", 409)
        memory = revision_bytes(result.dataframe, result.detail)
        if commit:
            commit()
        result.memory_bytes -= memory
        result.dataframe, result.detail = result.history[0]
        result.history = result.history[1:]
        result.edit_version += 1
        result.expires_at = monotonic() + RESULT_TTL_SECONDS
        return result


def get_projected_result(result_id: str, owner_id: str) -> ProjectedResultSession:
    now = monotonic()
    with _lock:
        _remove_expired(now)
        result = _results.get(result_id)
        if result is None or result.owner_id != owner_id:
            raise ProjectedResultError("El resultado no existe o ha vencido.")
        result.expires_at = now + RESULT_TTL_SECONDS
        _results.move_to_end(result_id)
        return result


def matching_positions(
    dataframe: pd.DataFrame,
    search: str,
    only_purchase: bool,
    filters: dict[str, str | None] | None = None,
) -> np.ndarray:
    matches = np.ones(len(dataframe), dtype=bool)
    if only_purchase:
        matches &= pd.to_numeric(dataframe["Sugerido de compra"], errors="coerce").fillna(0).to_numpy() > 0

    term = search.strip()
    if term:
        pattern = re.escape(term)
        text_match = np.zeros(len(dataframe), dtype=bool)
        for column in dataframe.columns:
            values = dataframe[column].astype("string")
            text_match |= values.str.contains(pattern, case=False, regex=True, na=False).to_numpy(dtype=bool)
        matches &= text_match

    for dimension, selected_value in (filters or {}).items():
        if dimension not in _FILTER_COLUMN_ALIASES:
            raise ProjectedResultError("El filtro solicitado no es válido.", 422)
        selected = str(selected_value or "").strip()
        if not selected:
            continue
        column = _filter_column(dataframe, dimension)
        if column is None:
            raise ProjectedResultError(
                f"No hay datos de {_FILTER_LABELS[dimension]} disponibles para filtrar.", 422,
            )
        values = dataframe[column].astype("string").str.strip().str.casefold()
        matches &= values.eq(selected.casefold()).fillna(False).to_numpy(dtype=bool)

    return np.flatnonzero(matches)


def query_projected_result(
    result_id: str,
    owner_id: str,
    search: str,
    only_purchase: bool,
    page: int,
    page_size: int,
    filters: dict[str, str | None] | None = None,
    order: str | None = None,
    descending: bool = True,
) -> dict:
    from copy import copy
    with _lock:
        result = copy(get_projected_result(result_id, owner_id))
    if result.provenance and (page_size == 0 or page_size > 500):
        raise ProjectedResultError("Usa páginas de hasta 500 artículos para modelos publicados.", 422)
    positions = matching_positions(result.dataframe, search, only_purchase, filters)
    if order is not None:
        order = {v: k for k, v in result.detail.labels.items()}.get(order, order)
        if order not in result.dataframe:
            raise ProjectedResultError("La columna de orden no existe.", 422)
        series = result.dataframe[order].iloc[positions].reset_index(drop=True)
        try:
            offsets = series.sort_values(ascending=not descending, kind="stable").index
        except TypeError as exc:
            raise ProjectedResultError("No se pueden ordenar tipos incompatibles.", 422) from exc
        positions = positions[offsets]
    total_rows = len(positions)
    effective_page_size = max(total_rows, 1) if page_size == 0 else page_size
    start = (page - 1) * effective_page_size
    records = result.dataframe.iloc[positions[start:start + effective_page_size]]
    records = result.detail.visible(records)
    return {
        "records": _json_records(records),
        "code_column": result.detail.labels.get("Código", "Código") if "Código" in result.dataframe else None,
        "columns": list(map(str, records.columns)),
        "version": result.edit_version,
        "undo_steps": len(result.history),
        "history": [state.description for state in (result.detail, *(d for _, d in result.history[:-1]))]
                   if result.history else [],
        "hidden_columns": [result.detail.labels.get(c, c) for c in result.dataframe if c in result.detail.hidden],
        "total_rows": total_rows,
        "page": page,
        "page_size": effective_page_size,
        "total_pages": (total_rows + effective_page_size - 1) // effective_page_size,
        "search": search,
        "only_purchase": only_purchase,
        "filter_options": _filter_options(result.dataframe, filters),
    }


def get_filtered_projected_result(
    result_id: str,
    owner_id: str,
    search: str,
    only_purchase: bool,
    filters: dict[str, str | None] | None = None,
) -> tuple[ProjectedResultSession, np.ndarray]:
    from copy import copy
    with _lock:
        result = copy(get_projected_result(result_id, owner_id))
    return result, matching_positions(result.dataframe, search, only_purchase, filters)


def delete_projected_result(result_id: str, owner_id: str) -> bool:
    with _lock:
        result = _results.get(result_id)
        if result is None or result.owner_id != owner_id:
            return False
        _results.pop(result_id, None)
        return True


def _json_records(dataframe: pd.DataFrame) -> list[dict]:
    records = []
    for row in dataframe.to_dict(orient="records"):
        serialized = {}
        for column, value in row.items():
            try:
                missing = pd.isna(value)
            except (TypeError, ValueError):
                missing = False
            if value is None or (isinstance(missing, (bool, np.bool_)) and missing):
                serialized[str(column)] = None
            elif _is_date_column(column):
                serialized[str(column)] = _format_date_value(value)
            elif isinstance(value, (pd.Timestamp, np.datetime64)):
                serialized[str(column)] = pd.Timestamp(value).isoformat()
            elif isinstance(value, (date, datetime, time)):
                serialized[str(column)] = value.isoformat()
            elif isinstance(value, (np.bool_, bool)):
                serialized[str(column)] = bool(value)
            elif isinstance(value, (np.integer, int)):
                number = int(value)
                serialized[str(column)] = str(number) if abs(number) > 9_007_199_254_740_991 else number
            elif isinstance(value, (np.floating, float)):
                number = float(value)
                serialized[str(column)] = number if np.isfinite(number) else None
            elif isinstance(value, Decimal):
                serialized[str(column)] = str(value)
            else:
                serialized[str(column)] = value if isinstance(value, (str, bool, int, float)) else str(value)
        records.append(serialized)
    return records


__all__ = [
    "ProjectedResultError",
    "create_projected_result",
    "delete_projected_result",
    "get_filtered_projected_result",
    "query_projected_result",
]


def snapshot_projected(owner, company, result_id=None):
    from copy import copy
    with _lock:
        result = get_projected_result(result_id, owner) if result_id else get_latest_projected_result(owner, company)
        if result.company_id != company:
            raise ProjectedResultError("Empresa incorrecta.", 403)
        return copy(result)
