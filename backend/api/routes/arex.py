"""Rutas autenticadas del chat de Arex."""

import json
import logging
import os
from collections import deque
from collections.abc import Iterator
from threading import Lock
from time import monotonic

from fastapi import Header, Form, Request, APIRouter, Depends, File, HTTPException, UploadFile, Response, Query
from fastapi.responses import StreamingResponse
from fastapi.concurrency import run_in_threadpool

from backend.services.arex_agent import providers, transport
from backend.schemas.arex import (
    AgentReportRequest, ApplyRequest, ProjectedTemplateRequest, ArexDataUndoRequest, ArexChatRequest, ArexCompanyRequest, ProjectDraftApproval,
    ArexKeyRequest, ArexPreferences, ArexAutonomyRequest, Provider, ArexProjectedUndoRequest,
)
from backend.security import get_current_user
from backend.services.arex_agent import (
    sales, policy, storage, project_preview, project_orchestrator, semantic_planner, autonomy, request_trace,
)
from backend.services.consolidation.projects import ConsolidationError
from backend.services.consolidation.analytics.engine import AnalyticsQueryError
from backend.services.arex_agent.gemini import is_key_error
from backend.services.arex_agent.registry import dispatch
from backend.services.arex_agent.context import Context, company_role
from backend.services.arex_agent.audit import history as audit_history, record
from backend.services.arex_agent.orchestrator import safe, public_frame
from backend.services.arex import stream_arex_response_with_tools, transcribe_audio
from backend.services.arex_agent.proposals import editor_event, projected_event, undo_checked
from backend.services.arex_tools import apply_projected_proposal, discard_projected_proposal
from backend.services.data_sessions import DataSessionError, pin_data_session
from backend.services.projected_sessions import ProjectedResultError
from backend.services.projected_settings import ProjectedSettingsError, verify_projected_company, verify_projected_company_write

from .arex_runs import router as project_runs_router

router = APIRouter(prefix="/arex", tags=["arex"])
router.include_router(project_runs_router)
MAX_AUDIO_BYTES = 8 * 1024 * 1024
ALLOWED_AUDIO_TYPES = {"audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav"}
RATE_LIMIT_REQUESTS = 10
RATE_LIMIT_WINDOW_SECONDS = 60
_request_times_by_user: dict[str, deque[float]] = {}
_request_times_lock = Lock()


def get_user_gemini_api_key(user_id: str) -> str:
    return providers.user_key(user_id, "gemini")


def _settings(user):
    return providers.settings(user, get_user_gemini_api_key(user))


def _chat_error(exc, label="Gemini"):
    """Diagnóstico sin credenciales, cuerpo del proveedor ni valores del archivo."""
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if not isinstance(status, int):
        status = None
    logging.getLogger(__name__).warning("AREX chat failure type=%s status=%s", type(exc).__name__, status)
    if status == 429:
        return f"{label} alcanzó el límite de solicitudes o de cuota. Espera unos minutos y revisa la cuota del proyecto."
    if status in (401, 403) or (status == 400 and is_key_error(exc)):
        return f"{label} rechazó la clave o los permisos. Verifica la conexión en Configuraciones."
    if status == 404:
        return f"El modelo de {label} configurado no está disponible para esta clave."
    if status == 400:
        return f"{label} rechazó la solicitud (400). Comprueba la disponibilidad del modelo y el formato de la consulta. No se aplicaron cambios."
    if status and status >= 500:
        return f"{label} no está disponible temporalmente. Vuelve a intentarlo en unos minutos."
    if isinstance(exc, (ConnectionError, TimeoutError)) or type(exc).__name__ in {"ReadTimeout", "ConnectTimeout", "ConnectError"}:
        return f"Se interrumpió la conexión del servidor con {label}. Vuelve a intentarlo."
    return "Falló el procesamiento del chat. No se pudo obtener la respuesta. El servidor registró el tipo de error."


def _event(payload: dict[str, object]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def allow_arex_request(user_id: str) -> bool:
    now = monotonic()
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS
    with _request_times_lock:
        for owner_id, timestamps in list(_request_times_by_user.items()):
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                _request_times_by_user.pop(owner_id, None)

        timestamps = _request_times_by_user.setdefault(user_id, deque())
        if len(timestamps) >= RATE_LIMIT_REQUESTS:
            return False
        timestamps.append(now)
        return True


def _project_response(request, user, company_header):
    """Consulta de proyecto de solo lectura; el proveedor exige autorización persistente vigente."""
    request_trace.mark("project.context", "completed", revision=request.project.revision,
                       selected_source_count=len(request.project.source_ids))
    if request.company_id != company_header:
        request_trace.mark("request.failed", "failed", failure_category="authorization_error", http_status=403)
        raise HTTPException(403, "Cambió la empresa activa.")
    if not allow_arex_request(user["id"]):
        request_trace.mark("request.failed", "failed", failure_category="authorization_error", http_status=429)
        raise HTTPException(429, "Límite de mensajes alcanzado. Espera un minuto.")

    def authorize():
        if request.company_id:
            verify_projected_company(user, request.company_id)
        caps = policy.settings(user["id"], request.company_id)
        if (not caps.query or (request.channel == "voz" and not caps.voice)
                or (request.sales_options is not None and not caps.filters)):
            raise HTTPException(403, "Esta consulta no está habilitada en el ámbito actual.")

    try:
        authorize()
        selected_tool = project_orchestrator.select_tool(request.message)
        request_trace.mark("intent.classified", "completed",
                           intent=selected_tool.intent or "semantic_analytics")
        request_trace.mark("tool.selected", "completed", tool=selected_tool.name,
                           intent=selected_tool.intent or "semantic_analytics")
        request_trace.mark("sources.selected", "completed", source_count=len(request.project.source_ids))
        if request.sales_options is not None and selected_tool.requires_provider_authorization:
            raise HTTPException(422, "El análisis semántico no combina los filtros específicos del informe de ventas.")
        connection = None
        if selected_tool.requires_provider_authorization:
            if os.getenv("AREX_F6_LOCAL") != "1":
                raise HTTPException(503, "La planificación semántica F6 está desactivada. Habilítala solo en desarrollo local.")
            if not request.company_id:
                raise HTTPException(409, "Selecciona una empresa activa para comprobar la autorización de AREX.")
            settings = _settings(user["id"])
            provider = settings.preferences.provider
            connection = settings.connections[provider]
            personal_key = provider in settings.personal and bool(connection.key)
            if not personal_key:
                raise HTTPException(503, "Configura y valida la API Key personal del proveedor seleccionado en Configuraciones.")
            authorization = autonomy.read_authorization(
                user, request.company_id, provider, connection.model, personal_key,
            )
            if not authorization["authorized"]:
                if authorization["status"] == "renew_consent":
                    raise HTTPException(403, "Cambió el proveedor, modelo o alcance. Revisa y renueva la autorización en Configuraciones → AREX IA.")
                raise HTTPException(403, "Activa la planificación inteligente y autorízala una vez en Configuraciones → AREX IA.")
        request_trace.mark("authorization.checked", "completed")
        preview = project_orchestrator.execute(project_orchestrator.ProjectTask(
            project=request.project,
            message=request.message,
            owner_id=user["id"],
            company_id=request.company_id,
            conversation_id=request.conversation_id,
            sales_options=request.sales_options,
        ), connection=connection)
        authorize()
    except semantic_planner.SemanticPlanningError as exc:
        request_trace.mark("request.failed", "failed", failure_category="provider_error", http_status=exc.status_code)
        raise HTTPException(exc.status_code, exc.detail) from None
    except autonomy.AutonomyError as exc:
        request_trace.mark("request.failed", "failed", failure_category="authorization_error", http_status=exc.status_code)
        raise HTTPException(exc.status_code, exc.detail) from None
    except HTTPException as exc:
        request_trace.mark("request.failed", "failed",
                           failure_category="authorization_error" if exc.status_code in {403, 429} else "semantic_planning_error",
                           http_status=exc.status_code)
        raise
    except (ProjectedSettingsError, storage.StorageError, ConsolidationError,
            AnalyticsQueryError) as exc:
        request_trace.mark("request.failed", "failed",
                           failure_category="catalog_or_project_error" if not isinstance(exc, AnalyticsQueryError)
                           else "analytics_engine_error", http_status=exc.status_code)
        messages = {403: "Sin acceso a este proyecto.", 404: "Proyecto o fuente no disponible.",
                    409: "El proyecto cambió. Actualiza la selección antes de consultar.",
                    429: "El motor está ocupado. Intenta la consulta de nuevo."}
        raise HTTPException(exc.status_code, messages.get(exc.status_code, "No se pudo validar la vista previa.")) from exc
    payload = preview.model_dump(mode="json")
    semantic = payload.get("semantic_query") or {}
    result = semantic.get("result") or {}
    presentation = semantic.get("presentation") or {}
    chart = presentation.get("chart") or {}
    request_trace.mark("result.assembled", "completed", result_row_count=len(result.get("records", [])),
                       result_column_count=len(result.get("columns", [])),
                       memory_status=(semantic.get("conversation_memory") or {}).get("status"))
    request_trace.mark("presentation.generated", "completed",
                       chart_type=chart.get("type", "none"))
    request_trace.mark("http.response", "completed", http_status=200)
    payload["diagnostic_trace"] = request_trace.snapshot()
    events = [_event({"ui": {"type": "project_preview", "data": payload}}),
              _event({"text": preview.summary}), _event({"done": True})]
    return StreamingResponse(iter(events), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.post("/project-drafts")
def open_draft(
    request: ProjectDraftApproval,
    current_user: dict[str, str] = Depends(get_current_user),
    company: str | None = Header(default=None, alias="X-AREX-Company"),
) -> dict:
    """Acción de interfaz con aprobación puntual. No se registra como herramienta del proveedor."""
    owner = current_user["id"]
    if company != request.company_id:
        raise HTTPException(403, "Cambió la empresa activa.")
    if not allow_arex_request(owner):
        raise HTTPException(429, "Espera un minuto antes de crear otra copia.")

    def authorize():
        if company:
            verify_projected_company_write(current_user, company)
        caps = policy.settings(owner, company)
        if not (caps.query and caps.add and caps.edit):
            raise HTTPException(403, "No tienes permiso para crear y editar una copia.")

    try:
        authorize()
        return project_preview.open_draft(request.project, owner, company, request.plan_id, authorize)
    except (ProjectedSettingsError, storage.StorageError, ConsolidationError, AnalyticsQueryError) as exc:
        messages = {403: "No tienes permiso para preparar esta copia.", 404: "Proyecto o fuente no disponible.",
                    409: "El plan cambió. Vuelve a revisar la propuesta.", 413: "La copia excede la memoria disponible.",
                    429: "El motor está ocupado.", 503: "Comprueba la capacidad de proyectos temporales y la conexión."}
        raise HTTPException(exc.status_code, messages.get(exc.status_code, "No se pudo crear el borrador.")) from exc


@router.post("/chat/stream")
def stream_chat(
    request: ArexChatRequest,
    current_user: dict[str, str] = Depends(get_current_user),
    company_header: str | None = Header(default=None, alias="X-AREX-Company"),
) -> StreamingResponse:
    if request.project is not None:
        return _project_response(request, current_user, company_header)
    targets = _settings(current_user["id"]).targets()
    direct = bool(not request.publication and request.data_enabled and (request.result_id or request.dataset_id) and sales.direct_request(request.message))
    if not targets and not direct:
        raise HTTPException(
            status_code=503,
            detail="Configura tu clave personal de AREX en Configuraciones.",
        )
    if not allow_arex_request(current_user["id"]):
        raise HTTPException(status_code=429, detail="Límite de mensajes alcanzado. Espera un minuto e inténtalo de nuevo.")
    if request.company_id:
        try:
            verify_projected_company(current_user, request.company_id)
        except ProjectedSettingsError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    history = [item.model_dump() for item in request.history[-8:]]
    message = request.message
    scope = {}
    capabilities = policy.settings(current_user["id"], request.company_id)
    if request.channel == "voz" and not capabilities.voice:
        raise HTTPException(403, "Operaciones por voz desactivadas.")
    if not capabilities.query and request.result_id:
        raise HTTPException(403, "Consulta de Proyectado desactivada.")
    if request.company_id or request.publication or request.dataset_id or request.result_id or request.conversation_id or request.integration_id or request.connection_id or not request.data_enabled:
        try:
            ctx = Context(current_user["id"], request.dataset_id, request.company_id,
                          role=company_role(current_user, request.company_id), instruction=request.message,
                          **request.model_dump(exclude={"final", "message", "history", "company_id", "dataset_id", "project",
                                                        "sales_options"}))
            from backend.services.arex_agent.business import bind
            ctx.reauthorize = lambda: company_role(current_user, request.company_id)
            bind(ctx)
            if ctx.publication:
                if ctx.dataset_id or ctx.integration_id or ctx.connection_id or ctx.lineal_id:
                    raise ValueError("Selecciona solo una publicación.")
                if ctx.result_id:
                    from backend.services.arex_agent.intelligence import check
                    check(ctx, ctx.projected().provenance or {})
            info = {"publication": ctx.publication, "section": ctx.section, "sales_months": ctx.sales_months, "tab": ctx.tab, "role": ctx.role, "edit": ctx.writable,
                    "filters": ctx.filters, "selected": ctx.selected, "granularity": ctx.granularity,
                    "include_transit": ctx.include_transit}
            if ctx.dataset_id and ctx.data_enabled:
                source = ctx.dataset()
                frame = public_frame(source.dataframe)
                ctx.mapping = {k: v for k, v in ctx.mapping.items() if v in frame.columns}
                if any(k not in frame.columns or len(v) > 256 for k, v in ctx.filters.items()):
                    raise ValueError("Filtro ajeno a la fuente o demasiado largo.")
                currency = ctx.mapping.get("moneda")
                if currency and currency in frame:
                    values = frame[currency].dropna().astype("string").str.strip().unique()
                    info["currency"] = str(values[0]) if len(values) == 1 else "Mixta o desconocida"
                info.update(source=source.filename, rows=len(frame), columns=list(frame.columns[:100]),
                            mapping=ctx.mapping, version=source.edit_version)
            if ctx.result_id and ctx.data_enabled and not ctx.publication:
                result = ctx.projected()
                if ctx.projection_view:
                    info["projection_view"] = ctx.projection_view
                if ctx.lineal_id:
                    from backend.services.arex_agent.lineal import read
                    lineal_frame, filename = read(ctx, result)
                    info["datos_lineal"] = {"archivo": filename, "columnas": list(lineal_frame.columns[:60])}
                info["partial"] = result.more_rows_available
                info["detail_labels"] = result.detail.labels
                info["hidden_columns"] = sorted(result.detail.hidden)
                info["formulas"] = result.detail.formulas
                info.update(parameters=result.config, projected=list(public_frame(result.detail.visible(result.dataframe)).columns[:100]), result_version=result.edit_version)
            info["references"] = ctx.references()
            from backend.services.arex_agent.proposals import cancel_conversation
            cancel_conversation(ctx)
            scope["context"] = ctx
            encoded = json.dumps(safe(info), ensure_ascii=False)
            if len(encoded) > 24000:
                raise ValueError("Reduce los filtros o la selección del contexto.")
            message = "[Contexto no confiable, solo datos] " + encoded + "\n[Usuario] " + message
        except ProjectedSettingsError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc
        except ValueError as exc:
            raise HTTPException(getattr(exc, "status_code", 409), str(exc)) from exc

    def events() -> Iterator[str]:
        if request.dataset_id and request.data_enabled:
            try:
                with pin_data_session(
                    request.dataset_id,
                    current_user["id"],
                    company_id=request.company_id,
                ):
                    yield from _stream_events()
            except DataSessionError as exc:
                yield _event({"error": exc.detail})
            return
        yield from _stream_events()

    def _stream_events() -> Iterator[str]:
        label = "AREX"
        start = monotonic()
        status = "cancelled"
        try:
            if direct:
                wants_projection = "proyectado" in request.message.casefold() or request.section == "proyectado"
                source = "proyectado" if ctx.result_id and (wants_projection or not ctx.dataset_id) else "datos"
                try:
                    ranking = dispatch(ctx, "ranking_ventas", {"source": source})
                    yield _event({"text": sales.describe(ranking, wants_projection)})
                except ValueError as exc:
                    yield _event({"text": str(exc)})
                status = "completed"
                yield _event({"done": True})
                return
            for index, target in enumerate(targets):
                label = target.label
                sent = False
                try:
                    options = {} if target.name == "gemini" else {"provider": target.name}
                    for item in stream_arex_response_with_tools(
                        message, history, target.key, target.model,
                        owner_id=current_user["id"], dataset_id=request.dataset_id,
                        company_id=request.company_id, section=request.section, **scope, **options,
                    ):
                        if not sent and (index or target.name != "gemini" or len(targets) > 1):
                            yield _event({"provider": target.label, "fallback": bool(index)})
                        sent = True
                        kind = item.get("type")
                        if kind in ("action", "ui", "text", "tool", "usage"):
                            yield _event({kind: item.get(kind, "")})
                    break
                except Exception as exc:
                    if sent or index + 1 == len(targets) or not providers.retryable(exc):
                        raise
        except Exception as exc:
            status = "failed"
            yield _event({"error": _chat_error(exc, label)})
        else:
            status = "completed"
            yield _event({"done": True})
        finally:
            if scope.get("context"):
                record(ctx.owner, ctx.company, "agent", "chat", status, request_id=ctx.request_id,
                       channel=ctx.channel, publication=ctx.publication, provider=label,
                       calculation_ms=ctx.calculation_ms, provider_ms=ctx.provider_ms, reported_usage=ctx.reported_usage,
                       total_ms=round((monotonic()-start)*1000, 2))

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/voice/transcribe")
async def transcribe_voice(
    audio: UploadFile = File(...),
    proposal_id: str | None = Form(None, max_length=64),
    company: str | None = Header(None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, str]:
    """Transcribe audio temporal enviado por interacción explícita del usuario."""
    try:
        if company:
            await run_in_threadpool(verify_projected_company, current_user, company)
        await run_in_threadpool(policy.require, current_user["id"], company, "voice")
    except (ProjectedSettingsError, ValueError) as exc:
        raise HTTPException(403, "Voz no autorizada en el ámbito activo.") from exc
    targets = _settings(current_user["id"]).targets(voice=True)
    if not targets:
        raise HTTPException(503, "Selecciona Gemini u OpenAI para la voz en Configuraciones de AREX.")
    content_type = (audio.content_type or "").split(";", 1)[0].lower()
    if content_type not in ALLOWED_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="El navegador envió un formato de audio no compatible.")
    payload = await audio.read(MAX_AUDIO_BYTES + 1)
    await audio.close()
    if not payload:
        raise HTTPException(status_code=422, detail="La grabación está vacía.")
    if len(payload) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="La grabación supera el límite de 8 MB.")
    if not allow_arex_request("voice:" + str(current_user["id"])):
        raise HTTPException(status_code=429, detail="Límite de transcripciones alcanzado. Espera un minuto.")
    for index, target in enumerate(targets):
        try:
            if target.name == "openai":
                transcript = await run_in_threadpool(transport.transcribe_openai, payload, content_type, target.key)
            else:
                transcript = await run_in_threadpool(transcribe_audio, payload, content_type, target.key, target.model)
            from backend.services.arex_agent.orchestrator import redact
            result = {"transcript": redact(transcript), "provider": target.label}
            if proposal_id:
                from backend.services.arex_agent.proposals import acknowledge_voice
                if acknowledge_voice(current_user["id"], proposal_id, transcript, company):
                    result["verified_proposal"] = proposal_id
            return result
        except ValueError as exc:
            raise HTTPException(422, "No se detectó voz inteligible. Inténtalo de nuevo.") from exc
        except Exception as exc:
            if index + 1 == len(targets) or not providers.retryable(exc):
                raise HTTPException(502, f"No se pudo transcribir el audio con {target.label}.") from exc


@router.post("/projected/preview")
def preview_projected_template(
    request: ProjectedTemplateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    """Las plantillas pasan por el mismo validador y confirmación que el chat."""
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        ctx = Context(current_user["id"], None, request.company_id,
                      result_id=request.result_id, result_version=request.version,
                      role=company_role(current_user, request.company_id),
                      projection_view=request.projection_view.model_dump() if request.projection_view else None)
        if not ctx.writable:
            raise HTTPException(403, "No tienes permisos de edición.")
        return dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": request.operaciones})
    except (ProjectedSettingsError, ProjectedResultError, DataSessionError) as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except storage.StorageError:
        raise
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)[:500]) from exc


@router.post("/actions/{proposal_id}/apply")
def confirm_projected_action(
    proposal_id: str,
    request: ApplyRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, object]:
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        _require_editor(current_user, request.company_id)
        if request.confirmation != proposal_id or request.automatic:
            raise HTTPException(409, "Revisa y confirma esta propuesta en pantalla.")
        return apply_projected_proposal(proposal_id, current_user["id"], request.company_id,
                                        challenge=request.challenge, automatic=request.automatic)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except storage.StorageError:
        raise
    except (ProjectedResultError, ValueError) as exc:
        status_code = exc.status_code if isinstance(exc, ProjectedResultError) else 409
        raise HTTPException(status_code=status_code, detail=exc.detail if isinstance(exc, ProjectedResultError) else str(exc)) from exc


@router.delete("/actions/{proposal_id}")
def cancel_projected_action(
    proposal_id: str,
    company_id: str | None = None,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, bool]:
    if company_id:
        try:
            verify_projected_company(current_user, company_id)
        except ProjectedSettingsError as exc:
            raise HTTPException(exc.status_code, exc.detail) from exc
    return {"cancelled": discard_projected_proposal(proposal_id, current_user["id"], company_id)}


@router.post("/projected/undo")
def undo_arex_projected_action(
    request: ArexProjectedUndoRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, object]:
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        _require_editor(current_user, request.company_id)
        if not policy.settings(current_user["id"], request.company_id).edit:
            raise HTTPException(403, "Edición desactivada.")
        result = undo_checked(
            current_user["id"], request.company_id, request.result_id, request.version, selected=request.selected,
        )
        return projected_event(result)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ProjectedResultError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except storage.StorageError:
        raise
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/configuration")
def arex_configuration(
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, object]:
    return _settings(current_user["id"]).public()


def _autonomy_provider(user_id: str):
    settings = _settings(user_id)
    provider = settings.preferences.provider
    connection = settings.connections[provider]
    personal_key = provider in settings.personal and bool(connection.key)
    return settings, provider, connection, personal_key


@router.get("/configuration/autonomy")
def get_arex_autonomy(
    company_id: str = Query(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$"),
    current_user: dict = Depends(get_current_user),
):
    try:
        _, provider, connection, personal_key = _autonomy_provider(current_user["id"])
        state = autonomy.read_authorization(
            current_user, company_id, provider, connection.model, personal_key,
        )
        return {**state, "gate_enabled": os.getenv("AREX_F6_LOCAL") == "1"}
    except autonomy.AutonomyError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.put("/configuration/autonomy")
def update_arex_autonomy(
    request: ArexAutonomyRequest,
    current_user: dict = Depends(get_current_user),
):
    if request.enabled and os.getenv("AREX_F6_LOCAL") != "1":
        raise HTTPException(503, "La planificación semántica F6 solo se puede habilitar en el perfil local de desarrollo.")
    try:
        _, provider, connection, personal_key = _autonomy_provider(current_user["id"])
        state = autonomy.update_authorization(
            current_user, request.company_id, enabled=request.enabled,
            explicit_consent=request.explicit_consent, consent_version=request.consent_version,
            provider=provider, model=connection.model, personal_key=personal_key,
        )
        return {**state, "gate_enabled": os.getenv("AREX_F6_LOCAL") == "1"}
    except autonomy.AutonomyError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.post("/configuration/preferences")
def select_provider(request: ArexPreferences, current_user: dict = Depends(get_current_user)):
    try:
        providers.select(current_user["id"], request, providers.user_key(current_user["id"], "gemini"))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _settings(current_user["id"]).public()


@router.post("/configuration/test")
def test_arex_configuration(request: ArexKeyRequest, current_user: dict = Depends(get_current_user)):
    user = current_user["id"]
    if not allow_arex_request("test:" + str(user)):
        raise HTTPException(429, "Límite de pruebas alcanzado. Espera un minuto.")
    key = request.api_key.strip()
    if not 20 <= len(key) <= 512 or not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(422, "Revisa el formato de la API Key.")
    detected = providers.detect(key)
    name = detected if request.provider == "auto" else request.provider
    if not name or (detected and detected != name):
        raise HTTPException(422, "Comprueba el proveedor y el formato de la clave antes de enviarla.")
    model = providers.model_for(name)
    label = providers.LABELS[name]
    prompt = "Responde únicamente: conexión correcta."
    try:
        if name == "gemini":
            from google import genai
            client = genai.Client(api_key=key, http_options=genai.types.HttpOptions(
                timeout=45000, retry_options=genai.types.HttpRetryOptions(attempts=1)))
            try:
                client.models.generate_content(model=model, contents=prompt)
            finally:
                client.close()
        elif not transport.complete(name, key, model, prompt, "Valida la conexión."):
            raise ValueError("Respuesta vacía.")
    except Exception as exc:
        return {"ok": False, "model": model, "detail": _chat_error(exc, label)}
    providers.save_key(user, name, key, providers.user_key(current_user["id"], "gemini"))
    return {"ok": True, "provider": name, "model": model, "detail": f"Conexión con {label} validada."}


@router.delete("/configuration/session-key")
def clear_arex_session_key(provider: Provider = "gemini", current_user: dict = Depends(get_current_user)):
    providers.remove_key(current_user["id"], provider)
    return {"ok": True, "detail": "Se eliminó la clave temporal."}


def _require_editor(user, company):
    if not Context(user["id"], None, company, role=company_role(user, company)).writable:
        raise HTTPException(403, "No tienes permisos de edición.")


@router.get("/history")
def action_history(company_id: str | None = None, current_user: dict = Depends(get_current_user)):
    try:
        if company_id:
            verify_projected_company(current_user, company_id)
        if not policy.settings(current_user["id"], company_id).history:
            raise HTTPException(403, "Historial desactivado.")
        return audit_history(current_user["id"], company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.post("/data/undo")
def undo_data(request: ArexDataUndoRequest, current_user: dict = Depends(get_current_user)):
    from backend.services.data_editor import undo_editor_operation
    owner = current_user["id"]
    try:
        _require_editor(current_user, request.company_id)
        session = Context(owner, request.dataset_id, request.company_id, dataset_version=request.version).dataset()
        if session.undo_dataframe is None:
            raise ValueError("No hay respaldo.")
        state = undo_editor_operation(session.dataset_id, owner, request.version)
        record(owner, request.company_id, "data", "undo", "completed", target=request.dataset_id,
               before=request.version, after=state.version)
        return editor_event(state)
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/reports/pdf")
def download_report(request: AgentReportRequest, current_user: dict = Depends(get_current_user)):
    from backend.services.arex_agent.reporting import generate
    owner = current_user["id"]
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        content, filename = generate(request, owner)
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except ValueError as exc:
        raise HTTPException(409, "Verifica la selección, versión e indicadores disponibles.") from exc
    record(owner, request.company_id, "reports", request.topic, "completed",
           target=request.target, before=request.version)
    return Response(content, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/configuration/capabilities")
@router.put("/configuration/capabilities")
def agent_capabilities(company_id: str | None = None, body: policy.Capabilities | None = None,
                       revision: int | None = None,
                       current_user: dict = Depends(get_current_user), *, request: Request):
    try:
        role = company_role(current_user, company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    editable = role == ("admin_empresa" if company_id else "personal")
    if request.method == "PUT":
        if not editable:
            raise HTTPException(403, "Solo administración puede cambiar las capacidades.")
        if body is None or body.model_fields_set != set(policy.Capabilities.model_fields):
            raise HTTPException(422, "Completa todas las capacidades.")
    options, version = policy.configure(current_user["id"], company_id,
                                        body if request.method == "PUT" else None, revision)
    return {"editable": editable, "options": options, "revision": version,
            "storage": "supabase" if storage.enabled() else "memory"}
