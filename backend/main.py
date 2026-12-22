"""Punto de entrada FastAPI para AREX 2.0."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes.arex import router as arex_router
from backend.api.routes.companies import router as companies_router
from backend.api.routes.consolidation import router as consolidation_router
from backend.api.routes.dashboard import router as dashboard_router
from backend.api.routes.data import router as data_router
from backend.api.routes.forecasting import router as forecasting_router
from backend.api.routes.health import router as health_router
from backend.api.routes.integration import router as integration_router
from backend.api.routes.live import router as live_router
from backend.api.routes.model_registry import router as model_registry_router
from backend.api.routes.projected import router as projected_router
from backend.api.routes.preferences import router as preferences_router
from backend.api.routes.related_tables import router as related_tables_router
from backend.api.routes.reports import router as reports_router
from backend.api.routes.sellers import router as sellers_router
from fastapi.responses import JSONResponse
from backend.services.arex_agent.storage import StorageError
from backend.config import get_allowed_origins
from backend.dataset_access import bind_dataset_scope
from backend.services.data_sessions import purge_expired_sessions
from backend.services.consolidation.projects import purge_expired_projects
from backend.services.integration import purge_expired_integration_sessions
from backend.services.projected_sessions import purge_expired_projected_results
from backend.services.related_tables import purge_expired_connections

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend" / "native"


def _purge_temporary_resources() -> None:
    for purge in (purge_expired_sessions, purge_expired_integration_sessions,
                  purge_expired_projected_results, purge_expired_connections, purge_expired_projects):
        try:
            purge()
        except Exception:
            logging.getLogger(__name__).exception("Error en limpieza temporal %s", purge.__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async def sweep():
        while True:
            await asyncio.sleep(60)
            await asyncio.to_thread(_purge_temporary_resources)

    cleaner = asyncio.create_task(sweep())
    try:
        yield
    finally:
        cleaner.cancel()
        with suppress(asyncio.CancelledError):
            await cleaner


def create_app() -> FastAPI:
    app = FastAPI(
        lifespan=lifespan,
        title="AREX API",
        description="API inicial de la nueva plataforma AREX.",
        version="0.1.0",
    )
    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if request.url.path.startswith("/api/v1/arex/"):
            return JSONResponse({"detail": "Solicitud de AREX no válida. Revisa los campos."}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(StorageError)
    async def storage_error(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    allowed_origins = get_allowed_origins()
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=False,
            allow_methods=["DELETE", "GET", "PATCH", "POST", "PUT"],
            allow_headers=["*"],
        )
    app.include_router(health_router, prefix="/api/v1")
    for router in (
        arex_router, consolidation_router, model_registry_router, integration_router, data_router, dashboard_router, forecasting_router,
        live_router, projected_router, reports_router, sellers_router,
    ):
        app.include_router(router, prefix="/api/v1", dependencies=[Depends(bind_dataset_scope)])
    app.include_router(related_tables_router, prefix="/api/v1")
    app.include_router(preferences_router, prefix="/api/v1")
    app.include_router(companies_router, prefix="/api/v1")
    if not (FRONTEND_DIR / "index.html").is_file():
        raise RuntimeError(f"No se encontró el frontend nativo de AREX: {FRONTEND_DIR}")
    # Mount al final para que /docs y todas las rutas /api/v1 mantengan prioridad.
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
