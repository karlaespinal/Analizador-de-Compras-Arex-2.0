"""Punto de entrada FastAPI para AREX 2.0."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes.arex import router as arex_router
from backend.api.routes.legal import router as legal_router
from backend.api.routes.companies import router as companies_router
from backend.api.routes.consolidation import router as consolidation_router
from backend.api.routes.dashboard import router as dashboard_router
from backend.api.routes.data import router as data_router
from backend.api.routes.workspace import router as workspace_router
from backend.api.routes.drive import router as drive_router
from backend.api.routes.connectors import router as connectors_router, callback_router
from backend.api.routes.forecasting import router as forecasting_router
from backend.security import get_current_user
from backend.api.routes.privacy import router as privacy_router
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
from backend.services.arex_agent.storage import StorageError, request_id
from backend.services.arex_agent import request_trace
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


class NativeAssets(StaticFiles):
    """Restringe el servidor de desarrollo a los archivos públicos de la aplicación."""

    def lookup_path(self, path):
        full_path, stat = super().lookup_path(path)
        if stat is None:
            return "", None
        relative = Path(full_path).relative_to(FRONTEND_DIR).as_posix()
        if relative in {".", "index.html", "config.js", "favicon.ico"} or relative.startswith(("css/", "js/")):
            return full_path, stat
        return "", None


def create_app() -> FastAPI:
    app = FastAPI(
        lifespan=lifespan,
        title="AREX API",
        description="API inicial de la nueva plataforma AREX.",
        version="0.1.0",
    )

    @app.middleware("http")
    async def correlate_private_requests(request, call_next):
        if not request.url.path.startswith("/api/v1/") or request.url.path == "/api/v1/health":
            return await call_next(request)
        if request.url.path.rstrip("/") == "/api/v1/integrations/google/callback":
            request.state.google_query = request.query_params
            request.scope["query_string"] = b""
        ref = uuid4().hex
        token = request_id.set(ref)
        trace_token = request_trace.bind(ref)
        try:
            if request.url.path == "/api/v1/arex/chat/stream":
                request_trace.mark("request.received", "started", channel="chat")
            response = await call_next(request)
            response.headers["X-AREX-Request-ID"] = ref
            response.headers["Cache-Control"] = "private, no-store"
            request_trace.mark("http.response", "completed" if response.status_code < 400 else "failed",
                               http_status=response.status_code)
            if response.status_code >= 400:
                route = getattr(request.scope.get("route"), "path", "unknown")
                logging.getLogger(__name__).warning("request=%s method=%s route=%s status=%d",
                                                    ref, request.method, route, response.status_code)
            return response
        finally:
            request_trace.reset(trace_token)
            request_id.reset(token)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if request.url.path.startswith(("/api/v1/drive", "/api/v1/integrations/google", "/api/v1/connectors")):
            return JSONResponse({"detail": "Revisa la selección y los parámetros de Google Drive."}, status_code=422)
        if request.url.path.startswith("/api/v1/privacy/"):
            return JSONResponse({"detail": "Solicitud de privacidad no válida."}, status_code=422)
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
            expose_headers=["X-AREX-Request-ID", "X-AREX-Privacy", "Content-Disposition"],
        )
    if (FRONTEND_DIR / "legal" / "pagina.html").is_file():
        app.include_router(legal_router)
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(privacy_router, prefix="/api/v1")
    app.include_router(callback_router, prefix="/api/v1")
    business = [Depends(get_current_user)]
    for router in (
        arex_router, consolidation_router, model_registry_router, integration_router, data_router, workspace_router, dashboard_router, forecasting_router,
        live_router, projected_router, reports_router, sellers_router, drive_router, connectors_router,
    ):
        app.include_router(router, prefix="/api/v1", dependencies=[*business, Depends(bind_dataset_scope)])
    for router in (related_tables_router, preferences_router, companies_router):
        app.include_router(router, prefix="/api/v1", dependencies=business)
    if not (FRONTEND_DIR / "index.html").is_file():
        raise RuntimeError(f"No se encontró el frontend nativo de AREX: {FRONTEND_DIR}")
    # Mount al final para que /docs y todas las rutas /api/v1 mantengan prioridad.
    app.mount("/", NativeAssets(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
