"""Endpoints del módulo Dashboard."""

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from backend.schemas.dashboard import DashboardAnalysisRequest, DashboardSummaryResponse
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.data_preview import DataPreviewError, MAX_UPLOAD_BYTES
from backend.services.dashboard import analizar_sesion_dashboard, crear_resumen_dashboard

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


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