"""Comprobación de disponibilidad de la API y diagnóstico local no sensible."""

import ipaddress
import os

from fastapi import APIRouter, HTTPException, Request, Response

from backend.schemas.health import HealthResponse

router = APIRouter(tags=["sistema"])
space_startup = None


@router.get("/health", response_model=HealthResponse)
def health_check(response: Response) -> HealthResponse:
    """Indica que el proceso API responde; no prueba conexiones externas."""
    response.headers["X-AREX-Data-Protocol"] = "import-v2"
    if space_startup:
        response.headers["X-AREX-Space-Startup"] = space_startup
    return HealthResponse(status="ok", service="arex-api", version="0.1.0")


@router.get("/arex/f6-local")
def local_arex_f6_status(request: Request) -> dict:
    """Diagnóstico sin credenciales ni datos, disponible únicamente por loopback en 8010."""
    client_host = request.client.host if request.client else ""
    try:
        is_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        is_loopback = False
    if (not is_loopback or request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or request.url.port != 8010):
        raise HTTPException(404, "No disponible.")

    from backend.services.arex_agent import semantic_discovery, semantic_memory, semantic_planner, modules
    from backend.services.arex_agent.registry import TOOLS
    from backend.services.consolidation.analytics import engine

    return {
        "environment": "local-loopback",
        "gate_enabled": os.getenv("AREX_F6_LOCAL") == "1",
        "planner_available": semantic_planner is not None,
        "discovery_available": semantic_discovery is not None,
        "analytics_engine_available": engine is not None,
        "tool_registry_available": modules is not None,
        "registered_tool_count": len(TOOLS),
        "conversation_memory": {
            "available": semantic_memory is not None,
            "scope": "proceso local; sin memoria compartida entre workers",
            "ttl_seconds": semantic_memory.TTL_SECONDS,
            "max_entries": semantic_memory.MAX_ENTRIES,
        },
        "provider_requirements": {
            "personal_api_key": True,
            "explicit_consent_per_request": True,
            "backend_executes_validated_queries": True,
        },
        "implemented_capabilities": [
            "planificación semántica y descubrimiento local",
            "medidas declarativas temporales y ejecución por el motor analítico",
            "gobernanza de medidas persistentes sujeta a permisos y aprobación",
            "memoria conversacional temporal",
        ],
        "scope_limitations": [
            "la conciliación independiente solo cubre las consultas actualmente compatibles",
            "la memoria no se comparte entre procesos Uvicorn",
            "la automatización general de modelado, transformaciones y orquestación multidominio está pendiente",
        ],
    }
