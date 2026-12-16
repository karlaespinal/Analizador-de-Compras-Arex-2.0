"""Sesiones temporales y operaciones web sobre el motor de integración heredado."""

from __future__ import annotations

import json
import re
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from typing import Iterator
from uuid import uuid4

import pandas as pd

from backend.schemas.integration import IntegrationOperationRequest
from backend.services.data_sessions import DataSessionError, create_data_session, delete_data_session
from core.carga import detectar_mapeo
from core.integracion_datos import (
    EXTENSIONES_INTEGRACION,
    analizar_conectores,
    exportar_excel_integracion,
    integrar_archivos,
    leer_archivo_integracion,
    listar_hojas_archivo,
)

SESSION_TTL_SECONDS = 15 * 60
MAX_FILES_PER_SESSION = 10
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_SESSION_MEMORY_BYTES = 192 * 1024 * 1024
MAX_RESULT_MEMORY_BYTES = 64 * 1024 * 1024
MAX_CACHED_MEMORY_BYTES = 512 * 1024 * 1024
MAX_ACTIVE_SESSIONS = 8
MAX_USER_SESSIONS = 2
MAX_RESULT_ROWS = 1_000_000
_PREVIEW_ROWS = 15


class IntegrationSessionError(ValueError):
    """Error seguro al crear o consultar una sesión temporal de integración."""

    def __init__(self, detail: str, status_code: int = 404) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class IntegrationSource:
    source_id: str
    filename: str
    content: bytes
    sheets: list[str]
    sheet: str | None
    header_row: int
    dataframe: pd.DataFrame


@dataclass
class IntegrationSession:
    integration_id: str
    owner_id: str
    sources: list[IntegrationSource]
    expires_at: float
    memory_bytes: int
    result: pd.DataFrame | None = None
    result_filename: str = "integracion_arex"
    result_method: str = "left"
    published_dataset_id: str | None = None
    company_id: str | None = None
    version: int = 0
    active_operations: int = 0
    pending_delete: bool = False
    delete_published_on_close: bool = False
    lock: RLock = field(default_factory=RLock, repr=False)


_sessions: OrderedDict[str, IntegrationSession] = OrderedDict()
_lock = RLock()


def _dataframe_bytes(dataframe: pd.DataFrame) -> int:
    return int(dataframe.memory_usage(index=True, deep=True).sum())


def _session_bytes(
    sources: list[IntegrationSource], result: pd.DataFrame | None,
) -> int:
    return sum(len(source.content) + _dataframe_bytes(source.dataframe) for source in sources) + (
        _dataframe_bytes(result) if result is not None else 0
    )


def _cached_bytes() -> int:
    return sum(session.memory_bytes for session in _sessions.values())


def _remove_expired(now: float) -> None:
    expired = [
        key for key, session in _sessions.items()
        if session.expires_at <= now and session.active_operations == 0
    ]
    for key in expired:
        _sessions.pop(key, None)


def purge_expired_integration_sessions() -> int:
    with _lock:
        before = len(_sessions)
        _remove_expired(monotonic())
        return before - len(_sessions)


@contextmanager
def _access(integration_id: str, owner_id: str) -> Iterator[IntegrationSession]:
    now = monotonic()
    with _lock:
        _remove_expired(now)
        session = _sessions.get(integration_id)
        if session is None or session.owner_id != owner_id or session.pending_delete:
            raise IntegrationSessionError("La integración temporal no existe o ha vencido.")
        session.active_operations += 1
        session.expires_at = now + SESSION_TTL_SECONDS
        _sessions.move_to_end(integration_id)
    published_to_delete = None
    try:
        with session.lock:
            with _lock:
                if _sessions.get(integration_id) is not session or session.owner_id != owner_id:
                    raise IntegrationSessionError("La integración temporal no existe o ha vencido.")
            yield session
    finally:
        with _lock:
            session.active_operations -= 1
            if session.pending_delete and session.active_operations == 0:
                _sessions.pop(integration_id, None)
                if session.delete_published_on_close:
                    published_to_delete = session.published_dataset_id
            else:
                session.expires_at = monotonic() + SESSION_TTL_SECONDS
        if published_to_delete:
            delete_data_session(published_to_delete, owner_id, company_id=session.company_id)


def _commit_memory(session: IntegrationSession, new_bytes: int) -> None:
    if new_bytes > MAX_SESSION_MEMORY_BYTES:
        raise IntegrationSessionError(
            "La sesión de integración supera el límite temporal de memoria; reduce el tamaño de las fuentes.",
            413,
        )
    with _lock:
        cached_bytes = _cached_bytes() - session.memory_bytes + new_bytes
        if cached_bytes > MAX_CACHED_MEMORY_BYTES:
            raise IntegrationSessionError(
                "El espacio temporal de análisis está ocupado. Espera unos minutos e intenta de nuevo.",
                503,
            )
        session.memory_bytes = new_bytes


def _source_frame(content: bytes, filename: str, sheet: str | None, header_row: int) -> pd.DataFrame:
    try:
        return leer_archivo_integracion(content, filename, sheet, header_row)
    except Exception as exc:
        raise IntegrationSessionError(f"No se pudo leer {filename}: {exc}", 422) from exc


def _source_payload(source: IntegrationSource) -> dict:
    preview = json.loads(
        source.dataframe.head(_PREVIEW_ROWS).to_json(
            orient="records", date_format="iso", force_ascii=False,
        ),
    )
    return {
        "source_id": source.source_id,
        "filename": source.filename,
        "sheets": source.sheets,
        "sheet": source.sheet,
        "header_row": source.header_row,
        "rows": len(source.dataframe),
        "columns": [str(column) for column in source.dataframe.columns],
        "preview": preview,
    }


def _session_payload(session: IntegrationSession) -> dict:
    return {
        "integration_id": session.integration_id,
        "sources": [_source_payload(source) for source in session.sources],
    }


def create_integration_session(owner_id: str, uploads: list[tuple[str, bytes]], company_id: str | None = None) -> dict:
    if len(uploads) < 2:
        raise IntegrationSessionError("Carga al menos dos archivos para comenzar la integración.", 422)
    if len(uploads) > MAX_FILES_PER_SESSION:
        raise IntegrationSessionError(f"Se admiten hasta {MAX_FILES_PER_SESSION} archivos por integración.", 422)

    total_upload_bytes = 0
    sources = []
    for filename, content in uploads:
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension not in EXTENSIONES_INTEGRACION:
            raise IntegrationSessionError(
                f"Formato no compatible para {filename}. Usa Excel o CSV.", 422,
            )
        if len(content) > MAX_FILE_BYTES:
            raise IntegrationSessionError("Cada archivo debe ocupar como máximo 20 MB.", 413)
        total_upload_bytes += len(content)
        if total_upload_bytes > MAX_UPLOAD_BYTES:
            raise IntegrationSessionError("El conjunto de archivos supera el límite de carga de 50 MB.", 413)
        try:
            sheets = listar_hojas_archivo(content, filename)
        except Exception as exc:
            raise IntegrationSessionError(f"No se pudieron leer las hojas de {filename}: {exc}", 422) from exc
        sheet = sheets[0] if extension != "csv" and sheets else None
        dataframe = _source_frame(content, filename, sheet, 1)
        sources.append(IntegrationSource(
            source_id=str(uuid4()),
            filename=filename,
            content=content,
            sheets=sheets,
            sheet=sheet,
            header_row=1,
            dataframe=dataframe,
        ))

    memory_bytes = _session_bytes(sources, None)
    if memory_bytes > MAX_SESSION_MEMORY_BYTES:
        raise IntegrationSessionError("Los archivos leídos superan el límite de memoria temporal de la sesión.", 413)

    now = monotonic()
    session = IntegrationSession(
        integration_id=str(uuid4()),
        owner_id=owner_id,
        sources=sources, company_id=company_id,
        expires_at=now + SESSION_TTL_SECONDS,
        memory_bytes=memory_bytes,
    )
    with _lock:
        _remove_expired(now)
        user_sessions = sum(item.owner_id == owner_id for item in _sessions.values())
        if user_sessions >= MAX_USER_SESSIONS or len(_sessions) >= MAX_ACTIVE_SESSIONS:
            raise IntegrationSessionError(
                "El espacio temporal de integración está ocupado. Espera unos minutos e intenta de nuevo.",
                503,
            )
        if _cached_bytes() + memory_bytes > MAX_CACHED_MEMORY_BYTES:
            raise IntegrationSessionError("El espacio temporal de integración está ocupado.", 503)
        _sessions[session.integration_id] = session
    return _session_payload(session)


def get_integration_session(integration_id: str, owner_id: str) -> dict:
    with _access(integration_id, owner_id) as session:
        return _session_payload(session)


def read_integration_source(
    integration_id: str,
    owner_id: str,
    source_id: str,
    sheet: str | None,
    header_row: int,
) -> dict:
    with _access(integration_id, owner_id) as session:
        source = next((item for item in session.sources if item.source_id == source_id), None)
        if source is None:
            raise IntegrationSessionError("La fuente no existe dentro de esta integración.")
        if source.filename.rsplit(".", 1)[-1].lower() == "csv":
            sheet = None
        elif sheet not in source.sheets:
            raise IntegrationSessionError("La hoja seleccionada no pertenece al archivo.", 422)

        dataframe = _source_frame(source.content, source.filename, sheet, header_row)
        previous_frame, previous_sheet, previous_header, previous_result = (
            source.dataframe, source.sheet, source.header_row, session.result,
        )
        source.dataframe = dataframe
        source.sheet = sheet
        source.header_row = header_row
        session.result = None
        try:
            _commit_memory(session, _session_bytes(session.sources, None))
        except Exception:
            source.dataframe, source.sheet, source.header_row = previous_frame, previous_sheet, previous_header
            session.result = previous_result
            raise
        session.version += 1
        return _source_payload(source)


def _configured_sources(
    session: IntegrationSession,
    request: IntegrationOperationRequest,
) -> tuple[IntegrationSource, list[tuple[IntegrationSource, dict]]]:
    by_id = {source.source_id: source for source in session.sources}
    principal = by_id.get(request.principal_source_id)
    if principal is None:
        raise IntegrationSessionError("Selecciona una fuente principal de esta sesión.", 422)
    expected = set(by_id) - {principal.source_id}
    if {item.source_id for item in request.sources} != expected:
        raise IntegrationSessionError("Configura exactamente una relación por cada archivo secundario.", 422)

    configured = []
    for item in request.sources:
        source = by_id[item.source_id]
        connector_pairs = [(pair.principal_column, pair.source_column) for pair in item.connectors]
        if any(left not in principal.dataframe.columns for left, _ in connector_pairs):
            raise IntegrationSessionError("Un campo conector no existe en el archivo principal.", 422)
        if any(right not in source.dataframe.columns for _, right in connector_pairs):
            raise IntegrationSessionError(f"Un campo conector no existe en {source.filename}.", 422)
        if any(column not in source.dataframe.columns for column in item.columns):
            raise IntegrationSessionError(f"Una columna seleccionada no existe en {source.filename}.", 422)
        configured.append((source, {
            "nombre": source.filename,
            "df": source.dataframe,
            "conectores": connector_pairs,
            "columnas": item.columns,
            "duplicados": item.duplicate_policy,
        }))
    return principal, configured


def diagnose_integration(
    integration_id: str,
    owner_id: str,
    request: IntegrationOperationRequest,
) -> list[dict]:
    with _access(integration_id, owner_id) as session:
        principal, configured = _configured_sources(session, request)
        diagnostics = []
        for source, config in configured:
            item = analizar_conectores(
                principal.dataframe,
                source.dataframe,
                config["conectores"],
                normalizar=request.normalize,
                metodo=request.method,
                modo_duplicados=config["duplicados"],
            )
            diagnostics.append({"source_id": source.source_id, "archivo": source.filename, **item})
        return diagnostics


def _estimated_row_bytes(dataframe: pd.DataFrame) -> float:
    return _dataframe_bytes(dataframe) / max(len(dataframe), 1)


def execute_integration(
    integration_id: str,
    owner_id: str,
    request: IntegrationOperationRequest,
    page: int = 1,
    page_size: int = 100,
) -> dict:
    with _access(integration_id, owner_id) as session:
        principal, configured = _configured_sources(session, request)
        result = principal.dataframe.copy(deep=False)
        for source, config in configured:
            diagnostic = analizar_conectores(
                result,
                source.dataframe,
                config["conectores"],
                normalizar=request.normalize,
                metodo=request.method,
                modo_duplicados=config["duplicados"],
            )
            estimated_rows = diagnostic["filas_estimadas"]
            if estimated_rows > MAX_RESULT_ROWS:
                raise IntegrationSessionError(
                    "La unión podría producir más de un millón de filas. Reduce duplicados o revisa los conectores.",
                    413,
                )
            right_columns = list(dict.fromkeys(
                [right for _, right in config["conectores"]] + config["columnas"],
            ))
            estimated_bytes = estimated_rows * (
                _estimated_row_bytes(result)
                + _estimated_row_bytes(source.dataframe.loc[:, right_columns])
            ) * 1.25
            if estimated_bytes > MAX_RESULT_MEMORY_BYTES:
                raise IntegrationSessionError(
                    "La unión estimada supera 64 MB en memoria; reduce columnas o filas antes de continuar.",
                    413,
                )
            try:
                result = integrar_archivos(
                    result,
                    [config],
                    metodo=request.method,
                    normalizar=request.normalize,
                )
            except Exception as exc:
                raise IntegrationSessionError(str(exc), 422) from exc

        actual_bytes = _dataframe_bytes(result)
        if len(result) > MAX_RESULT_ROWS or actual_bytes > MAX_RESULT_MEMORY_BYTES:
            raise IntegrationSessionError("El resultado supera los límites de filas o memoria permitidos.", 413)
        _commit_memory(session, _session_bytes(session.sources, result))
        session.version += 1
        session.result = result
        session.result_method = request.method
        session.result_filename = "integracion_arex"
        return _result_page(session, page, page_size)


def _result_page(session: IntegrationSession, page: int, page_size: int) -> dict:
    dataframe = session.result
    if dataframe is None:
        raise IntegrationSessionError("Ejecuta la integración para preparar una vista previa.", 409)
    total_rows = len(dataframe)
    total_pages = max(1, (total_rows + page_size - 1) // page_size)
    start = (page - 1) * page_size
    records = json.loads(
        dataframe.iloc[start : start + page_size].to_json(
            orient="records", date_format="iso", force_ascii=False,
        ),
    )
    return {
        "rows": total_rows,
        "columns": [str(column) for column in dataframe.columns],
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "records": records,
        "filename": session.result_filename,
        "method": session.result_method,
    }


def get_integration_result_page(
    integration_id: str,
    owner_id: str,
    page: int,
    page_size: int,
) -> dict:
    with _access(integration_id, owner_id) as session:
        return _result_page(session, page, page_size)


def publish_integration_result(integration_id: str, owner_id: str) -> dict:
    """Publica el resultado integrado como fuente temporal de Datos lineal."""
    with _access(integration_id, owner_id) as session:
        if session.result is None:
            raise IntegrationSessionError("Ejecuta la integración antes de publicar su resultado.", 409)
        filename = f"{session.result_filename}.csv"
        dataframe = session.result
        payload = {
            "filename": filename,
            "rows": len(dataframe),
            "columns": [str(column) for column in dataframe.columns],
            "mapping": detectar_mapeo([str(column) for column in dataframe.columns]),
            "preview": json.loads(dataframe.head(100).to_json(orient="records", date_format="iso", force_ascii=False)),
            "sheets": [],
            "selected_sheet": None,
            "header_row": 1,
            "preview_limit": 100,
        }
        try:
            try:
                dataset_id = create_data_session(
                    owner_id, filename, session.result, session.company_id,
                    replace_dataset_id=session.published_dataset_id,
                )
            except DataSessionError as exc:
                if exc.status_code != 404:
                    raise
                dataset_id = create_data_session(owner_id, filename, session.result, session.company_id)
        except DataSessionError as exc:
            raise IntegrationSessionError(exc.detail, exc.status_code) from exc
        session.published_dataset_id = dataset_id
        return {**payload, "dataset_id": dataset_id}


def export_integration_result(integration_id: str, owner_id: str, file_format: str) -> tuple[bytes, str, str]:
    with _access(integration_id, owner_id) as session:
        if session.result is None:
            raise IntegrationSessionError("Ejecuta la integración antes de exportar.", 409)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", session.result_filename).strip("._-") or "integracion_arex"
        if file_format == "xlsx":
            content = exportar_excel_integracion(session.result)
            return content, f"{stem}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if file_format == "csv":
            content = session.result.to_csv(index=False, lineterminator="\n").encode("utf-8-sig")
            return content, f"{stem}.csv", "text/csv; charset=utf-8"
        raise IntegrationSessionError("Formato de exportación no compatible.", 422)


def delete_integration_session(integration_id: str, owner_id: str) -> bool:
    with _lock:
        session = _sessions.get(integration_id)
        if session is None or session.owner_id != owner_id:
            return False
        if session.active_operations:
            session.pending_delete = True
        else:
            _sessions.pop(integration_id, None)
    return True


def delete_owner_integration_sessions(owner_id: str) -> int:
    """Limpia sesiones y resultados publicados al cerrar la sesión autenticada."""
    published_to_delete = []
    with _lock:
        targets = [session for session in _sessions.values() if session.owner_id == owner_id]
        for session in targets:
            if session.active_operations:
                session.pending_delete = True
                session.delete_published_on_close = True
            else:
                _sessions.pop(session.integration_id, None)
                if session.published_dataset_id:
                    published_to_delete.append((session.published_dataset_id, session.company_id))
    if published_to_delete:
        for dataset_id, company_id in published_to_delete:
            delete_data_session(dataset_id, owner_id, company_id=company_id)
    return len(targets)