"""Endpoints autenticados para búsqueda y pronóstico de ventas."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Header, Query

from backend.services import predictive_context, predictive_registry
from backend.services.projected_procurement import _consumable, _source_metadata
from backend.services.projected_settings import verify_projected_company, verify_projected_company_write
from backend.schemas.predictive import PredictiveRequest

from backend.api.routes.arex import allow_arex_request
from backend.services.arex_agent import providers
from backend.schemas.forecasting import ForecastAnalysisRequest, ForecastSearchRequest
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.forecasting import analizar_pronostico, buscar_opciones_pronostico
from backend.services.arex import interpretar_pronostico_arex

router = APIRouter(prefix="/dashboard/forecast", tags=["forecasting"])


@router.post("/search")
def search_forecast_options(
    request: ForecastSearchRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return buscar_opciones_pronostico(request, current_user["id"])
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("")
def forecast_sales(
    request: ForecastAnalysisRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return analizar_pronostico(request, current_user["id"])
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/interpretation")
def interpret_forecast(
    request: ForecastAnalysisRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    targets = providers.settings(current_user["id"]).targets()
    if not targets:
        raise HTTPException(status_code=503, detail="AREX no está configurado para interpretación.")
    if not allow_arex_request(current_user["id"]):
        raise HTTPException(status_code=429, detail="Límite de solicitudes de AREX alcanzado. Espera un minuto.")
    try:
        result = analizar_pronostico(request, current_user["id"])
        statistics = result["statistics"]
        context = {
            "nivel": result["level"],
            "comportamiento": statistics["comportamiento"],
            "direccion": statistics.get("direccion"),
            "metodo_utilizado": result["selected_method_label"],
            "metodo_automatico": result["automatic_method_label"],
            "criterio_automatico": result["selection_criterion"],
            "comparacion_disponible": result["automatic_method_label"] is not None,
            "pronostico_disponible": bool(result["forecast"]),
            "precision_disponible": result["kpis"]["precision_wape"] is not None,
            "variacion_reciente": statistics.get("variacion_ultimo_periodo"),
            "variacion_historica": statistics.get("variacion_total"),
            "coeficiente_variacion": statistics.get("coeficiente_variacion"),
            "promedio_historico": result["kpis"].get("promedio_mensual"),
            "ventas_historicas": result["kpis"].get("ventas_12_periodos"),
            "pronostico_proximo_periodo": result["kpis"].get("pronostico_proximo_mes"),
            "mae_validacion": result["kpis"].get("mae_validacion"),
            "wape_validacion": result["kpis"].get("precision_wape"),
            "forecast_bias": result["kpis"].get("forecast_bias"),
        }
        for index, target in enumerate(targets):
            try:
                interpretation = interpretar_pronostico_arex(context, target.key, target.model, target.name)
                break
            except Exception as exc:
                if index + 1 == len(targets) or not providers.retryable(exc):
                    raise
        if not interpretation:
            raise HTTPException(status_code=502, detail="AREX no generó una interpretación cualitativa verificable.")
        return {"interpretation": interpretation, "source": "arex", "provider": target.label}
    except DataSessionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except (TypeError, ValueError, KeyError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="No se pudo completar la interpretación de AREX.") from exc


def _published(user, company, action, write=False):
    try:
        if company:
            verify = verify_projected_company_write if write else verify_projected_company
            verify(user, company)
        return action(user["id"], company)
    except ValueError as exc:
        raise HTTPException(getattr(exc, "status_code", 422), str(exc)) from exc


@router.get("/predictive/context")
def context(model_id: UUID, version: int, source_id: UUID, snapshot: str = Query(pattern="^[0-9a-f]{64}$"),
            company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    def resolve(owner, scope):
        model = _consumable(str(model_id), version, owner, scope, snapshot)
        source = _source_metadata(model, str(source_id))
        return {"roles": list(predictive_context.ALIASES),
                "suggestions": predictive_context.suggest(source, model["catalog"]),
                "calendar": model["catalog"].get("calendar"),
                "quality": model["published"].get("validation", {}).get("quality")}
    return _published(user, company, resolve)


@router.post("/predictive/preview")
def preview(request: PredictiveRequest, company: str | None = Header(None, alias="X-AREX-Company"),
            user=Depends(get_current_user)):
    return _published(user, company, lambda owner, scope: predictive_context.execute(request, owner, scope, True))


@router.post("/predictive/runs")
def create_run(request: PredictiveRequest, company: str | None = Header(None, alias="X-AREX-Company"),
               user=Depends(get_current_user)):
    return _published(user, company, lambda owner, scope: predictive_registry.run(request, owner, scope), True)


@router.get("/predictive/runs")
def runs(model_id: UUID, version: int, offset: int = Query(0, ge=0, le=100000),
         company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    return _published(user, company, lambda owner, scope: predictive_registry.catalog(model_id, version, owner, scope, offset))


@router.get("/predictive/runs/{run_id}")
def get_run(run_id: UUID, company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    return _published(user, company, lambda owner, scope: predictive_registry.read(run_id, owner, scope))
