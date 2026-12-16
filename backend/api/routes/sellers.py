"""API autenticada para el análisis de vendedores y proveedores."""

from fastapi import APIRouter, Depends, HTTPException

from backend.schemas.sellers import SellersAnalyzeRequest, SellersMappingRequest
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.related_tables import RelatedConnectionError
from backend.services.sellers import analyze_sellers, suggest_sellers_mapping

router = APIRouter(prefix="/sellers", tags=["sellers"])


@router.post("/mapping")
def suggest_mapping(
    request: SellersMappingRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    del current_user
    try:
        return suggest_sellers_mapping(request)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/analyze")
def analyze(
    request: SellersAnalyzeRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return analyze_sellers(request, current_user["id"])
    except (DataSessionError, RelatedConnectionError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="No se pudo analizar la fuente de vendedores o proveedores. Verifica los datos y permisos de lectura.",
        ) from exc
