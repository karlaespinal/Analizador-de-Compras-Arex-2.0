"""Catálogo autenticado de modelos empresariales publicados."""

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query

from backend.schemas.model_registry import (
    ModelRegistryArchiveRequest,
    ModelRegistryDraftRequest,
    ModelRegistryPublishRequest,
    ModelRegistryValidationRequest,
)
from backend.security import get_current_user
from backend.services import model_registry as registry
from backend.services.consolidation import projects
from backend.services.consolidation.transforms import preview_payload
from backend.services.data_sessions import DataSessionError, create_data_session
from backend.services.projected_settings import (
    ProjectedSettingsError,
    verify_projected_company,
    verify_projected_company_write,
)

router = APIRouter(prefix="/consolidation/models", tags=["model-registry"])


def _authorize(current_user: dict[str, str], company_id: str | None, *, write: bool = False) -> None:
    if not company_id:
        return
    try:
        if write:
            verify_projected_company_write(current_user, company_id)
        else:
            verify_projected_company(current_user, company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _registry_error(exc: Exception) -> HTTPException:
    if isinstance(exc, registry.ModelRegistryError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, projects.ConsolidationError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, DataSessionError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=422, detail=str(exc))


@router.get("")
def list_registered_models(
    search: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=80),
    status: str | None = Query(default=None, max_length=24),
    published_after: datetime | None = None,
    published_before: datetime | None = None,
    offset: int = Query(default=0, ge=0, le=50_000),
    limit: int = Query(default=25, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        return registry.list_models(
            current_user["id"], company_id, search=search, category=category, status=status,
            published_after=published_after, published_before=published_before, offset=offset, limit=limit,
        )
    except (registry.ModelRegistryError, projects.ConsolidationError) as exc:
        raise _registry_error(exc) from exc


@router.post("/projects/{project_id}", status_code=201)
def create_model_draft(
    project_id: UUID,
    request: ModelRegistryDraftRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id, write=True)
    try:
        return registry.create_draft(
            str(project_id), current_user["id"], company_id, current_user["id"],
            expected_project_revision=request.expected_project_revision, name=request.name,
            description=request.description, category=request.category,
        )
    except (registry.ModelRegistryError, projects.ConsolidationError) as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}")
def get_registered_model(
    model_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        return registry.get_model(str(model_id), current_user["id"], company_id)
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.post("/{model_id}/validate")
def validate_registered_model(
    model_id: UUID,
    request: ModelRegistryValidationRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id, write=True)
    actor_id = current_user["id"]
    try:
        state = registry.begin_validation(str(model_id), actor_id, company_id, actor_id, request.expected_revision)
        project_snapshot = projects.get_model_registry_project_snapshot(
            str(state["source_project_id"]), actor_id, company_id,
        )
        report = registry.build_validation(str(state["source_project_id"]), actor_id, company_id)
        return registry.finish_validation(
            str(model_id), actor_id, company_id, validation=report,
            expected_revision=state["revision"], previous_status=state["previous_status"],
            expected_project_revision=int(project_snapshot["revision"]),
        )
    except (registry.ModelRegistryError, projects.ConsolidationError) as exc:
        if "state" in locals():
            try:
                registry.reset_validation(str(model_id), actor_id, company_id, state["revision"], state["previous_status"])
            except registry.ModelRegistryError:
                pass
        raise _registry_error(exc) from exc


@router.post("/{model_id}/publish")
def publish_registered_model(
    model_id: UUID,
    request: ModelRegistryPublishRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id, write=True)
    try:
        return registry.publish_model(
            str(model_id), current_user["id"], company_id, current_user["id"],
            expected_revision=request.expected_revision, accept_warnings=request.accept_warnings,
        )
    except (registry.ModelRegistryError, projects.ConsolidationError) as exc:
        raise _registry_error(exc) from exc


@router.post("/{model_id}/archive")
def archive_registered_model(
    model_id: UUID,
    request: ModelRegistryArchiveRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id, write=True)
    try:
        return registry.archive_model(
            str(model_id), current_user["id"], company_id, current_user["id"], request.expected_revision,
        )
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}/versions")
def list_registered_model_versions(
    model_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    _authorize(current_user, company_id)
    try:
        return registry.list_versions(str(model_id), current_user["id"], company_id)
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}/versions/{version}")
def get_registered_model_version(
    model_id: UUID,
    version: int,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        return registry.get_version(str(model_id), version, current_user["id"], company_id)
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}/versions/{version}/context")
def get_registered_model_context(
    model_id: UUID,
    version: int,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        return registry.get_data_context(str(model_id), version, current_user["id"], company_id)
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}/versions/{version}/sources")
def list_registered_model_sources(
    model_id: UUID,
    version: int,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> list[dict[str, Any]]:
    _authorize(current_user, company_id)
    try:
        registry.get_version(str(model_id), version, current_user["id"], company_id)
        return registry.list_version_sources(str(model_id), version, current_user["id"], company_id)
    except registry.ModelRegistryError as exc:
        raise _registry_error(exc) from exc


@router.get("/{model_id}/versions/{version}/sources/{source_id}/preview")
def preview_registered_model_source(
    model_id: UUID,
    version: int,
    source_id: UUID,
    offset: int = Query(default=0, ge=0, le=1_000_000),
    limit: int = Query(default=50, ge=1, le=100),
    columns: list[str] | None = Query(default=None),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        frame, provenance = registry.get_published_source(
            str(model_id), version, str(source_id), current_user["id"], company_id,
        )
        if columns:
            requested = list(dict.fromkeys(columns))
            unavailable = [column for column in requested if column not in frame.columns]
            if unavailable:
                raise HTTPException(status_code=422, detail="Una o más columnas no pertenecen a la fuente publicada.")
            frame = frame.loc[:, requested]
        return {**preview_payload(frame, offset=offset, limit=limit), "provenance": provenance}
    except (registry.ModelRegistryError, projects.ConsolidationError) as exc:
        raise _registry_error(exc) from exc


@router.post("/{model_id}/versions/{version}/sources/{source_id}/consume", status_code=201)
def consume_registered_model_source(
    model_id: UUID,
    version: int,
    source_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, Any]:
    _authorize(current_user, company_id)
    try:
        frame, provenance = registry.get_published_source(
            str(model_id), version, str(source_id), current_user["id"], company_id,
        )
        dataset_id = create_data_session(
            current_user["id"], f"{provenance['model_name']} · v{version} · {provenance['source_name']}",
            frame.copy(deep=True), company_id, provenance=provenance,
        )
        return {
            "dataset_id": dataset_id, "filename": f"{provenance['model_name']} · v{version} · {provenance['source_name']}",
            "version": 0, "rows": len(frame), "columns": [str(column) for column in frame.columns],
            "provenance": provenance, "read_only_origin": True,
            "derived_session": True,
        }
    except (registry.ModelRegistryError, projects.ConsolidationError, DataSessionError) as exc:
        raise _registry_error(exc) from exc
