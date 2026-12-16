"""Comprobación de disponibilidad de la API."""

from fastapi import APIRouter

from backend.schemas.health import HealthResponse

router = APIRouter(tags=["sistema"])


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Indica que el proceso API responde; no prueba conexiones externas."""
    return HealthResponse(status="ok", service="arex-api", version="0.1.0")