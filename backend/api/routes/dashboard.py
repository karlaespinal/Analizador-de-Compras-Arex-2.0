"""Endpoints del módulo Dashboard."""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile

from backend.schemas.dashboard import DashboardAnalysisRequest, DashboardSummaryResponse
from backend.schemas.dashboard_intelligence import (
    PublishedDashboardDrillthroughRequest,
    PublishedDashboardQueryRequest,
    SavedDashboardCreateRequest,
    SavedDashboardUpdateRequest,
)
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.data_preview import DataPreviewError, MAX_UPLOAD_BYTES
from backend.services.dashboard import analizar_sesion_dashboard, crear_resumen_dashboard
from backend.services import dashboard_intelligence, model_registry
from backend.services.consolidation.analytics.engine import AnalyticsQueryError
from backend.services.projected_settings import (
    ProjectedSettingsError,
    verify_projected_company,
    verify_projected_company_write,
)

router = APIRouter(prefix="/dashboard", tags=["dashboard"])
logger = logging.getLogger(__name__)


def _authorize_company(current_user: dict[str, str], company_id: str | None, *, write: bool = False) -> None:
    if not company_id:
        return
    try:
        if write:
            verify_projected_company_write(current_user, company_id)
        else:
            verify_projected_company(current_user, company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _intelligence_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (dashboard_intelligence.DashboardIntelligenceError, model_registry.ModelRegistryError)):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, AnalyticsQueryError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, ProjectedSettingsError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    logger.error("Error interno atendiendo consulta de Dashboard: %s", type(exc).__name__)
    return HTTPException(status_code=500, detail="No fue posible completar la operación del Dashboard.")


@router.post("/analysis")
def dashboard_analysis(
    request: DashboardAnalysisRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    """Analiza la sesión de Datos lineal del usuario sin volver a cargar el archivo."""
    try:
        return analizar_sesion_dashboard(request, current_user["id"])
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/summary", response_model=DashboardSummaryResponse)
def dashboard_summary(
    file: UploadFile = File(...),
    sheet: str | None = Form(default=None),
    header_row: int = Form(default=1, ge=1, le=50),
    _current_user: dict[str, str] = Depends(get_current_user),
) -> DashboardSummaryResponse:
    """Calcula KPIs de inventario a partir de una fuente temporal autenticada."""
    try:
        payload = crear_resumen_dashboard(
            filename=file.filename or "",
            content=file.file.read(MAX_UPLOAD_BYTES + 1),
            sheet=sheet,
            header_row=header_row,
        )
    except DataPreviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    finally:
        file.file.close()
    return DashboardSummaryResponse(**payload)


@router.get("/models")
def dashboard_published_models(
    search: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=80),
    offset: int = Query(default=0, ge=0, le=50_000),
    limit: int = Query(default=25, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.list_published_models(
            current_user["id"], company_id, search=search, category=category, offset=offset, limit=limit,
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.get("/models/{model_id}/versions")
def dashboard_model_versions(
    model_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> list[dict]:
    _authorize_company(current_user, company_id)
    try:
        model = model_registry.get_model(str(model_id), current_user["id"], company_id)
        if model["status"] == "archived" or model["current_version"] is None:
            raise HTTPException(status_code=404, detail="El modelo no está disponible para nuevos análisis.")
        return model_registry.list_versions(str(model_id), current_user["id"], company_id)
    except (model_registry.ModelRegistryError, dashboard_intelligence.DashboardIntelligenceError) as exc:
        raise _intelligence_error(exc) from exc


@router.get("/models/{model_id}/versions/{version}")
def dashboard_model_context(
    model_id: UUID,
    version: int,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.published_context(
            str(model_id), version, current_user["id"], company_id,
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.post("/models/{model_id}/versions/{version}/query")
def dashboard_published_query(
    model_id: UUID,
    version: int,
    request: PublishedDashboardQueryRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.execute_published_query(
            str(model_id), version, current_user["id"], company_id,
            request.expected_snapshot_sha256, request.query.model_dump(mode="json"),
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.post("/models/{model_id}/versions/{version}/drillthrough")
def dashboard_published_drillthrough(
    model_id: UUID,
    version: int,
    request: PublishedDashboardDrillthroughRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.execute_published_drillthrough(
            str(model_id), version, current_user["id"], company_id, request.expected_snapshot_sha256,
            query=request.query.model_dump(mode="json"), measure_id=request.measure_id,
            dimension_keys=request.dimension_keys, columns=request.columns,
            offset=request.offset, limit=request.limit, search=request.search,
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.get("/saved")
def list_dashboard_definitions(
    model_id: UUID | None = None,
    version: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0, le=50_000),
    limit: int = Query(default=25, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.list_saved_dashboards(
            current_user["id"], company_id,
            model_id=str(model_id) if model_id else None, version=version, offset=offset, limit=limit,
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.post("/saved", status_code=201)
def create_dashboard_definition(
    request: SavedDashboardCreateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id, write=True)
    try:
        return dashboard_intelligence.create_saved_dashboard(
            current_user["id"], company_id, name=request.name, model_id=str(request.model_id),
            version=request.version, expected_snapshot_sha256=request.expected_snapshot_sha256,
            definition=request.definition.model_dump(mode="json"),
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.get("/saved/{dashboard_id}")
def get_dashboard_definition(
    dashboard_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id)
    try:
        return dashboard_intelligence.get_saved_dashboard(str(dashboard_id), current_user["id"], company_id)
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.put("/saved/{dashboard_id}")
def update_dashboard_definition(
    dashboard_id: UUID,
    request: SavedDashboardUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    _authorize_company(current_user, company_id, write=True)
    try:
        return dashboard_intelligence.update_saved_dashboard(
            str(dashboard_id), current_user["id"], company_id,
            expected_revision=request.expected_revision, name=request.name, model_id=str(request.model_id),
            version=request.version, expected_snapshot_sha256=request.expected_snapshot_sha256,
            definition=request.definition.model_dump(mode="json"),
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc


@router.delete("/saved/{dashboard_id}", status_code=204)
def delete_dashboard_definition(
    dashboard_id: UUID,
    expected_revision: int = Query(ge=1),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> None:
    _authorize_company(current_user, company_id, write=True)
    try:
        dashboard_intelligence.delete_saved_dashboard(
            str(dashboard_id), current_user["id"], company_id, expected_revision,
        )
    except Exception as exc:
        raise _intelligence_error(exc) from exc