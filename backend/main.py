"""Punto de entrada FastAPI para AREX 2.0."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes.arex import router as arex_router
from backend.api.routes.dashboard import router as dashboard_router
from backend.api.routes.data import router as data_router
from backend.api.routes.forecasting import router as forecasting_router
from backend.api.routes.health import router as health_router
from backend.api.routes.integration import router as integration_router
from backend.api.routes.live import router as live_router
from backend.api.routes.projected import router as projected_router
from backend.api.routes.preferences import router as preferences_router
from backend.api.routes.related_tables import router as related_tables_router
from backend.api.routes.reports import router as reports_router
from backend.api.routes.sellers import router as sellers_router
from backend.config import get_allowed_origins

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend" / "native"


def create_app() -> FastAPI:
    app = FastAPI(
        title="AREX API",
        description="API inicial de la nueva plataforma AREX.",
        version="0.1.0",
    )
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
    app.include_router(arex_router, prefix="/api/v1")
    app.include_router(integration_router, prefix="/api/v1")
    app.include_router(data_router, prefix="/api/v1")
    app.include_router(dashboard_router, prefix="/api/v1")
    app.include_router(forecasting_router, prefix="/api/v1")
    app.include_router(related_tables_router, prefix="/api/v1")
    app.include_router(live_router, prefix="/api/v1")
    app.include_router(projected_router, prefix="/api/v1")
    app.include_router(preferences_router, prefix="/api/v1")
    app.include_router(reports_router, prefix="/api/v1")
    app.include_router(sellers_router, prefix="/api/v1")
    if not (FRONTEND_DIR / "index.html").is_file():
        raise RuntimeError(f"No se encontró el frontend nativo de AREX: {FRONTEND_DIR}")
    # Mount al final para que /docs y todas las rutas /api/v1 mantengan prioridad.
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
