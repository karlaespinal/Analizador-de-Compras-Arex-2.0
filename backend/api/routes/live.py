"""API autenticada para el monitor comercial En vivo."""

from fastapi import APIRouter, Depends, HTTPException

from backend.schemas.live import LiveAnalysisRequest
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.live import analyze_live
from backend.services.related_tables import RelatedConnectionError

router = APIRouter(prefix="/live", tags=["live"])


@router.post("/analyze")
def run_live_analysis(
    request: LiveAnalysisRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return analyze_live(request, current_user["id"])
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except RelatedConnectionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="No se pudo consultar o analizar la fuente. Verifica los datos y permisos de lectura.",
        ) from exc