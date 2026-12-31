"""Mi Espacio. No browser-supplied owner, object path, byte count or calculation parameters."""
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator

from backend.api.routes.data import read_data_metadata
from backend.security import get_current_user
from backend.services import companies, workspace
from backend.services.space_objects import configured
from backend.services.arex_agent.storage import StorageError, enabled
from backend.services.data_preview import MAX_UPLOAD_BYTES
from backend.services.data_sessions import (
    DataSessionError, access_data_session, create_data_session, request_data_deletion,
)
from backend.services.data_editor import replay_transformations
from backend.services.projected_sessions import ProjectedResultError, snapshot_projected
from backend.services.projected_settings import (
    ProjectedSettingsError, verify_projected_company, verify_projected_company_write,
)

router = APIRouter(prefix="/space", tags=["Mi Espacio"])
_transfers = BoundedSemaphore(2)


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid",str_strip_whitespace=True)
    name: str = Field(default="Fuente", min_length=1,max_length=120)
    category: str = Field(default="Otros",min_length=1,max_length=60)
    description: str = Field(default="",max_length=500)


class Save(Fields):
    confirm: Literal[True]
    google_copy_authorized: StrictBool = False
    request_id: UUID
    dataset_id: UUID | None = None
    result_id: UUID | None = None
    source_id: UUID | None = None
    expected_version: int | None = Field(None,ge=1)
    edit_version: int | None = Field(None,ge=0)
    table: Literal["current","original"] = "current"
    keep_original: bool = False

    @model_validator(mode="after")
    def validate_source(self):
        if bool(self.dataset_id) == bool(self.result_id) or (self.result_id and (
                self.source_id or self.keep_original or self.table=="original")):
            raise ValueError("Seleccione una fuente temporal o un resultado independiente.")
        return self


class Edit(Fields):
    action: Literal["metadata","trash","restore","purge","activate","remove_version"]
    number: int | None = Field(None,ge=1)
    confirm: bool = False


class Quota(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_id: UUID | None = None
    capacity: int = Field(gt=0,le=4_000_000_000_000_000)
    extra: int = Field(default=0,ge=0,le=4_000_000_000_000_000)
    warning: int = Field(ge=1,le=98)
    critical: int = Field(ge=2,le=99)


def ready():
    if not enabled():
        raise StorageError("Mi Espacio requiere PostgreSQL configurado.")


def scope(user=Depends(get_current_user), company: UUID = Header(alias="X-AREX-Company")):
    try:
        verify_projected_company(user,str(company))
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code,exc.detail) from None
    ready()
    return user,str(company)


def writer(ctx=Depends(scope)):
    user,company = ctx
    try:
        verify_projected_company_write(user,company)
    except ProjectedSettingsError as exc:
        raise HTTPException(exc.status_code,exc.detail) from None
    return ctx


def admin(user=Depends(get_current_user)):
    try:
        companies._require_global_admin(companies._client_for_user(user["access_token"]))
    except companies.CompanyManagementError as exc:
        raise HTTPException(exc.status_code,exc.detail) from None
    ready()
    return user["id"]


def transfer():
    if not _transfers.acquire(blocking=False):
        raise StorageError("Hay dos transferencias activas. Inténtalo en unos segundos.",503)
    try:
        yield
    finally:
        _transfers.release()


@router.get("")
def library(ctx=Depends(scope)):
    user,company = ctx
    result = workspace.listing(user["id"],company)
    try:
        verify_projected_company_write(user,company)
        result["can_write"] = result["storage_configured"]
    except ProjectedSettingsError:
        result["can_write"] = False
    return result


@router.get("/storage/status")
def storage_status(ctx=Depends(scope)):
    return {"storage_configured": configured()}


@router.post("/save",status_code=201,dependencies=[Depends(transfer)])
def save(command: str = Form(max_length=4096), original: UploadFile | None = File(None), ctx=Depends(writer)):
    user,company = ctx
    try:
        request = Save.model_validate_json(command)
    except ValidationError:
        raise HTTPException(422,"Confirma la copia y revisa el nombre y la fuente seleccionada.") from None
    if bool(original) != request.keep_original:
        raise HTTPException(422,"Confirma expresamente si deseas incluir el archivo completo.")
    raw = None
    try:
        if request.result_id:
            result = snapshot_projected(user["id"],company,request.result_id.hex)
            frame = result.detail.visible(result.dataframe).copy(deep=True)
            context = dict(origin="Proyectado",parameters=result.config,mapping=result.mapping,
                           source_version=result.source_version,source_dataset=result.source_dataset,
                           input_version=result.space_input, result_revision=result.edit_version,google_data=bool(getattr(result,"google_data",False)))
        else:
            with access_data_session(str(request.dataset_id),user["id"],company_id=company) as session:
                if request.edit_version is not None and request.edit_version != session.edit_version:
                    raise HTTPException(409,"La tabla cambió. Vuelve a abrirla antes de guardar.")
                table = session.dataframe
                if request.table=="original" and session.original_dataframe is not None:
                    table = session.original_dataframe
                frame = table.copy(deep=True)
                context = dict(origin="Datos Lineal",table=request.table,source_version=session.edit_version,
                               input_version=(session.provenance or {}).get("space"))
                if (session.provenance or {}).get("drive"):
                    context.update(origin="Google Sheets" if session.provenance["drive"].get("native") else "Google Drive",
                                   drive=session.provenance["drive"],google_data=True)
                elif (session.provenance or {}).get("google_data"):
                    context["google_data"] = True
                if original:
                    raw = original.file.read(MAX_UPLOAD_BYTES+1)
                    fmt = Path(session.filename).suffix.lower().lstrip(".")
                    if (fmt not in ("xlsx","xlsm","csv") or len(raw)>MAX_UPLOAD_BYTES or
                            sha256(raw).digest()!=session.original_hash):
                        raise HTTPException(422,"El archivo no coincide con la importación original.")
                    context["original_format"] = fmt
        return workspace.save(user["id"],company,request,frame,context,raw)
    except (DataSessionError,ProjectedResultError) as exc:
        raise HTTPException(exc.status_code,exc.detail) from None


@router.patch("/{source_id}")
def change(source_id: UUID,request: Edit,ctx=Depends(writer)):
    user,company = ctx
    return workspace.edit(user["id"],company,source_id,request)


def _open_workspace_copy(user, company, source_id, number, transformations=None):
    frame,source,info = workspace.read(user["id"],company,source_id,number)
    transformations = transformations or []
    try:
        frame = replay_transformations(frame,transformations)
    except (KeyError,TypeError,ValueError):
        raise DataSessionError("La estructura de la fuente cambió y sus transformaciones ya no son compatibles. La configuración se conservó.",409) from None
    dataset = create_data_session(user["id"],source["name"],frame,company,allow_eviction=False,provenance={
        "space":{"id":str(source_id),"version":number,"current":source["current_version"]},
        "snapshot_sha256":info["artifact_sha256"],"transformations":transformations,
        **({"google_data":True} if info.get("google_data") or info.get("drive") else {})})
    return read_data_metadata(dataset,user)


@router.get("/active")
def restore_active(module: Literal["shared","projected"] = Query(default="shared"),
                   dataset_id: UUID | None = Query(default=None),ctx=Depends(scope)):
    user,company = ctx
    selected = workspace.active(user["id"],company,module)
    if not selected:
        return {"active":False}
    source_id,number = selected["source_id"],selected["version"]
    if dataset_id:
        try:
            with access_data_session(str(dataset_id),user["id"],company_id=company) as session:
                reference = (session.provenance or {}).get("space",{})
                if reference.get("id") == str(source_id) and reference.get("version") == number:
                    return read_data_metadata(str(dataset_id),user)
        except DataSessionError:
            pass
    try:
            return _open_workspace_copy(user,company,source_id,number,selected.get("transformations",[]))
    except DataSessionError as exc:
        raise HTTPException(exc.status_code,exc.detail) from None


@router.put("/active/{source_id}/{number}")
def activate_source(source_id: UUID,number: int,module: Literal["shared","projected"] = Query(default="shared"),
                    ctx=Depends(scope)):
    user,company = ctx
    workspace.activate(user["id"],company,source_id,number,module)
    return {"active":True,"source_id":str(source_id),"version":number,"module":module}


@router.delete("/active")
def clear_active(module: Literal["shared","projected"] = Query(default="shared"),ctx=Depends(scope)):
    user,company = ctx
    return {"cleared":workspace.deactivate(user["id"],company,module)}


@router.post("/{source_id}/{number}/open",dependencies=[Depends(transfer)])
def open_copy(source_id: UUID,number: int,module: Literal["shared","projected"] = Query(default="shared"),ctx=Depends(scope)):
    user,company = ctx
    try:
        selected = workspace.active(user["id"],company,module)
        transformations = (selected.get("transformations",[]) if selected
                           and selected["source_id"] == source_id and selected["version"] == number else [])
        result = _open_workspace_copy(user,company,source_id,number,transformations)
        try:
            workspace.activate(user["id"],company,source_id,number,module)
        except Exception:
            dataset_id = result.get("dataset_id") if isinstance(result,dict) else result.dataset_id
            try:
                request_data_deletion(str(dataset_id),user["id"],company_id=company)
            except Exception:
                pass
            raise
        return result
    except DataSessionError as exc:
        raise HTTPException(exc.status_code,exc.detail) from None


@router.get("/{source_id}/{number}/download",dependencies=[Depends(transfer)])
def download(source_id: UUID,number: int,original: bool=False,ctx=Depends(scope)):
    user,company = ctx
    data,fmt = workspace.read(user["id"],company,source_id,number,original,download=True)
    return Response(data,media_type="application/octet-stream",headers={
        "Content-Disposition":f'attachment; filename="arex-v{number}.{fmt}"',
        "X-Content-Type-Options":"nosniff","Cache-Control":"private, no-store"})


@router.get("/admin/storage")
def metrics(owner=Depends(admin)):
    return workspace.admin_report(owner)


@router.put("/admin/storage")
def adjust(request: Quota,owner=Depends(admin)):
    if request.warning>=request.critical:
        raise HTTPException(422,"El aviso preventivo debe ser menor que el crítico.")
    return workspace.configure(owner,request)
