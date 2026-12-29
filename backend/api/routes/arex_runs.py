"""API optativa y privada de ejecuciones recuperables en desarrollo."""
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response

from backend.schemas.arex import DashboardApproval, ProjectRunRequest
from backend.services import dashboard_intelligence as dashboards, model_registry as registry
from backend.services.consolidation import storage as snapshots
from backend.services.consolidation.analytics import engine
from backend.services.arex_agent import run_dashboards
from backend.security import get_current_user
from backend.services.arex_agent import project_runs as runs, storage
from backend.services.projected_settings import ProjectedSettingsError, verify_projected_company_write


router = APIRouter(prefix="/project-runs")
MESSAGES = {403: "Sin permiso para esta ejecución.", 404: "Proyecto o ejecución no disponible.",
            409: "Cambió la revisión o la solicitud. Actualiza el proyecto.",
            429: "Hay demasiadas ejecuciones pendientes. Termina o cancela una antes de continuar."}


@contextmanager
def _errors():
    try:
        yield
    except (runs.RunError, storage.StorageError, ProjectedSettingsError) as exc:
        raise HTTPException(exc.status_code, MESSAGES.get(exc.status_code, "Ejecución no disponible.")) from None


def _context(response: Response, company: UUID | None = Header(None, alias="X-AREX-Company"),
             user=Depends(get_current_user)):
    response.headers["Cache-Control"] = "private, no-store"
    cid = str(company) if company else None
    if runs.enabled() and cid:
        with _errors():
            verify_projected_company_write(user, cid)
    return user["id"], cid


@router.get("")
def list_runs(project_id: UUID, ctx=Depends(_context)):
    if not runs.enabled():
        return {"enabled": False, "runs": []}
    with _errors():
        return {"enabled": True, "dashboards": run_dashboards.enabled(), "runs": runs.recent(*ctx, str(project_id))}


@router.post("", status_code=202)
def start_run(body: ProjectRunRequest, response: Response, ctx=Depends(_context)):
    with _errors():
        rid, created = runs.create(*ctx, body)
        scheduled = runs.schedule(*ctx, rid) if created else False
        location = "/api/v1/arex/project-runs/" + rid
        response.headers["Location"] = location
        return dict(id=rid, location=location, created=created, scheduled=scheduled)


@router.get("/{rid}")
def get_run(rid: UUID, after: int = Query(0, ge=0, le=2147483647), ctx=Depends(_context)):
    with _errors():
        return runs.inspect_run(*ctx, str(rid), after)


@router.post("/{rid}/cancel")
def cancel_run(rid: UUID, ctx=Depends(_context)):
    with _errors():
        return {"status": runs.cancel(*ctx, str(rid))}


@router.post("/{rid}/resume", status_code=202)
def resume_run(rid: UUID, ctx=Depends(_context)):
    with _errors():
        task = runs.inspect_run(*ctx, str(rid))
        if not task["can_resume"]:
            raise runs.RunError()
        if not runs.schedule(*ctx, str(rid), resume=True):
            raise runs.RunError(429)
        return {"id": rid}


@contextmanager
def _publication_errors():
    try:
        yield
    except (runs.RunError, storage.StorageError, registry.ModelRegistryError, dashboards.DashboardIntelligenceError,
            engine.AnalyticsQueryError, snapshots.ConsolidationStorageError) as exc:
        status = exc.status_code
        message = {403: "Sin permiso para publicar en este ámbito.",
                   404: "Ejecución o publicación no disponible.",
                   422: "Selecciona como máximo 200 pares de familia y artículo para el tablero.",
                   409: "Revisa la versión, la aprobación y la conciliación de los indicadores."}
        raise HTTPException(status, message.get(status, "No se pudo verificar la publicación. Revisa el plan.")) from None
    except (KeyError, TypeError, ArithmeticError, ValueError):
        raise HTTPException(409, "No se pudo verificar la definición del tablero.") from None


@router.post("/{rid}/dashboard-preview")
def preview_dashboard(rid: UUID, ctx=Depends(_context)):
    with _publication_errors():
        return run_dashboards.preview(*ctx, str(rid))


@router.post("/{rid}/dashboard")
def publish_dashboard(rid: UUID, approval: DashboardApproval, ctx=Depends(_context)):
    with _publication_errors():
        return run_dashboards.publish(*ctx, str(rid), approval)
