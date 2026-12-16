"""Comprobación de disponibilidad de la API."""

from fastapi import APIRouter, Response

from backend.schemas.health import HealthResponse

router = APIRouter(tags=["sistema"])


@router.get("/health", response_model=HealthResponse)
def health_check(response: Response) -> HealthResponse:
    """Indica que el proceso API responde; no prueba conexiones externas."""
    response.headers["X-AREX-Data-Protocol"] = "import-v2"
    return HealthResponse(status="ok", service="arex-api", version="0.1.0")