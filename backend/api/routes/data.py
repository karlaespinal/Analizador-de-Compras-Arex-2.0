"""Endpoints del módulo Datos lineal."""

import json
from contextlib import ExitStack
import re
from threading import BoundedSemaphore
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi import Header
from fastapi.responses import JSONResponse, StreamingResponse

from backend.schemas.data_editor import DataEditorRequest, DataEditorResponse, DataEditorVersionRequest
from backend.schemas.data_lineal import DataExportRequest, DataQueryRequest, DataQueryResponse
from backend.schemas.data_preview import DataPreviewResponse
from backend.security import get_current_user
from backend.services.data_editor import (
    DataEditorConflict,
    apply_editor_operation,
    get_editor_state,
    reset_editor,
    undo_editor_operation,
)
from backend.services.data_preview import DataPreviewError, crear_vista_previa
from backend.services.dashboard import clear_dashboard_cache
from backend.services.integration import delete_owner_integration_sessions
from backend.services.projected_sessions import delete_owner_projected_results, snapshot_projected, ProjectedResultError
from backend.services.related_tables import delete_owner_connections
from backend.services.data_sessions import (
    DataSessionError,
    access_data_session,
    source_snapshot,
    request_data_deletion,
    delete_owner_data_sessions,
    matching_row_positions,
    track_upload,
    pin_data_session,
)
from core.carga import detectar_mapeo

_parsers = BoundedSemaphore(2)
router = APIRouter(prefix="/data", tags=["data"])


def _editor_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DataSessionError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, DataEditorConflict):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.post("/preview", response_model=DataPreviewResponse)
def upload_data_preview(
    file: UploadFile = File(...),
    company_id: str | None = Form(default=None),
    replace_dataset_id: str | None = Form(default=None),
    keep_result_id: str | None = Form(default=None, max_length=64),
    import_id: UUID | None = Form(default=None),
    sheet: str | None = Form(default=None),
    header_row: int = Form(default=1, ge=1, le=50),
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataPreviewResponse:
    """Lee una fuente autenticada y responde solo con metadatos y 100 filas de muestra."""
    if not _parsers.acquire(blocking=False):
        file.file.close()
        raise HTTPException(503, "Hay dos archivos en proceso. Inténtalo de nuevo en unos segundos.")
    try:
        key = str(import_id) if import_id else None
        with track_upload(current_user["id"], company_id, key), ExitStack() as pins:
            if keep_result_id:
                if replace_dataset_id:
                    raise HTTPException(422, "La fuente adicional no puede reemplazar el origen.")
                result = snapshot_projected(current_user["id"], company_id, keep_result_id)
                for source in (result.source_dataset, result.published_dataset_id):
                    if source:
                        pins.enter_context(pin_data_session(source, current_user["id"], company_id=company_id))
            payload = crear_vista_previa(
                replace_dataset_id=replace_dataset_id,
                import_id=key,
                company_id=company_id,
                filename=file.filename or "",
                content=file.file.read(20 * 1024 * 1024 + 1),
                sheet=sheet,
                header_row=header_row,
                owner_id=current_user["id"],
            )
    except (DataPreviewError, DataSessionError, ProjectedResultError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    finally:
        _parsers.release()
        file.file.close()
    return DataPreviewResponse(**payload)


@router.get("/sources")
def active_sources(current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    return source_snapshot(current_user["id"])


@router.delete("/sources", status_code=204)
def clear_user_sources(current_user: dict[str, str] = Depends(get_current_user)) -> Response:
    """Libera todas las fuentes temporales del usuario al cerrar sesión."""
    delete_owner_integration_sessions(current_user["id"])
    delete_owner_projected_results(current_user["id"])
    delete_owner_connections(current_user["id"])
    delete_owner_data_sessions(current_user["id"])
    clear_dashboard_cache(current_user["id"])
    return Response(status_code=204)


@router.post("/query", response_model=DataQueryResponse)
def query_data(
    request: DataQueryRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataQueryResponse:
    """Busca y pagina registros en el backend sin transferir la fuente completa."""
    try:
        with access_data_session(request.dataset_id, current_user["id"]) as session:
            positions = matching_row_positions(session.dataframe, request.search)
            total_rows = len(session.dataframe) if positions is None else len(positions)
            total_pages = (total_rows + request.page_size - 1) // request.page_size
            start = (request.page - 1) * request.page_size
            page_positions = slice(start, start + request.page_size) if positions is None else positions[start : start + request.page_size]
            page = session.dataframe.iloc[page_positions]
            records = json.loads(page.to_json(orient="records", date_format="iso", force_ascii=False))
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return DataQueryResponse(
        records=records,
        total_rows=total_rows,
        page=request.page,
        page_size=request.page_size,
        total_pages=total_pages,
        search=request.search,
    )


@router.get("/metadata/{dataset_id}", response_model=DataPreviewResponse)
def read_data_metadata(
    dataset_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataPreviewResponse:
    """Reconstruye metadatos de una fuente temporal activa sin transferirla completa."""
    try:
        with access_data_session(dataset_id, current_user["id"]) as session:
            dataframe = session.dataframe
            preview = json.loads(dataframe.head(100).to_json(orient="records", date_format="iso", force_ascii=False))
            return DataPreviewResponse(
                dataset_id=session.dataset_id,
                version=session.edit_version,
                filename=session.filename,
                rows=len(dataframe),
                columns=[str(column) for column in dataframe.columns],
                mapping=detectar_mapeo([str(column) for column in dataframe.columns]),
                preview=preview,
                sheets=[],
                selected_sheet=None,
                header_row=1,
                preview_limit=100,
                provenance=session.provenance,
            )
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post("/export")
def export_data(
    request: DataExportRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> StreamingResponse:
    """Exporta a CSV todas las filas coincidentes, en fragmentos y no solo la página visible."""
    pin = pin_data_session(request.dataset_id, current_user["id"], company_id=company_id)
    try:
        session = pin.__enter__()
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    class ExportResponse(StreamingResponse):
        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            finally:
                # Also runs if the connection fails before the first chunk.
                pin.__exit__(None, None, None)

    try:
        positions = matching_row_positions(session.dataframe, request.search)
        total_rows = len(session.dataframe) if positions is None else len(positions)

        def csv_chunks():
            if total_rows == 0:
                yield "\ufeff" + session.dataframe.iloc[:0].to_csv(index=False, lineterminator="\n")
                return
            for start in range(0, total_rows, 5_000):
                chunk_positions = slice(start, start + 5_000) if positions is None else positions[start : start + 5_000]
                chunk = session.dataframe.iloc[chunk_positions]
                content = chunk.to_csv(index=False, header=start == 0, lineterminator="\n")
                yield ("\ufeff" if start == 0 else "") + content

        stem = session.filename.rsplit(".", 1)[0]
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-") or "arex"
        return ExportResponse(
            csv_chunks(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_stem}_export.csv"'},
        )
    except Exception:
        pin.__exit__(None, None, None)
        raise


@router.delete("/{dataset_id}", status_code=204, responses={200: {}, 202: {}})
def clear_data_session(
    dataset_id: str,
    prefer: str | None = Header(default=None),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    """Borra la carga temporal propia; llamadas repetidas son idempotentes."""
    outcome = request_data_deletion(dataset_id, current_user["id"])
    if prefer == "return=representation":
        return JSONResponse({"status": outcome}, status_code=202 if outcome == "pending" else 200)
    return Response(status_code=204)


@router.get("/editor/{dataset_id}", response_model=DataEditorResponse)
def read_editor_state(
    dataset_id: str,
    search: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataEditorResponse:
    """Devuelve solo la página solicitada y el historial de la copia temporal."""
    try:
        return get_editor_state(
            dataset_id,
            current_user["id"],
            search=search,
            page=page,
            page_size=page_size,
        )
    except (DataSessionError, DataEditorConflict, ValueError) as exc:
        raise _editor_http_error(exc) from exc


@router.post("/editor/{dataset_id}/operations", response_model=DataEditorResponse)
def edit_data(
    dataset_id: str,
    request: DataEditorRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataEditorResponse:
    """Ejecuta una transformación heredada sobre la copia y registra el historial."""
    try:
        return apply_editor_operation(
            dataset_id,
            current_user["id"],
            request.operation,
            request.parameters,
            request.expected_version,
        )
    except (DataSessionError, DataEditorConflict, KeyError, TypeError, ValueError) as exc:
        raise _editor_http_error(exc) from exc


@router.post("/editor/{dataset_id}/undo", response_model=DataEditorResponse)
def undo_data_edit(
    dataset_id: str,
    request: DataEditorVersionRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataEditorResponse:
    try:
        return undo_editor_operation(dataset_id, current_user["id"], request.expected_version)
    except (DataSessionError, DataEditorConflict, ValueError) as exc:
        raise _editor_http_error(exc) from exc


@router.post("/editor/{dataset_id}/reset", response_model=DataEditorResponse)
def reset_data_edit(
    dataset_id: str,
    request: DataEditorVersionRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataEditorResponse:
    try:
        return reset_editor(dataset_id, current_user["id"], request.expected_version)
    except (DataSessionError, DataEditorConflict, ValueError) as exc:
        raise _editor_http_error(exc) from exc