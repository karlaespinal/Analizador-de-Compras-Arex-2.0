"""Google Drive imports always materialize a new private AREX working session."""
from contextlib import contextmanager
from time import monotonic
from datetime import datetime, timezone
import json
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from backend.api.routes.data import _parsers
from backend.api.routes.workspace import scope
from backend.schemas.data_preview import DataPreviewResponse
from backend.services import drive_google as google, drive_sources as links
from backend.services.arex_agent.storage import StorageError
from backend.services.data_preview import PREVIEW_ROWS, DataPreviewError
from backend.services.data_sessions import (
    DataSessionError, access_data_session, create_data_session, delete_data_session, track_upload,
)
from core.carga import detectar_mapeo
from backend.services.connectors import REGISTRY

provider = REGISTRY["google"]

router = APIRouter(prefix="/drive", tags=["Google Drive"])
Interval = Literal[0]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class File(Strict):
    file_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,200}$")


class Import(File):
    sheet: str = Field(default="", max_length=150)
    selection: str = Field(default="", max_length=24)
    header_row: int = Field(default=1, ge=1, le=50)
    first_row: int = Field(default=1, ge=1, le=250000)
    last_row: int | None = Field(default=None, ge=1, le=250000)
    refresh_minutes: Interval = 0
    link: bool = False
    expected_version: str = Field(pattern=r"^[0-9]{1,30}$")


class Refresh(Strict):
    current: UUID | None = None
    staged: bool = False
    check_version: str | None = Field(default=None,pattern=r"^[0-9]{1,30}$")


class Commit(Strict):
    dataset_id: UUID


class DashboardView(Strict):
    tab: Literal["resumen", "ventas", "inventario", "compras", "proveedores", "finanzas", "vendedores"]
    granularity: Literal["Diaria", "Mensual", "Anual"]
    include_transit: bool = Field(strict=True)


class Configure(Strict):
    refresh_minutes: Interval = 0
    dashboard: DashboardView | None = None
    mapping: dict[str, str | None] | None = Field(default=None, max_length=100)


def context(request: Request, principal=Depends(scope)):
    user, company = principal
    config = provider.settings()
    if not config:
        raise StorageError("Google Drive aún no está configurado. Contacta con Administración.", 503)
    if not links.allowed((user["id"], company), config):
        raise StorageError("Google Drive no está disponible para esta cuenta.", 403)
    if request.method != "GET" and (request.headers.get("origin") != config.origin
                                    or request.headers.get("x-requested-with") != "XMLHttpRequest"):
        raise StorageError("Abre Drive desde el sitio autorizado de AREX.", 403)
    return (user["id"], company), config


@contextmanager
def transfer(ctx):
    if not _parsers.acquire(blocking=False):
        raise StorageError("Hay dos archivos en proceso. Vuelve a intentarlo.")
    timer = google.deadline.set(monotonic()+75)
    try:
        with track_upload(*ctx, None):
            yield
    except (DataPreviewError, DataSessionError) as exc:
        raise StorageError(exc.detail, exc.status_code) from None
    finally:
        google.deadline.reset(timer)
        _parsers.release()


@router.get("")
def catalog(auth=Depends(context)):
    ctx, config = auth
    return {**provider.sources(ctx), "project": config.project,
            "picker_key": config.key, "origin": config.origin}


@router.post("/inspect")
def inspect(body: File, auth=Depends(context)):
    with transfer(auth[0]):
        meta = provider.inspect(provider.access(*auth)[1], body.file_id)
        links.log(auth[0],"inspected")
        return meta


def materialize(auth, spec, current=None, preview=False, staged=False, check_version=None):
    ctx, config = auth
    cid, token = provider.access(ctx, config)
    if spec.get("connection_id", cid) != cid:
        raise StorageError("La conexión cambió.", 409)
    meta = provider.metadata(token, spec["file_id"])
    sid = spec.get("id")
    if meta["native"] and (spec["first_row"]!=1 or spec["last_row"] is not None):
        raise StorageError("Selecciona las filas de Sheets mediante el rango A1.",422)
    if sid and int(meta["version"]) < int(spec["version"]):
        raise StorageError("Drive devolvió una revisión anterior. Se conserva la última válida.",409)
    if sid and check_version and check_version == meta["version"] == spec["version"]:
        links.mark_checked(ctx,sid,True)
        return {"unchanged":True}
    recipe = spec.get("transformations",[])
    if current and sid:
        try:
            with access_data_session(str(current), ctx[0], company_id=ctx[1]) as previous:
                old = (previous.provenance or {}).get("drive", {})
                if (old.get("id") != str(sid) or previous.drive_pending
                        or previous.provenance.get("transformations",[]) != recipe):
                    raise StorageError("Hay cambios locales o la fuente cambió. Abre una copia nueva.", 409)
                if old.get("version") == meta["version"]:
                    links.mark_checked(ctx, sid, True)
                    return {"unchanged": True, "refresh_minutes": 0}
        except DataSessionError as exc:
            if exc.status_code != 404:
                raise
    if spec.get("expected_version", meta["version"]) != meta["version"]:
        raise StorageError("El archivo cambió. Vuelve a seleccionarlo en Google Drive.", 409)
    frame = provider.read_frame(token, spec, meta)
    columns = list(map(str, frame.columns))
    expected = spec.get("columns_json", columns)
    if expected != columns:
        missing = [c[:64] for c in expected if c not in columns][:8]
        added = [c[:64] for c in columns if c not in expected][:8]
        detail = f"Faltan {missing}. Nuevas {added}." if missing or added else "Cambió el orden de las columnas."
        raise StorageError("Revisa la estructura antes de volver a vincular. "+detail,409)
    original = None
    if recipe:
        from backend.services.data_editor import replay_transformations
        original = frame
        try:
            frame = replay_transformations(frame,recipe)
        except (ValueError,TypeError,KeyError,IndexError):
            raise StorageError("Las transformaciones ya no se pueden aplicar. Se conserva la revisión anterior.",409) from None
        columns = list(map(str,frame.columns))
        if frame.empty or len(columns)>250 or any(c and c not in columns for c in spec.get("mapping",{}).values()):
            raise StorageError("Revisa las columnas y las transformaciones del vínculo.",409)
    if spec.get("link"):
        sid = uuid4()
    origin = {"id": str(sid) if sid else None, "version": meta["version"],
              "sheet": spec["sheet"], "selection": spec["selection"],
              "refresh_minutes": 0, "native":meta["native"],
              "loaded_at": datetime.now(timezone.utc).isoformat()}
    result = DataPreviewResponse(dataset_id="pending", filename=meta["name"], columns=columns,
        rows=len(frame), mapping={**detectar_mapeo(columns), **spec.get("mapping", {})},
        preview=json.loads(frame.head(PREVIEW_ROWS).to_json(orient="records", date_format="iso", force_ascii=False)),
        sheets=[], selected_sheet=spec["sheet"] or None, header_row=spec["header_row"],
        preview_limit=PREVIEW_ROWS, provenance={"drive": origin, "google_data":True, "transformations":recipe})
    result.model_dump_json()
    if preview:
        links.log(ctx,"previewed",sid)
        return result.model_dump(exclude={"dataset_id", "provenance"})
    pending = dict(cid=cid,spec=spec,meta=meta,columns=columns,sid=sid) if staged and sid else None
    dataset = create_data_session(ctx[0], meta["name"], frame, ctx[1], provenance=result.provenance,
                                  allow_eviction=False,original_frame=original,drive_pending=pending)
    try:
        if not pending:
            links.record(ctx, cid, spec, meta, columns, sid)
    except Exception:
        delete_data_session(dataset, ctx[0])
        raise
    result.dataset_id = dataset
    return result


@router.post("/preview")
def preview(body: Import, auth=Depends(context)):
    with transfer(auth[0]):
        return materialize(auth, body.model_dump(), preview=True)


@router.post("/open", response_model=DataPreviewResponse)
def open_file(body: Import, auth=Depends(context)):
    with transfer(auth[0]):
        return materialize(auth, body.model_dump())


@router.post("/sources/{sid}/open")
def reopen(sid: UUID, body: Refresh, auth=Depends(context)):
    ctx, _ = auth
    spec = provider.refresh(ctx, sid)
    try:
        with transfer(ctx):
            return materialize(auth, spec, current=body.current,staged=body.staged,
                               check_version=body.check_version)
    except StorageError:
        links.mark_checked(ctx, sid, False)
        raise


@router.get("/sources/{sid}/history")
def history(sid: UUID, auth=Depends(context)):
    return {"events":links.recent(auth[0],sid)}


@router.post("/sources/{sid}/commit",status_code=204)
def commit(sid: UUID, body: Commit, auth=Depends(context)):
    ctx,_ = auth
    try:
        with access_data_session(str(body.dataset_id),ctx[0],company_id=ctx[1]) as item:
            if (item.provenance or {}).get("drive",{}).get("id")!=str(sid):
                raise StorageError("Revisión no disponible.",404)
            if item.drive_pending:
                if item.edit_version:
                    raise StorageError("La propuesta cambió. Actualiza de nuevo.",409)
                links.record(ctx,**item.drive_pending)
                item.drive_pending=None
    except DataSessionError as exc:
        raise StorageError(exc.detail,exc.status_code) from None


@router.patch("/sources/{sid}", status_code=204)
def configure(sid: UUID, body: Configure, auth=Depends(context)):
    links.configure(auth[0], sid, body.refresh_minutes, body.mapping,
                    body.dashboard.model_dump() if body.dashboard else None)


@router.delete("/sources/{sid}", status_code=204)
def unlink(sid: UUID, auth=Depends(context)):
    links.unlink(auth[0], sid)
