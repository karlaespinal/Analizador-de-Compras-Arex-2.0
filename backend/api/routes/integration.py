"""API autenticada para integrar archivos tabulares."""

from fastapi import APIRouter, Depends, Form, File, HTTPException, Query, Response, UploadFile

from backend.schemas.integration import (
    IntegrationAnalysisResponse,
    IntegrationOperationRequest,
    IntegrationResultResponse,
    IntegrationSessionResponse,
    IntegrationSourceReadRequest,
    IntegrationSourceResponse,
)
from backend.schemas.data_preview import DataPreviewResponse
from backend.security import get_current_user
from backend.services.integration import (
    MAX_FILE_BYTES,
    MAX_FILES_PER_SESSION,
    MAX_UPLOAD_BYTES,
    IntegrationSessionError,
    create_integration_session,
    delete_integration_session,
    diagnose_integration,
    execute_integration,
    export_integration_result,
    get_integration_result_page,
    get_integration_session,
    publish_integration_result,
    read_integration_source,
)

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _http_error(exc: IntegrationSessionError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.post("/sessions", response_model=IntegrationSessionResponse, status_code=201)
def create_session(
    files: list[UploadFile] = File(...),
    company_id: str | None = Form(default=None),
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationSessionResponse:
    uploads = []
    total_bytes = 0
    try:
        if company_id:
            from backend.services.projected_settings import verify_projected_company, ProjectedSettingsError
            try:
                verify_projected_company(current_user, company_id)
            except ProjectedSettingsError as exc:
                raise HTTPException(exc.status_code, exc.detail) from exc
        if len(files) > MAX_FILES_PER_SESSION:
            raise IntegrationSessionError(f"Se admiten hasta {MAX_FILES_PER_SESSION} archivos por integración.", 422)
        for file in files:
            content = file.file.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                raise IntegrationSessionError("Cada archivo debe ocupar como máximo 20 MB.", 413)
            total_bytes += len(content)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise IntegrationSessionError("El conjunto de archivos supera el límite de carga de 50 MB.", 413)
            uploads.append((file.filename or "", content))
        return IntegrationSessionResponse(**create_integration_session(current_user["id"], uploads, company_id))
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc
    finally:
        for file in files:
            file.file.close()


@router.get("/sessions/{integration_id}", response_model=IntegrationSessionResponse)
def read_session(
    integration_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationSessionResponse:
    try:
        return IntegrationSessionResponse(**get_integration_session(integration_id, current_user["id"]))
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc


@router.patch(
    "/sessions/{integration_id}/sources/{source_id}",
    response_model=IntegrationSourceResponse,
)
def update_source_reading(
    integration_id: str,
    source_id: str,
    request: IntegrationSourceReadRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationSourceResponse:
    try:
        result = read_integration_source(
            integration_id,
            current_user["id"],
            source_id,
            request.sheet,
            request.header_row,
        )
        return IntegrationSourceResponse(**result)
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc


@router.post("/sessions/{integration_id}/diagnose", response_model=IntegrationAnalysisResponse)
def diagnose_session(
    integration_id: str,
    request: IntegrationOperationRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationAnalysisResponse:
    try:
        return IntegrationAnalysisResponse(
            diagnostics=diagnose_integration(integration_id, current_user["id"], request),
        )
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/sessions/{integration_id}/execute", response_model=IntegrationResultResponse)
def execute_session(
    integration_id: str,
    request: IntegrationOperationRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationResultResponse:
    try:
        return IntegrationResultResponse(**execute_integration(integration_id, current_user["id"], request))
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/sessions/{integration_id}/result", response_model=IntegrationResultResponse)
def read_result_page(
    integration_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    current_user: dict[str, str] = Depends(get_current_user),
) -> IntegrationResultResponse:
    try:
        return IntegrationResultResponse(**get_integration_result_page(
            integration_id, current_user["id"], page, page_size,
        ))
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc


@router.post("/sessions/{integration_id}/publish", response_model=DataPreviewResponse)
def publish_session_result(
    integration_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataPreviewResponse:
    try:
        return DataPreviewResponse(**publish_integration_result(integration_id, current_user["id"]))
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc


@router.get("/sessions/{integration_id}/export")
def export_result(
    integration_id: str,
    file_format: str = Query(alias="format", pattern="^(csv|xlsx)$"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        content, filename, media_type = export_integration_result(
            integration_id, current_user["id"], file_format,
        )
    except IntegrationSessionError as exc:
        raise _http_error(exc) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/sessions/{integration_id}", status_code=204)
def clear_session(
    integration_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    delete_integration_session(integration_id, current_user["id"])
    return Response(status_code=204)