"""API autenticada para la primera etapa de Consolidación de Datos."""

from __future__ import annotations

import json
import logging
from functools import wraps
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
import pandas as pd
from pydantic import ValidationError

from backend.schemas.consolidation import (
    ConsolidationProjectCreate,
    ConsolidationProjectListResponse,
    ConsolidationProjectResponse,
    ConsolidationProjectUpdate,
    DataModelSaveResponse,
    DataModelUpdateRequest,
    ConsolidationSourceAddResponse,
    ConsolidationSourceListResponse,
    ConsolidationSourceResponse,
    DataLinealSourceImportRequest,
    DataLinealSourceListResponse,
    ProjectProfilesResponse,
    ManualRelationshipCreate,
    RelationshipDecisionRequest,
    RelationshipListResponse,
    RelationshipUpdateRequest,
    RelationshipSuggestionResponse,
    RelationshipValidationResponse,
    SourceInspectionResponse,
    SourcePreviewResponse,
    SourceProfileResponse,
    SourceSelection,
)
from backend.schemas.consolidation_transformations import (
    JoinDiagnosticRequest,
    JoinDiagnosticResponse,
    PipelineExecutionResponse,
    PipelinePreviewRequest,
    PipelinePreviewResponse,
    PipelineWriteResponse,
    PipelineUpsertRequest,
    ProcessingConfigurationResponse,
    QualityRunResponse,
    QualityRulesUpdateRequest,
    QualityRunRequest,
)
from backend.schemas.consolidation_analytics import (
    AnalyticsCatalogUpdateRequest,
    AnalyticsDrillThroughRequest,
    AnalyticsIndicatorAvailabilityResponse,
    AnalyticsIndicatorConfigureRequest,
    AnalyticsIndicatorDraftCreateRequest,
    AnalyticsIndicatorDraftUpdateRequest,
    AnalyticsIndicatorExecuteRequest,
    AnalyticsIndicatorExecuteResponse,
    AnalyticsMeasureApprovalRequest,
    AnalyticsMeasureArchiveRequest,
    AnalyticsQueryRequest,
    AnalyticsQueryResponse,
    AnalyticsSavedQueryDeleteRequest,
    AnalyticsSavedQueryWriteRequest,
)
from backend.schemas.consolidation_mdm import (
    MdmDecisionRequest,
    MdmDictionaryWrite,
    MdmDomainWrite,
    MdmGoldenOverrideRequest,
    MdmPreviewRequest,
    MdmPublishRequest,
    MdmRelationDeleteRequest,
    MdmRunCancelRequest,
    MdmRunRequest,
)
from backend.security import get_current_user
from backend.services.consolidation import projects as project_service
from backend.services.consolidation import modeler as modeler_service
from backend.services.consolidation import transforms as transform_service
from backend.services.consolidation import executions as execution_service
from backend.services.consolidation.analytics import engine as analytics_engine
from backend.services.consolidation.analytics import automatic_report as analytics_automatic_report
from backend.services.consolidation.analytics import indicator_availability as analytics_indicator_availability
from backend.services.consolidation.analytics import indicator_drafts as analytics_indicator_drafts
from backend.services.consolidation.analytics.catalog import validate_catalog
from backend.services.consolidation.analytics.indicators import compile_indicator, get_template, list_indicators
from backend.services.consolidation.analytics.cache import clear as clear_analytics_cache
from backend.services.consolidation import mdm as mdm_service
from backend.services.consolidation import mdm_storage
from backend.services.consolidation.mdm_jobs import MdmJobError, mdm_jobs
from backend.services.consolidation.ingestion import (
    MAX_FILE_BYTES,
    MAX_FILES_PER_REQUEST,
    MAX_TOTAL_UPLOAD_BYTES,
    inspect_files,
    parse_selected_sources,
)
from backend.services.consolidation.profiling import profile_dataframe
from backend.services.consolidation.exports import workbook_bytes
from backend.services.consolidation.relationships import (
    RelationshipLimitError,
    detect_relationship_candidates,
    score_single_relationship,
    validate_key_relationship,
)
from backend.services.consolidation.projects import ConsolidationError
from backend.services.data_sessions import DataSessionError
from backend.services.projected_settings import (
    ProjectedSettingsError,
    verify_projected_company,
    verify_projected_company_write,
)

router = APIRouter(prefix="/consolidation", tags=["consolidation"])


def authorize_company_context(
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> None:
    if not company_id:
        return
    try:
        verify_projected_company(current_user, company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def authorize_company_write_context(
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> None:
    if not company_id:
        return
    try:
        verify_projected_company_write(current_user, company_id)
    except ProjectedSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (ConsolidationError, DataSessionError)):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=422, detail=str(exc))


def _read_uploads(files: list[UploadFile]) -> list[tuple[str, bytes]]:
    if not files:
        raise HTTPException(status_code=422, detail="Selecciona al menos un archivo.")
    uploads = []
    total_bytes = 0
    try:
        if len(files) > MAX_FILES_PER_REQUEST:
            raise HTTPException(
                status_code=422,
                detail=f"Se admiten hasta {MAX_FILES_PER_REQUEST} archivos por carga.",
            )
        for file in files:
            content = file.file.read(MAX_FILE_BYTES + 1)
            if len(content) > MAX_FILE_BYTES:
                raise HTTPException(status_code=413, detail="Cada archivo debe ocupar como máximo 20 MiB.")
            total_bytes += len(content)
            if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="El conjunto de archivos supera el límite de 50 MiB.")
            uploads.append((file.filename or "", content))
    finally:
        for file in files:
            file.file.close()
    return uploads


def _parse_selections(value: str) -> list[SourceSelection]:
    if len(value) > 64_000:
        raise HTTPException(status_code=413, detail="La configuración de hojas supera el límite permitido.")
    try:
        raw = json.loads(value)
        if not isinstance(raw, list):
            raise ValueError("La selección de hojas debe ser una lista.")
        return [SourceSelection.model_validate(item) for item in raw]
    except (json.JSONDecodeError, TypeError, ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="La selección de archivos u hojas no es válida.") from exc


def _profile_source(project_id: str, source_id: str, owner_id: str, company_id: str | None) -> dict:
    with project_service.access_source(project_id, source_id, owner_id, company_id) as (source, dataframe):
        return {
            "source_id": source.source_id,
            "logical_name": source.logical_name,
            **profile_dataframe(dataframe),
        }


def _relationship_tables(project_id: str, owner_id: str, company_id: str | None) -> list[dict]:
    tables = []
    for source in project_service.list_project_sources(project_id, owner_id, company_id):
        with project_service.access_source(project_id, source["source_id"], owner_id, company_id) as (item, dataframe):
            tables.append({
                "source_id": item.source_id,
                "logical_name": item.logical_name,
                "dataframe": dataframe,
            })
    return tables


def _relationship_validation(
    relationship: dict,
    project_id: str,
    owner_id: str,
    company_id: str | None,
) -> dict:
    with project_service.access_source(project_id, relationship["source_id"], owner_id, company_id) as (_, source_dataframe):
        with project_service.access_source(project_id, relationship["target_id"], owner_id, company_id) as (target_meta, target):
            if relationship["created_by"] == "automatic" and len(relationship["source_columns"]) == 1:
                validation = score_single_relationship(
                    relationship["source_id"], relationship["source_table"], source_dataframe,
                    relationship["source_columns"][0],
                    relationship["target_id"], relationship["target_table"], target,
                    relationship["target_columns"][0], relationship["cardinality"],
                )
            else:
                validation = validate_key_relationship(
                    source_dataframe,
                    relationship["source_columns"],
                    target,
                    relationship["target_columns"],
                    expected_cardinality=relationship["cardinality"],
                )
    # El cálculo automático también devuelve una propuesta. Solo importar métricas.
    metrics = {key: value for key, value in validation.items()
               if key in RelationshipValidationResponse.model_fields and key != "relationship_id"}
    return {"relationship_id": relationship["relationship_id"], **metrics}


@router.post("/projects", response_model=ConsolidationProjectResponse, status_code=201,
            dependencies=[Depends(authorize_company_write_context)])
def create_project(
    request: ConsolidationProjectCreate,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.create_project(
            current_user["id"], company_id, request.name, request.description,
        )
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.get("/projects", response_model=ConsolidationProjectListResponse,
            dependencies=[Depends(authorize_company_context)])
def read_projects(
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return {"projects": project_service.list_projects(current_user["id"], company_id)}
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}", response_model=ConsolidationProjectResponse,
            dependencies=[Depends(authorize_company_context)])
def read_project(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.get_project(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.patch("/projects/{project_id}", response_model=ConsolidationProjectResponse,
              dependencies=[Depends(authorize_company_write_context)])
def update_project(
    project_id: str,
    request: ConsolidationProjectUpdate,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.update_project(
            project_id, current_user["id"], company_id,
            name=request.name, description=request.description,
        )
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}", status_code=204,
               dependencies=[Depends(authorize_company_write_context)])
def remove_project(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        project_service.delete_project(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.post("/projects/{project_id}/save", response_model=ConsolidationProjectResponse,
             dependencies=[Depends(authorize_company_write_context)])
def save_consolidation_project(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.persist_project(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/model", response_model=DataModelSaveResponse,
            dependencies=[Depends(authorize_company_context)])
def read_data_model(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.get_model_configuration(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.put("/projects/{project_id}/model", response_model=DataModelSaveResponse,
            dependencies=[Depends(authorize_company_write_context)])
def update_data_model(
    project_id: str,
    request: DataModelUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        available = {source["source_id"] for source in project_service.list_project_sources(
            project_id, current_user["id"], company_id,
        )}
        unknown = [table.source_id for table in request.tables if table.source_id not in available]
        if unknown:
            raise ConsolidationError("Una o más tablas no pertenecen a las fuentes disponibles del proyecto.", 422)
        return project_service.update_model_configuration(
            project_id, current_user["id"], company_id,
            request.model_dump(include={"tables", "viewport", "auto_generated"}), request.expected_revision,
        )
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/model/auto-build",
             dependencies=[Depends(authorize_company_write_context)])
def build_automatic_data_model(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return modeler_service.build_automatic_model(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/model/validate",
             dependencies=[Depends(authorize_company_context)])
def validate_data_model(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return modeler_service.validate_model(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/relationships/detect", response_model=RelationshipListResponse,
             dependencies=[Depends(authorize_company_write_context)])
def detect_project_relationships(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        suggestions = detect_relationship_candidates(
            _relationship_tables(project_id, current_user["id"], company_id),
        )
        relationships = project_service.store_relationships(
            project_id, current_user["id"], company_id, suggestions,
        )
        return {"project_id": project_id, "relationships": relationships}
    except RelationshipLimitError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/relationships", response_model=RelationshipListResponse,
            dependencies=[Depends(authorize_company_context)])
def read_project_relationships(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return {
            "project_id": project_id,
            "relationships": project_service.list_project_relationships(
                project_id, current_user["id"], company_id,
            ),
        }
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/relationships", response_model=RelationshipSuggestionResponse,
             status_code=201, dependencies=[Depends(authorize_company_write_context)])
def create_project_relationship(
    project_id: str,
    request: ManualRelationshipCreate,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        tables = {table["source_id"]: table for table in _relationship_tables(project_id, current_user["id"], company_id)}
        source = tables.get(request.source_id)
        target = tables.get(request.target_id)
        if source is None or target is None:
            raise ConsolidationError("Una de las fuentes seleccionadas no está disponible.")
        validation = validate_key_relationship(
            source["dataframe"], request.source_columns,
            target["dataframe"], request.target_columns,
            expected_cardinality=request.cardinality,
        )
        if not validation["matched_records"] or validation["cardinality"] != request.cardinality:
            raise ConsolidationError("Las claves seleccionadas no coinciden con la cardinalidad declarada.", 422)
        relationship_id = str(uuid4())
        relationship = {
            "relationship_id": relationship_id,
            "source_id": request.source_id,
            "source_table": source["logical_name"],
            "source_columns": request.source_columns,
            "target_id": request.target_id,
            "target_table": target["logical_name"],
            "target_columns": request.target_columns,
            "cardinality": validation["cardinality"],
            "filter_direction": request.filter_direction,
            "confidence": None,
            "confidence_band": "manual",
            "evidence": {},
            "matched_unique_values": validation["matched_unique_values"],
            "matched_records": validation["matched_records"],
            "unmatched_records": validation["unmatched_records"],
            "unique_value_coverage": validation["unique_value_coverage"],
            "row_coverage": validation["row_coverage"],
            "source_unique_values": validation["source_unique_values"],
            "target_unique_values": validation["target_unique_values"],
            "source_duplicates": validation["source_duplicates"],
            "target_duplicates": validation["target_duplicates"],
            "source_nulls": validation["source_nulls"],
            "target_nulls": validation["target_nulls"],
            "risk_of_multiplication": validation["risk_of_multiplication"],
            "sample_matches": validation["sample_matches"],
            "sample_unmatched": validation["sample_unmatched"],
            "warnings": validation["warnings"],
            "explanation": "Relación creada manualmente y validada contra los valores actuales de ambas fuentes.",
            "status": "proposed",
            "validation_state": "full",
            "created_by": "manual",
        }
        return project_service.create_relationship(project_id, current_user["id"], company_id, relationship)
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/relationships/{relationship_id}/validate",
             response_model=RelationshipValidationResponse,
             dependencies=[Depends(authorize_company_write_context)])
def validate_project_relationship(
    project_id: str,
    relationship_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        relationship = next(
            (item for item in project_service.list_project_relationships(project_id, current_user["id"], company_id)
             if item["relationship_id"] == relationship_id),
            None,
        )
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        validation = _relationship_validation(relationship, project_id, current_user["id"], company_id)
        project_service.update_relationship_status(
            project_id, relationship_id, current_user["id"], company_id,
            relationship["status"], validation,
        )
        return validation
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/relationships/{relationship_id}/decision",
             response_model=RelationshipSuggestionResponse,
             dependencies=[Depends(authorize_company_write_context)])
def decide_project_relationship(
    project_id: str,
    relationship_id: str,
    request: RelationshipDecisionRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        relationship = next((item for item in relationships if item["relationship_id"] == relationship_id), None)
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        validation = None
        status = "rejected"
        if request.decision == "confirm":
            if relationship["validation_state"] != "full":
                raise ConsolidationError("Valida todas las filas antes de confirmar esta sugerencia muestreada.", 409)
            validation = _relationship_validation(relationship, project_id, current_user["id"], company_id)
            status = "confirmed"
        return project_service.update_relationship_status(
            project_id, relationship_id, current_user["id"], company_id, status, validation,
        )
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.patch("/projects/{project_id}/relationships/{relationship_id}",
              response_model=RelationshipSuggestionResponse,
              dependencies=[Depends(authorize_company_write_context)])
def update_project_relationship(
    project_id: str,
    relationship_id: str,
    request: RelationshipUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        relationship = next((item for item in relationships if item["relationship_id"] == relationship_id), None)
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        source_columns = request.source_columns if request.source_columns is not None else relationship["source_columns"]
        target_columns = request.target_columns if request.target_columns is not None else relationship["target_columns"]
        cardinality = request.cardinality or relationship["cardinality"]
        with project_service.access_source(
            project_id, relationship["source_id"], current_user["id"], company_id,
        ) as (_, source_frame):
            with project_service.access_source(
                project_id, relationship["target_id"], current_user["id"], company_id,
            ) as (_, target_frame):
                validation = validate_key_relationship(
                    source_frame, source_columns, target_frame, target_columns,
                    expected_cardinality=cardinality,
                )
        if not validation["matched_records"] or validation["cardinality"] != cardinality:
            raise ConsolidationError("Las claves editadas no coinciden con la cardinalidad observada.", 422)
        if cardinality != "N:N" and not validation["valid"]:
            raise ConsolidationError("Las claves editadas no superan las validaciones de relación.", 422)
        if relationship["status"] == "confirmed" and not validation["valid"]:
            raise ConsolidationError("No se puede conservar confirmada una relación editada que no supera la validación.", 422)
        updates = {
            "source_columns": source_columns,
            "target_columns": target_columns,
            "cardinality": validation["cardinality"],
            **validation,
        }
        if source_columns != relationship["source_columns"] or target_columns != relationship["target_columns"]:
            updates.update(created_by="manual", confidence=None, confidence_band="manual", evidence={},
                           candidate_discovery_sampled=False, validation_state="full",
                           explanation="Claves editadas y validadas manualmente sobre ambas fuentes.")
        return project_service.update_relationship_filter_direction(
            project_id, relationship_id, current_user["id"], company_id, request.filter_direction, updates,
        )
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}/relationships/{relationship_id}", status_code=204,
               dependencies=[Depends(authorize_company_write_context)])
def remove_project_relationship(
    project_id: str,
    relationship_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        project_service.remove_relationship(project_id, relationship_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.get("/projects/{project_id}/sources/data-lineal", response_model=DataLinealSourceListResponse,
            dependencies=[Depends(authorize_company_context)])
def read_data_lineal_sources(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        project_service.get_project(project_id, current_user["id"], company_id)
        return {"sources": project_service.list_data_lineal_sources(current_user["id"], company_id)}
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/sources/from-dataset", response_model=ConsolidationSourceResponse, status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def import_data_lineal_source(
    project_id: str,
    request: DataLinealSourceImportRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.add_data_lineal_source(
            project_id, current_user["id"], company_id,
            request.dataset_id, request.logical_name, request.version,
        )
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/sources/inspect", response_model=SourceInspectionResponse,
             dependencies=[Depends(authorize_company_write_context)])
def inspect_project_sources(
    project_id: str,
    files: list[UploadFile] = File(...),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        project_service.get_project(project_id, current_user["id"], company_id)
        return {"files": inspect_files(_read_uploads(files))}
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/sources", response_model=ConsolidationSourceAddResponse, status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def add_project_sources(
    project_id: str,
    files: list[UploadFile] = File(...),
    selections: str = Form(...),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        project_service.get_project(project_id, current_user["id"], company_id)
        uploads = _read_uploads(files)
        entries = parse_selected_sources(uploads, _parse_selections(selections))
        sources = project_service.add_uploaded_sources(
            project_id, current_user["id"], company_id, entries,
        )
        return {"sources": sources}
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/sources", response_model=ConsolidationSourceListResponse,
            dependencies=[Depends(authorize_company_context)])
def read_project_sources(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return {"sources": project_service.list_project_sources(project_id, current_user["id"], company_id)}
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}/sources/{source_id}", status_code=204,
               dependencies=[Depends(authorize_company_write_context)])
def remove_project_source(
    project_id: str,
    source_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        project_service.delete_source(project_id, source_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.get("/projects/{project_id}/sources/{source_id}/preview", response_model=SourcePreviewResponse,
            dependencies=[Depends(authorize_company_context)])
def preview_project_source(
    project_id: str,
    source_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        with project_service.access_source(project_id, source_id, current_user["id"], company_id) as (source, dataframe):
            start = (page - 1) * page_size
            sample = dataframe.iloc[start:start + page_size]
            records = json.loads(sample.to_json(orient="records", date_format="iso", force_ascii=False))
            return {
                "source_id": source_id,
                "rows": len(dataframe),
                "columns": [str(column) for column in dataframe.columns],
                "page": page,
                "page_size": page_size,
                "records": records,
            }
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/sources/{source_id}/profile", response_model=SourceProfileResponse,
            dependencies=[Depends(authorize_company_context)])
def profile_project_source(
    project_id: str,
    source_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return _profile_source(project_id, source_id, current_user["id"], company_id)
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/profile", response_model=ProjectProfilesResponse,
             dependencies=[Depends(authorize_company_context)])
def profile_project(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        return {
            "project_id": project_id,
            "sources": [
                _profile_source(project_id, source["source_id"], current_user["id"], company_id)
                for source in sources
            ],
        }
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


def _pipeline_map(project_id: str, owner_id: str, company_id: str | None) -> tuple[dict, dict[str, dict]]:
    configuration = project_service.get_processing_configuration(project_id, owner_id, company_id)
    return configuration, {item["pipeline_id"]: item for item in configuration["pipelines"]}


def _source_loader(project_id: str, owner_id: str, company_id: str | None):
    def load(source_id: str):
        with project_service.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
            return dataframe
    return load


@router.get("/projects/{project_id}/pipelines", response_model=ProcessingConfigurationResponse,
            dependencies=[Depends(authorize_company_context)])
def read_pipelines(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return execution_service.recover_interrupted(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/pipelines", response_model=PipelineWriteResponse, status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def create_pipeline(
    project_id: str,
    request: PipelineUpsertRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        definition = request.model_dump(exclude={"expected_revision"})
        definition["pipeline_id"] = str(uuid4())
        return project_service.save_pipeline_definition(
            project_id, current_user["id"], company_id, definition, request.expected_revision,
        )
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.put("/projects/{project_id}/pipelines/{pipeline_id}", response_model=PipelineWriteResponse,
            dependencies=[Depends(authorize_company_write_context)])
def update_pipeline(
    project_id: str,
    pipeline_id: str,
    request: PipelineUpsertRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        configuration, pipelines = _pipeline_map(project_id, current_user["id"], company_id)
        if pipeline_id not in pipelines:
            raise ConsolidationError("Pipeline no disponible.")
        definition = request.model_dump(exclude={"expected_revision"})
        definition["pipeline_id"] = pipeline_id
        return project_service.save_pipeline_definition(
            project_id, current_user["id"], company_id, definition, request.expected_revision,
        )
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}/pipelines/{pipeline_id}", dependencies=[Depends(authorize_company_write_context)])
def remove_pipeline(
    project_id: str,
    pipeline_id: str,
    expected_revision: int = Query(ge=0),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.delete_pipeline_definition(
            project_id, current_user["id"], company_id, pipeline_id, expected_revision,
        )
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/pipelines/{pipeline_id}/preview", response_model=PipelinePreviewResponse,
             dependencies=[Depends(authorize_company_context)])
def preview_pipeline(
    project_id: str,
    pipeline_id: str,
    request: PipelinePreviewRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        configuration, pipelines = _pipeline_map(project_id, current_user["id"], company_id)
        if pipeline_id not in pipelines:
            raise ConsolidationError("Pipeline no disponible.")
        result = transform_service.execute_pipeline(
            pipeline_id, pipelines, _source_loader(project_id, current_user["id"], company_id),
        )
        return {
            "pipeline_id": pipeline_id,
            "revision": configuration["revision"],
            **transform_service.preview_payload(result, offset=request.offset, limit=request.limit),
        }
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/pipelines/{pipeline_id}/execute", response_model=PipelineExecutionResponse,
             status_code=202, dependencies=[Depends(authorize_company_write_context)])
def execute_pipeline(
    project_id: str,
    pipeline_id: str,
    background_tasks: BackgroundTasks,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        execution = execution_service.submit(
            project_id, current_user["id"], company_id, pipeline_id,
        )
        background_tasks.add_task(
            execution_service.run_execution,
            execution["execution_id"],
            _source_loader(project_id, current_user["id"], company_id),
        )
        return execution
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/executions/{execution_id}", response_model=PipelineExecutionResponse,
            dependencies=[Depends(authorize_company_context)])
def read_pipeline_execution(
    project_id: str,
    execution_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return execution_service.get_execution(project_id, current_user["id"], company_id, execution_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/executions/{execution_id}/cancel", response_model=PipelineExecutionResponse,
             dependencies=[Depends(authorize_company_write_context)])
def cancel_pipeline_execution(
    project_id: str,
    execution_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return execution_service.request_cancel(project_id, current_user["id"], company_id, execution_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/joins/diagnose", response_model=JoinDiagnosticResponse,
             dependencies=[Depends(authorize_company_context)])
def diagnose_project_join(
    project_id: str,
    request: JoinDiagnosticRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        loader = _source_loader(project_id, current_user["id"], company_id)
        left, right = loader(request.left_source_id), loader(request.right_source_id)
        params = request.model_dump(exclude={"left_source_id", "right_source_id"})
        return transform_service.diagnose_join(left, right, params)
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/quality/rules", dependencies=[Depends(authorize_company_context)])
def read_quality_rules(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        configuration = project_service.get_processing_configuration(project_id, current_user["id"], company_id)
        return {
            "project_id": project_id,
            "revision": configuration["revision"],
            "rules": configuration["quality_rules"],
        }
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.put("/projects/{project_id}/quality/rules", dependencies=[Depends(authorize_company_write_context)])
def update_quality_rules(
    project_id: str,
    request: QualityRulesUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.save_quality_rules(
            project_id, current_user["id"], company_id,
            [rule.model_dump() for rule in request.rules], request.expected_revision,
        )
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/quality/run", response_model=QualityRunResponse,
             dependencies=[Depends(authorize_company_context)])
def run_quality_checks(
    project_id: str,
    request: QualityRunRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        configuration = project_service.get_processing_configuration(project_id, current_user["id"], company_id)
        with project_service.access_source(project_id, request.source_id, current_user["id"], company_id) as (_, dataframe):
            rules = [rule for rule in configuration["quality_rules"] if rule["source_id"] == request.source_id]
            result = transform_service.analyze_quality(
                dataframe, rules, _source_loader(project_id, current_user["id"], company_id),
                offset=request.offset, limit=request.limit,
            )
        return {"project_id": project_id, "source_id": request.source_id, "revision": configuration["revision"], **result}
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/analytics/catalog", dependencies=[Depends(authorize_company_context)])
def read_analytics_catalog(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/analytics/indicators", response_model=AnalyticsIndicatorAvailabilityResponse,
            dependencies=[Depends(authorize_company_context)])
def read_analytics_indicators(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        evaluation = analytics_indicator_availability.evaluate_project_indicators(
            catalog=context["catalog"], sources=sources, relationships=relationships,
            source_loader=_source_loader(project_id, current_user["id"], company_id),
            project_id=project_id, owner_id=current_user["id"], company_id=company_id,
            revision=context["revision"],
        )
        latest = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if latest["revision"] != context["revision"]:
            raise ConsolidationError("Las fuentes o el catálogo cambiaron durante la evaluación; vuelve a cargar los indicadores.", 409)
        return evaluation
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/indicators/execute", response_model=AnalyticsIndicatorExecuteResponse,
             dependencies=[Depends(authorize_company_context)])
def execute_analytics_indicator(
    project_id: str,
    request: AnalyticsIndicatorExecuteRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    owner_id = current_user["id"]
    source_loader = _source_loader(project_id, owner_id, company_id)
    try:
        context = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        if context["revision"] != request.expected_revision:
            raise ConsolidationError("El proyecto cambió; actualiza la disponibilidad de KPIs antes de ejecutar.", 409)
        sources = project_service.list_project_sources(project_id, owner_id, company_id)
        relationships = project_service.list_project_relationships(project_id, owner_id, company_id)
        prepared = analytics_indicator_availability.prepare_project_indicators(
            catalog=context["catalog"], sources=sources, relationships=relationships,
            source_loader=source_loader, project_id=project_id, owner_id=owner_id,
            company_id=company_id, revision=context["revision"],
        )
        latest = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        with analytics_engine.query_slot():
            result = analytics_indicator_availability.execute_project_indicator(
                prepared=prepared, candidate_id=request.candidate_id,
                expected_revision=request.expected_revision, current_revision=latest["revision"],
                dimension_id=request.dimension_id, visualization=request.visualization,
                source_loader=source_loader, owner_id=owner_id, company_id=company_id,
                project_id=project_id,
            )
        latest = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        if latest["revision"] != request.expected_revision:
            raise ConsolidationError("El proyecto cambió durante la consulta; descarta el resultado y vuelve a ejecutarlo.", 409)
        return result
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ConsolidationError as exc:
        raise _http_error(exc) from exc
    except (DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


def _prepare_indicator_draft_context(
    project_id: str, owner_id: str, company_id: str | None, expected_revision: int,
):
    project = project_service.get_project(project_id, owner_id, company_id)
    if project.get("storage_mode") != "persistent":
        raise ConsolidationError("Guarda el proyecto de Consolidación antes de guardar KPIs como borradores.", 409)
    context = project_service.get_semantic_catalog(project_id, owner_id, company_id)
    if context["revision"] != expected_revision:
        raise ConsolidationError("El proyecto cambió; actualiza los KPIs disponibles antes de guardar el borrador.", 409)
    sources = project_service.list_project_sources(project_id, owner_id, company_id)
    relationships = project_service.list_project_relationships(project_id, owner_id, company_id)
    prepared = analytics_indicator_availability.prepare_project_indicators(
        catalog=context["catalog"], sources=sources, relationships=relationships,
        source_loader=_source_loader(project_id, owner_id, company_id),
        project_id=project_id, owner_id=owner_id, company_id=company_id, revision=context["revision"],
    )
    latest = project_service.get_semantic_catalog(project_id, owner_id, company_id)
    if latest["revision"] != expected_revision:
        raise ConsolidationError("El proyecto cambió durante la validación del borrador; vuelve a cargar los KPIs.", 409)
    return prepared


@router.get("/projects/{project_id}/analytics/indicator-drafts",
            dependencies=[Depends(authorize_company_context)])
def read_analytics_indicator_drafts(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        project = project_service.get_project(project_id, current_user["id"], company_id)
        if project.get("storage_mode") != "persistent":
            raise ConsolidationError("Los borradores KPI requieren un proyecto persistente.", 409)
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        return analytics_indicator_drafts.list_indicator_drafts(
            current_user["id"], company_id, project_id, context["revision"],
        )
    except analytics_indicator_drafts.IndicatorDraftError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/indicator-drafts", status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def create_analytics_indicator_draft(
    project_id: str,
    request: AnalyticsIndicatorDraftCreateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        prepared = _prepare_indicator_draft_context(
            project_id, current_user["id"], company_id, request.expected_project_revision,
        )
        items = analytics_indicator_availability.validate_indicator_draft_items(
            prepared, [item.model_dump(mode="json") for item in request.items],
        )
        result = analytics_indicator_drafts.create_indicator_draft(
            current_user["id"], company_id, project_id, name=request.name,
            project_revision=request.expected_project_revision, items=items,
        )
        latest = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        result["stale"] = latest["revision"] != request.expected_project_revision
        return result
    except analytics_indicator_drafts.IndicatorDraftError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.put("/projects/{project_id}/analytics/indicator-drafts/{draft_id}",
            dependencies=[Depends(authorize_company_write_context)])
def update_analytics_indicator_draft(
    project_id: str,
    draft_id: UUID,
    request: AnalyticsIndicatorDraftUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        prepared = _prepare_indicator_draft_context(
            project_id, current_user["id"], company_id, request.expected_project_revision,
        )
        items = analytics_indicator_availability.validate_indicator_draft_items(
            prepared, [item.model_dump(mode="json") for item in request.items],
        )
        result = analytics_indicator_drafts.update_indicator_draft(
            current_user["id"], company_id, project_id, str(draft_id),
            expected_draft_revision=request.expected_draft_revision, name=request.name,
            project_revision=request.expected_project_revision, items=items,
        )
        latest = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        result["stale"] = latest["revision"] != request.expected_project_revision
        return result
    except analytics_indicator_drafts.IndicatorDraftError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}/analytics/indicator-drafts/{draft_id}", status_code=204,
               dependencies=[Depends(authorize_company_write_context)])
def delete_analytics_indicator_draft(
    project_id: str,
    draft_id: UUID,
    expected_revision: int = Query(ge=1),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        project = project_service.get_project(project_id, current_user["id"], company_id)
        if project.get("storage_mode") != "persistent":
            raise ConsolidationError("Los borradores KPI requieren un proyecto persistente.", 409)
        analytics_indicator_drafts.delete_indicator_draft(
            current_user["id"], company_id, project_id, str(draft_id), expected_revision,
        )
    except IndicatorDraftError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except ConsolidationError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=204)


@router.post("/projects/{project_id}/analytics/indicators/preview", dependencies=[Depends(authorize_company_context)])
def preview_analytics_indicator(
    project_id: str,
    request: AnalyticsIndicatorConfigureRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if context["revision"] != request.expected_revision:
            raise HTTPException(status_code=409, detail="El catálogo cambió; recarga antes de previsualizar el indicador.")
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        candidate = compile_indicator(
            request.template_id, request.mappings, context["catalog"], measure_id=f"preview-{uuid4().hex}",
            name=request.name, currency=request.currency, unit=request.unit,
        )
        proposed_catalog = {**context["catalog"], "measures": [*context["catalog"].get("measures", []), candidate]}
        validated_catalog = validate_catalog(proposed_catalog, sources)
        template = get_template(request.template_id)
        if request.query is None:
            return {"project_id": project_id, "revision": context["revision"], "valid": True,
                    "formula": template["formula"], "measure": candidate, "result": None,
                    "diagnostics": ["La configuración es válida; agrega dimensiones/período para obtener un resultado de vista previa."]}
        query = request.query.model_dump(mode="json")
        query["measure_ids"] = [candidate["measure_id"]]
        query["fact_source_id"] = None
        query["include_subtotals"] = False
        with analytics_engine.query_slot():
            result = analytics_engine.run_query(
                catalog=validated_catalog,
                relationships=project_service.list_project_relationships(project_id, current_user["id"], company_id),
                sources=sources,
                request=query,
                source_loader=_source_loader(project_id, current_user["id"], company_id),
                owner_id=current_user["id"], company_id=company_id, project_id=project_id,
                revision=context["revision"], use_cache=False,
            )
        return {"project_id": project_id, "revision": context["revision"], "valid": True,
                "formula": template["formula"], "measure": candidate, "result": result,
                "diagnostics": template["limitations"]}
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/indicators", status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def configure_analytics_indicator(
    project_id: str,
    request: AnalyticsIndicatorConfigureRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if context["revision"] != request.expected_revision:
            raise HTTPException(status_code=409, detail="El catálogo cambió; recarga antes de guardar el indicador.")
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        measure = compile_indicator(
            request.template_id, request.mappings, context["catalog"], measure_id=str(uuid4()),
            name=request.name, currency=request.currency, unit=request.unit,
        )
        catalog = validate_catalog(
            {**context["catalog"], "measures": [*context["catalog"].get("measures", []), measure]}, sources,
        )
        saved = project_service.save_semantic_catalog(
            project_id, current_user["id"], company_id, catalog, request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, **saved, "measure": next(item for item in catalog["measures"] if item["measure_id"] == measure["measure_id"])}
    except HTTPException:
        raise
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/drill-through", dependencies=[Depends(authorize_company_context)])
def analytics_drill_through(
    project_id: str,
    request: AnalyticsDrillThroughRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if context["revision"] != request.expected_revision:
            raise HTTPException(status_code=409, detail="El proyecto cambió; recarga el análisis antes de investigar el detalle.")
        query = request.query.model_dump(mode="json")
        with analytics_engine.query_slot():
            return analytics_engine.run_drillthrough(
                catalog=context["catalog"],
                relationships=project_service.list_project_relationships(project_id, current_user["id"], company_id),
                sources=project_service.list_project_sources(project_id, current_user["id"], company_id),
                measure_id=request.measure_id, request=query, dimension_keys=request.dimension_keys,
                columns=request.columns, columns_by_source=request.columns_by_source,
                search=request.search,
                sort_by=[item.model_dump() for item in request.sort_by],
                sort_by_by_source={key: [item.model_dump() for item in values] for key, values in request.sort_by_by_source.items()},
                offset=request.offset, limit=request.limit,
                source_loader=_source_loader(project_id, current_user["id"], company_id),
            )
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except HTTPException:
        raise
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.put("/projects/{project_id}/analytics/catalog", dependencies=[Depends(authorize_company_write_context)])
def update_analytics_catalog(
    project_id: str,
    request: AnalyticsCatalogUpdateRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        catalog_request = request.model_dump(exclude={"expected_revision"})
        project_service.validate_semantic_catalog_governance(
            project_id, current_user["id"], company_id, catalog_request, request.expected_revision,
        )
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        catalog = validate_catalog(catalog_request, sources)
        for saved_query in catalog["saved_queries"]:
            query = AnalyticsQueryRequest.model_validate(saved_query["query"])
            analytics_engine.build_query_plan(catalog, relationships, sources, query.model_dump(mode="json"))
        result = project_service.save_semantic_catalog(
            project_id, current_user["id"], company_id, catalog, request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, **result}
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/measures/approve",
             dependencies=[Depends(authorize_company_write_context)])
def approve_analytics_measures(
    project_id: str,
    request: AnalyticsMeasureApprovalRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        result = project_service.approve_semantic_measures(
            project_id, current_user["id"], company_id,
            [item.model_dump() for item in request.measures],
            request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, **result}
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/measures/{measure_id}/archive",
             dependencies=[Depends(authorize_company_write_context)])
def archive_analytics_measure(
    project_id: str,
    measure_id: str,
    request: AnalyticsMeasureArchiveRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        result = project_service.archive_approved_semantic_measure(
            project_id, current_user["id"], company_id, measure_id,
            request.expected_measure_version, request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, **result}
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/validate", dependencies=[Depends(authorize_company_context)])
def validate_analytics_query(
    project_id: str,
    request: AnalyticsQueryRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        plan = analytics_engine.build_query_plan(
            context["catalog"], relationships, sources, request.model_dump(mode="json"),
        )
        return {"project_id": project_id, "revision": context["revision"], "valid": True, "plan": plan}
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/auto-report", dependencies=[Depends(authorize_company_context)])
def generate_automatic_analytics_report(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    owner_id = current_user["id"]
    try:
        context = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        sources = project_service.list_project_sources(project_id, owner_id, company_id)
        relationships = project_service.list_project_relationships(project_id, owner_id, company_id)
        report = analytics_automatic_report.generate_automatic_report(
            catalog=context["catalog"],
            sources=sources,
            relationships=relationships,
            source_loader=_source_loader(project_id, owner_id, company_id),
            owner_id=owner_id,
            company_id=company_id,
            project_id=project_id,
            revision=context["revision"],
        )
        latest = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        if latest["revision"] != context["revision"]:
            raise ConsolidationError("Las fuentes o el catálogo cambiaron durante el borrador automático; vuelve a ejecutarlo.", 409)
        return report
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/query", response_model=AnalyticsQueryResponse,
             dependencies=[Depends(authorize_company_context)])
def execute_analytics_query(
    project_id: str,
    request: AnalyticsQueryRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        with analytics_engine.query_slot():
            return analytics_engine.run_query(
                catalog=context["catalog"],
                relationships=project_service.list_project_relationships(project_id, current_user["id"], company_id),
                sources=project_service.list_project_sources(project_id, current_user["id"], company_id),
                request=request.model_dump(mode="json"),
                source_loader=_source_loader(project_id, current_user["id"], company_id),
                owner_id=current_user["id"], company_id=company_id, project_id=project_id,
                revision=context["revision"],
            )
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except (ConsolidationError, DataSessionError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


def _excel_response(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"',
                             "Cache-Control": "private, no-store"})


@router.get("/projects/{project_id}/sources/{source_id}/export", dependencies=[Depends(authorize_company_context)])
def export_source(project_id: str, source_id: str,
                  company_id: str | None = Header(default=None, alias="X-AREX-Company"),
                  current_user: dict = Depends(get_current_user)) -> Response:
    try:
        with analytics_engine.query_slot(), project_service.access_source(
            project_id, source_id, current_user["id"], company_id
        ) as (_, frame):
            data = workbook_bytes(list(frame.columns), frame.itertuples(index=False, name=None), len(frame))
        return _excel_response(data, "AREX-fuente")
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/export", dependencies=[Depends(authorize_company_context)])
def export_analytics(project_id: str, request: AnalyticsQueryRequest, expected_revision: int = Query(ge=0),
                     company_id: str | None = Header(default=None, alias="X-AREX-Company"),
                     current_user: dict = Depends(get_current_user)) -> Response:
    owner = current_user["id"]
    try:
        context = project_service.get_semantic_catalog(project_id, owner, company_id)
        if expected_revision != context["revision"]:
            raise ConsolidationError("El modelo cambió. Ejecuta la consulta de nuevo.", 409)
        with analytics_engine.query_slot():
            query = request.model_dump(mode="json")
            # Cada nivel de subtotal puede aportar como máximo un registro por grupo.
            query.update(offset=0, limit=analytics_engine.MAX_QUERY_GROUPS * (1 + len(request.dimension_ids)) + 1)
            result = analytics_engine.run_query(
                catalog=context["catalog"], relationships=project_service.list_project_relationships(project_id, owner, company_id),
                sources=project_service.list_project_sources(project_id, owner, company_id),
                request=query, source_loader=_source_loader(project_id, owner, company_id),
                owner_id=owner, company_id=company_id, project_id=project_id, revision=expected_revision, use_cache=False,
            )
            if len(result["records"]) != result["total_rows"]:
                raise ConsolidationError("La consulta excede el límite de exportación completa.", 413)
            if project_service.get_semantic_catalog(project_id, owner, company_id)["revision"] != expected_revision:
                raise ConsolidationError("El modelo cambió durante la exportación. Repite la consulta.", 409)
            columns = result["columns"]
            numeric = {m["name"] for m in context["catalog"]["measures"]
                       if m["measure_id"] in request.measure_ids and m.get("result_type", "number") == "number"}
            if result.get("share"):
                numeric.add(result["share"]["column"])
            rows = ([record.get(c) for c in columns] for record in result["records"])
            data = workbook_bytes(columns, rows, result["total_rows"], numeric=numeric, totals=result.get("totals"))
        return _excel_response(data, "AREX-analisis")
    except analytics_engine.AnalyticsQueryError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    except (ConsolidationError, DataSessionError) as exc:
        raise _http_error(exc) from exc


@router.get("/projects/{project_id}/analytics/saved-queries", dependencies=[Depends(authorize_company_context)])
def read_saved_analytics_queries(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        return {"project_id": project_id, "revision": context["revision"], "queries": context["catalog"]["saved_queries"]}
    except ConsolidationError as exc:
        raise _http_error(exc) from exc


@router.post("/projects/{project_id}/analytics/saved-queries", status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def save_analytics_query(
    project_id: str,
    request: AnalyticsSavedQueryWriteRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if context["revision"] != request.expected_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recarga antes de guardar la consulta.", 409)
        from uuid import uuid4

        query_id = request.query_id or str(uuid4())
        catalog = context["catalog"]
        sources = project_service.list_project_sources(project_id, current_user["id"], company_id)
        relationships = project_service.list_project_relationships(project_id, current_user["id"], company_id)
        analytics_engine.build_query_plan(catalog, relationships, sources, request.query.model_dump(mode="json"))
        saved = list(catalog["saved_queries"])
        existing_index = next((index for index, item in enumerate(saved) if item["query_id"] == query_id), None)
        definition = {"query_id": query_id, "name": request.name.strip(), "query": request.query.model_dump(mode="json")}
        if existing_index is None:
            saved.append(definition)
        else:
            saved[existing_index] = definition
        catalog["saved_queries"] = saved
        result = project_service.save_semantic_catalog(
            project_id, current_user["id"], company_id, catalog, request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, "revision": result["revision"], "saved_query": definition}
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.delete("/projects/{project_id}/analytics/saved-queries/{query_id}",
               dependencies=[Depends(authorize_company_write_context)])
def delete_analytics_query(
    project_id: str,
    query_id: str,
    request: AnalyticsSavedQueryDeleteRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        context = project_service.get_semantic_catalog(project_id, current_user["id"], company_id)
        if context["revision"] != request.expected_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recarga antes de eliminar la consulta.", 409)
        catalog = context["catalog"]
        saved = [item for item in catalog["saved_queries"] if item["query_id"] != query_id]
        if len(saved) == len(catalog["saved_queries"]):
            raise ConsolidationError("La consulta guardada no existe.")
        catalog["saved_queries"] = saved
        result = project_service.save_semantic_catalog(
            project_id, current_user["id"], company_id, catalog, request.expected_revision,
        )
        clear_analytics_cache()
        return {"project_id": project_id, "revision": result["revision"], "deleted": query_id}
    except (ConsolidationError, TypeError, ValueError) as exc:
        raise _http_error(exc) from exc


def _mdm_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (mdm_service.MdmError, mdm_storage.MdmStorageError)):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, MdmJobError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, (ConsolidationError, DataSessionError)):
        return _http_error(exc)
    return HTTPException(status_code=422, detail=str(exc))


def _limit_mdm_run(endpoint):
    @wraps(endpoint)
    def wrapped(*args, **kwargs):
        try:
            with mdm_service.run_slot():
                return endpoint(*args, **kwargs)
        except mdm_service.MdmError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return wrapped


def _mdm_project(project_id: str, current_user: dict[str, str], company_id: str | None) -> dict:
    project = project_service.get_project(project_id, current_user["id"], company_id)
    if project["storage_mode"] != "persistent":
        raise HTTPException(status_code=409, detail="Guarda el proyecto de Consolidación como persistente antes de usar Datos Maestros.")
    return project


def _mdm_validate_domain_sources(project_id: str, owner_id: str, company_id: str | None,
                                 definition: dict) -> None:
    available = {item["source_id"]: item for item in project_service.list_project_sources(project_id, owner_id, company_id)}
    mapped_attributes: set[str] = set()
    for mapping in definition["source_mappings"]:
        source_id = mapping["source_id"]
        if source_id not in available:
            raise HTTPException(status_code=422, detail="El dominio referencia una fuente que no pertenece al proyecto.")
        try:
            UUID(source_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="El identificador de fuente no es válido.") from exc
        mapped_attributes.update(mapping["attributes"])
        with project_service.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
            columns = set(map(str, dataframe.columns))
        required_columns = [*mapping["record_key_columns"], *mapping["attributes"].values()]
        if any(column not in columns for column in required_columns):
            raise HTTPException(status_code=409, detail=f"El mapeo de «{available[source_id]['logical_name']}» usa columnas no disponibles.")
    required_attributes = {item["attribute_id"] for item in definition["attributes"] if item["required"] or item["business_key"]}
    if required_attributes - mapped_attributes:
        raise HTTPException(status_code=422, detail="Mapea todos los atributos obligatorios y claves empresariales a una fuente.")


def _mdm_current_fingerprints(project_id: str, owner_id: str, company_id: str | None,
                              definition: dict) -> dict[str, str]:
    from backend.services.consolidation import storage as project_storage

    fingerprints: dict[str, str] = {}
    available_sources = {item["source_id"] for item in project_service.list_project_sources(
        project_id, owner_id, company_id,
    )}
    for mapping in definition["source_mappings"]:
        if mapping["source_id"] not in available_sources:
            continue
        with project_service.access_source(project_id, mapping["source_id"], owner_id, company_id) as (_, dataframe):
            fingerprints[mapping["source_id"]] = project_storage.semantic_fingerprint(dataframe)
    return fingerprints


def _mdm_dictionary_rules(project_id: str, domain: dict, owner_id: str,
                          company_id: str | None) -> tuple[dict[str, dict[str, str]], int]:
    rules: dict[str, dict[str, str]] = {}
    total = mdm_storage.list_dictionary(project_id, domain["domain_id"], owner_id, company_id,
                                        offset=0, limit=1)["total"]
    if total > 10_000:
        raise mdm_service.MdmError("El diccionario supera el límite de 10.000 entradas por ejecución.", 413)
    attributes = {item["attribute_id"]: item for item in domain["attributes"]}
    for offset in range(0, total, 100):
        page = mdm_storage.list_dictionary(project_id, domain["domain_id"], owner_id, company_id,
                                           offset=offset, limit=min(100, total - offset))
        for entry in page["entries"]:
            attribute = attributes.get(entry["attribute_id"])
            if attribute is None:
                continue
            original = mdm_service.normalize_value(entry["original_value"], attribute["normalization"])
            if original is not None:
                rules.setdefault(entry["attribute_id"], {})[original] = entry["normalized_value"]
    return rules, total


def _execute_mdm_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
                     company_id: str | None, domain: dict, cancel_event: Event) -> None:
    started = monotonic()
    state: dict = {"stage": "preparing_sources", "warnings": [], "candidates_generated": 0}
    from backend.services.consolidation import storage as project_storage

    def report(stage: str, progress: float, processed: int = 0, total: int | None = None, **details) -> None:
        if cancel_event.is_set():
            raise mdm_service.MdmCancelled("Cancelación solicitada por el usuario.")
        if monotonic() - started > domain.get("max_runtime_seconds", 300):
            raise mdm_service.MdmError("La ejecución superó el límite de tiempo configurado.", 408)
        state.update({"stage": stage, "processed": processed, "total": total,
                      "elapsed_seconds": round(monotonic() - started, 3), **details})
        accepted = mdm_storage.update_run_progress(
            project_id, domain_id, run_id, owner_id, company_id, stage=stage,
            progress=max(0.0, min(0.99, progress)), processed_count=processed,
            total_count=total, execution_state=state,
        )
        if not accepted:
            raise mdm_service.MdmCancelled("La ejecución recibió una solicitud de cancelación.")

    try:
        report("preparing_sources", 0.02)
        previous_record_fingerprints = mdm_storage.get_record_fingerprints(
            project_id, domain_id, owner_id, company_id,
        )
        source_info = {
            item["source_id"]: item
            for item in project_service.list_project_sources(project_id, owner_id, company_id)
        }
        removed_source_ids = [mapping["source_id"] for mapping in domain["source_mappings"]
                              if mapping["source_id"] not in source_info]
        mapped = [(mapping, source_info[mapping["source_id"]]) for mapping in domain["source_mappings"]
                  if mapping["source_id"] in source_info]
        if removed_source_ids:
            state["warnings"].append({
                "code": "source_removed",
                "message": "Una o más fuentes fueron eliminadas del proyecto; sus miembros se marcarán para revisión.",
                "count": len(removed_source_ids),
            })
        total_rows = sum(int(info.get("rows") or 0) for _, info in mapped)
        if total_rows > mdm_service.MAX_SOURCE_ROWS:
            raise mdm_service.MdmError("El análisis supera el límite MDM de 50.000 registros.", 413)

        dictionary_rules, dictionary_count = _mdm_dictionary_rules(project_id, domain, owner_id, company_id)
        records: list[dict] = []
        fingerprints: dict[str, str] = {}
        mapped_cells = 0
        processed_rows = 0
        source_memory_bytes = 0
        for mapping, info in mapped:
            if cancel_event.is_set():
                raise mdm_service.MdmCancelled("Cancelación solicitada por el usuario.")
            source_id = mapping["source_id"]
            with project_service.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
                source_memory_bytes += int(dataframe.memory_usage(index=True, deep=True).sum())
                memory_limit = domain.get("max_memory_bytes", 512 * 1024 * 1024)
                if source_memory_bytes > memory_limit:
                    raise mdm_service.MdmError(
                        f"Las fuentes exceden el presupuesto MDM de {memory_limit:,} bytes de memoria estimada.", 413,
                    )
                fingerprint = project_storage.semantic_fingerprint(dataframe)
                mapped_cells += len(dataframe) * len(mapping["attributes"])
                if processed_rows + len(dataframe) > mdm_service.MAX_SOURCE_ROWS or mapped_cells > mdm_service.MAX_MAPPED_CELLS:
                    raise mdm_service.MdmError("El análisis supera los límites MDM de 50.000 registros o 500.000 celdas mapeadas.", 413)

                def preparation_progress(done: int, source_total: int) -> None:
                    global_done = processed_rows + done
                    fraction = global_done / max(total_rows, 1)
                    report("normalizing", 0.05 + 0.38 * fraction, global_done, total_rows,
                           records_prepared=global_done, source_name=info["logical_name"])

                records.extend(mdm_service.prepare_records(
                    mapping, dataframe, domain["attributes"], source_name=info["logical_name"],
                    source_revision=str(info.get("version") or info.get("dataset_version") or info["loaded_at"]),
                    source_fingerprint=fingerprint, source_updated_at=info["loaded_at"],
                    dictionary_by_attribute=dictionary_rules, progress_callback=preparation_progress,
                    is_cancelled=cancel_event.is_set,
                ))
                processed_rows += len(dataframe)
            fingerprints[source_id] = fingerprint

        report("building_indexes", 0.0, 0, len(records), records_prepared=len(records))
        change_summary = mdm_service.compare_record_fingerprints(
            previous_record_fingerprints, records, include_details=False,
        )
        record_fingerprints = [
            {"source_id": record["source_id"], "record_key": record["record_key"],
             "fingerprint": mdm_service.record_fingerprint(record),
             "source_revision": record["source_revision"]}
            for record in records
        ]
        state["source_changes"] = {key: change_summary[key] for key in (
            "records_added", "records_modified", "records_deleted", "records_unchanged",
        )}

        def candidate_progress(stage: str, processed: int, total: int) -> None:
            fraction = processed / max(total, 1)
            report(stage, fraction, processed, total,
                   records_prepared=len(records), candidate_pairs_processed=processed if stage == "scoring" else state.get("candidate_pairs_processed", 0))

        current_record_fingerprints = {
            (item["source_id"], item["record_key"]): item["fingerprint"]
            for item in record_fingerprints
        }
        changed_record_keys = {
            identity for identity, fingerprint in current_record_fingerprints.items()
            if previous_record_fingerprints.get(identity) != fingerprint
        }
        changed_record_keys.update(previous_record_fingerprints.keys() - current_record_fingerprints.keys())
        candidate_snapshot = mdm_storage.get_incremental_candidate_snapshot(
            project_id, domain_id, owner_id, company_id, domain_revision=domain["revision"],
            algorithm_version=mdm_service.ALGORITHM_VERSION,
            max_candidates=domain["max_candidates"],
        )
        incremental_reason = candidate_snapshot.get("reason", "incremental_snapshot_unavailable")
        changed_ratio_denominator = max(len(current_record_fingerprints), len(previous_record_fingerprints), 1)
        if candidate_snapshot.get("eligible") and len(changed_record_keys) / changed_ratio_denominator > 0.5:
            candidate_snapshot = {**candidate_snapshot, "eligible": False}
            incremental_reason = "change_ratio_exceeds_50_percent"

        generation_options = {
            "review_threshold": domain["review_threshold"],
            "match_threshold": domain["match_threshold"],
            "max_candidates": domain["max_candidates"],
            "max_block_size": domain.get("max_block_size", mdm_service.MAX_BLOCK_SIZE),
            "max_comparisons": domain.get("max_comparisons", domain["max_candidates"] * 20),
            "max_candidates_per_record": domain.get("max_candidates_per_record", 1_000),
            "progress_callback": candidate_progress,
            "is_cancelled": cancel_event.is_set,
        }
        if candidate_snapshot.get("eligible"):
            report("reusing_candidates", 0.0, len(candidate_snapshot["candidates"]),
                   len(candidate_snapshot["candidates"]), previous_run_id=candidate_snapshot["previous_run_id"],
                   candidate_reuse_count=len(candidate_snapshot["candidates"]))
            changed_current_keys = changed_record_keys & current_record_fingerprints.keys()
            recalculated = mdm_service.generate_candidates(
                records, domain["attributes"], focus_record_keys=changed_current_keys,
                **generation_options,
            )
            merged_candidates, reused_count = mdm_service.merge_incremental_candidates(
                records, candidate_snapshot["candidates"], changed_record_keys,
                recalculated["candidates"], max_candidates=domain["max_candidates"],
            )
            metrics = recalculated["metrics"]
            metrics.update({
                "candidate_refresh": "incremental_candidate_reuse",
                "candidate_refresh_reason": "stable_keys_and_compatible_complete_baseline",
                "candidates_reused": reused_count,
                "candidate_pairs_recalculated": metrics["candidate_pairs_scored"],
                "candidates_for_review": len(merged_candidates),
                "critical_conflicts": sum(bool(item.get("contradictions")) for item in merged_candidates),
                "candidate_search_complete": bool(metrics["candidate_search_complete"]),
            })
            result = {"candidates": merged_candidates, "metrics": metrics}
            state["candidate_processing_mode"] = "incremental"
        else:
            result = mdm_service.generate_candidates(records, domain["attributes"], **generation_options)
            result["metrics"]["candidate_refresh"] = "full_domain_rebuild"
            result["metrics"]["candidate_refresh_reason"] = incremental_reason
            result["metrics"]["candidates_reused"] = 0
            result["metrics"]["candidate_pairs_recalculated"] = result["metrics"]["candidate_pairs_scored"]
            state["candidate_processing_mode"] = "full_rebuild"
            state["candidate_rebuild_reason"] = incremental_reason
        result["metrics"]["dictionary_entries_applied"] = dictionary_count
        result["metrics"]["records_with_dictionary_hits"] = sum(bool(record["dictionary_hits"]) for record in records)
        result["metrics"]["source_memory_estimate_bytes"] = source_memory_bytes
        result["metrics"]["removed_source_count"] = len(removed_source_ids)
        result["metrics"]["elapsed_seconds"] = round(monotonic() - started, 3)
        result["metrics"]["warnings"] = [*state.get("warnings", []), *result["metrics"].get("warnings", [])]
        state.update({"candidates_generated": len(result["candidates"]),
                      "warnings": result["metrics"].get("warnings", []),
                      "candidate_search_complete": result["metrics"].get("candidate_search_complete", True)})

        if cancel_event.is_set():
            raise mdm_service.MdmCancelled("Cancelación solicitada por el usuario.")
        report("validating_results", 0.0, 0, None, candidates_generated=len(result["candidates"]))
        latest_fingerprints = _mdm_current_fingerprints(project_id, owner_id, company_id, domain)
        if latest_fingerprints != fingerprints:
            mdm_storage.fail_run(
                project_id, domain_id, run_id, owner_id, company_id, owner_id,
                {"code": "source_changed_during_run", "message": "Una fuente cambió durante el análisis."},
                {**state, "stage": "stale"}, status="stale",
            )
            return
        report("publishing", 0.0, 0, None, candidates_generated=len(result["candidates"]))
        mdm_storage.complete_pending_run(
            project_id, domain_id, run_id, owner_id, company_id, owner_id, domain["revision"],
            fingerprints, result["metrics"], result["candidates"], state,
            record_fingerprints,
            {key: change_summary[key] for key in (
                "records_added", "records_modified", "records_deleted", "records_unchanged",
            )},
        )
    except mdm_service.MdmCancelled as exc:
        persisted = mdm_storage.get_run(project_id, domain_id, run_id, owner_id, company_id)
        if persisted["status"] in {"pending", "running", "cancellation_requested"}:
            mdm_storage.finish_run_cancelled(
                project_id, domain_id, run_id, owner_id, company_id, owner_id,
                persisted.get("cancel_reason") or str(exc),
                {**state, "stage": "cancelled", "cancel_reason": persisted.get("cancel_reason") or str(exc),
                 "elapsed_seconds": round(monotonic() - started, 3)},
            )
    except Exception as exc:
        try:
            persisted = mdm_storage.get_run(project_id, domain_id, run_id, owner_id, company_id)
            if cancel_event.is_set() or persisted["status"] == "cancellation_requested":
                mdm_storage.finish_run_cancelled(
                    project_id, domain_id, run_id, owner_id, company_id, owner_id,
                    persisted.get("cancel_reason") or "Cancelación solicitada por el usuario.",
                    {**state, "stage": "cancelled", "cancel_reason": persisted.get("cancel_reason")},
                )
            else:
                status = "stale" if isinstance(exc, mdm_storage.MdmStorageError) and exc.status_code == 409 else "failed"
                mdm_storage.fail_run(
                    project_id, domain_id, run_id, owner_id, company_id, owner_id,
                    {"code": "revision_conflict" if status == "stale" else "mdm_execution_failed",
                     "message": str(exc)[:500]}, {**state, "stage": status}, status=status,
                )
        except Exception:
            # El worker nunca publica resultados parciales; deja el error original en el log.
            import logging
            logging.getLogger(__name__).exception("No se pudo persistir el fallo del run MDM %s", run_id)


def _mdm_assert_run_current(project_id: str, domain: dict, run: dict, owner_id: str,
                            company_id: str | None, actor_id: str) -> None:
    if run["status"] != "completed" or run["revision"] != domain["revision"]:
        raise HTTPException(status_code=409, detail="La ejecución MDM quedó desactualizada; vuelve a generar los candidatos.")
    try:
        current = _mdm_current_fingerprints(project_id, owner_id, company_id, domain)
    except (ConsolidationError, DataSessionError) as exc:
        mdm_storage.mark_run_stale(project_id, domain["domain_id"], run["run_id"], owner_id, company_id, actor_id, "source_unavailable")
        raise _mdm_error(exc) from exc
    if current != run["source_fingerprints"]:
        mdm_storage.mark_run_stale(project_id, domain["domain_id"], run["run_id"], owner_id, company_id, actor_id, "source_fingerprint_changed")
        raise HTTPException(status_code=409, detail="Una fuente cambió desde la generación de candidatos; el run se marcó desactualizado.")


@router.get("/projects/{project_id}/mdm/domains", dependencies=[Depends(authorize_company_context)])
def read_mdm_domains(
    project_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return {"project_id": project_id, "domains": mdm_storage.list_domains(project_id, current_user["id"], company_id)}
    except HTTPException:
        raise
    except (ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains", status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def create_mdm_domain(
    project_id: str,
    request: MdmDomainWrite,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        definition = request.model_dump(mode="json", exclude={"expected_revision", "domain_id"})
        _mdm_validate_domain_sources(project_id, current_user["id"], company_id, definition)
        domain_id = str(UUID(request.domain_id))
        return mdm_storage.save_domain(project_id, domain_id, current_user["id"], company_id,
                                       definition, request.expected_revision)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.put("/projects/{project_id}/mdm/domains/{domain_id}", dependencies=[Depends(authorize_company_write_context)])
def update_mdm_domain(
    project_id: str,
    domain_id: str,
    request: MdmDomainWrite,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        definition = request.model_dump(mode="json", exclude={"expected_revision", "domain_id"})
        _mdm_validate_domain_sources(project_id, current_user["id"], company_id, definition)
        return mdm_storage.save_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id,
                                       definition, request.expected_revision)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/preview", dependencies=[Depends(authorize_company_context)])
def preview_mdm_normalization(
    project_id: str,
    domain_id: str,
    request: MdmPreviewRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        attribute = next((item for item in domain["attributes"] if item["attribute_id"] == request.attribute_id), None)
        mapping = next((item for item in domain["source_mappings"]
                        if item["source_id"] == request.source_id and request.attribute_id in item["attributes"]), None)
        if attribute is None or mapping is None:
            raise HTTPException(status_code=404, detail="Atributo o mapeo de fuente no disponible.")
        column = mapping["attributes"][request.attribute_id]
        with project_service.access_source(project_id, request.source_id, current_user["id"], company_id) as (_, dataframe):
            if column not in dataframe.columns:
                raise HTTPException(status_code=409, detail="La columna mapeada ya no está disponible en la fuente.")
            values = dataframe[column].iloc[request.offset:request.offset + request.limit].tolist()
        rows = [{"original": mdm_service.json_value(value),
                 "normalized": mdm_service.normalize_value(value, attribute["normalization"])} for value in values]
        return {"project_id": project_id, "domain_id": domain_id, "source_id": request.source_id,
                "attribute_id": request.attribute_id, "offset": request.offset, "limit": request.limit,
                "total": len(dataframe), "rows": rows}
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/runs", status_code=202,
             dependencies=[Depends(authorize_company_write_context)])
def run_mdm_resolution(
    project_id: str,
    domain_id: str,
    request: MdmRunRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        if domain["revision"] != request.expected_revision:
            raise HTTPException(status_code=409, detail="El dominio cambió; recarga antes de generar candidatos.")
        run_id = str(uuid4())
        pending = mdm_storage.create_pending_run(
            project_id, domain["domain_id"], run_id, current_user["id"], company_id, current_user["id"],
            domain["revision"], mdm_service.ALGORITHM_VERSION, mdm_jobs.instance_id,
        )
        try:
            mdm_jobs.submit(
                run_id, f"{project_id}:{domain['domain_id']}",
                lambda cancel_event: _execute_mdm_run(
                    project_id, domain["domain_id"], run_id, current_user["id"], company_id,
                    domain, cancel_event,
                ),
            )
        except MdmJobError as exc:
            mdm_storage.fail_run(
                project_id, domain["domain_id"], run_id, current_user["id"], company_id, current_user["id"],
                {"code": "execution_capacity", "message": exc.detail}, {"stage": "failed"},
            )
            raise _mdm_error(exc) from exc
        return pending
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/runs", dependencies=[Depends(authorize_company_context)])
def read_mdm_runs(
    project_id: str,
    domain_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=25, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        str(UUID(domain_id))
        page = mdm_storage.list_runs(project_id, domain_id, current_user["id"], company_id,
                                     offset=offset, limit=limit)
        for run in page["runs"]:
            if run["status"] in {"pending", "running", "cancellation_requested"} and not mdm_jobs.is_active(run["run_id"]):
                reason = "server_restart" if run.get("worker_instance") != mdm_jobs.instance_id else "worker_lost"
                mdm_storage.mark_interrupted_run(
                    project_id, domain_id, run["run_id"], current_user["id"], company_id,
                    current_user["id"], reason,
                )
        return mdm_storage.list_runs(project_id, domain_id, current_user["id"], company_id,
                                     offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}",
            dependencies=[Depends(authorize_company_context)])
def read_mdm_run(
    project_id: str,
    domain_id: str,
    run_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        run = mdm_storage.get_run(project_id, str(UUID(domain_id)), str(UUID(run_id)), current_user["id"], company_id)
        if run["status"] in {"pending", "running", "cancellation_requested"} and not mdm_jobs.is_active(run["run_id"]):
            reason = "server_restart" if run.get("worker_instance") != mdm_jobs.instance_id else "worker_lost"
            mdm_storage.mark_interrupted_run(
                project_id, domain_id, run_id, current_user["id"], company_id, current_user["id"], reason,
            )
            run = mdm_storage.get_run(project_id, domain_id, run_id, current_user["id"], company_id)
        return run
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/cancel",
             dependencies=[Depends(authorize_company_write_context)])
def cancel_mdm_run(
    project_id: str,
    domain_id: str,
    run_id: str,
    request: MdmRunCancelRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain_id, run_id = str(UUID(domain_id)), str(UUID(run_id))
        if not mdm_jobs.is_active(run_id):
            run = mdm_storage.get_run(project_id, domain_id, run_id, current_user["id"], company_id)
            if run["status"] in {"pending", "running", "cancellation_requested"}:
                mdm_storage.mark_interrupted_run(
                    project_id, domain_id, run_id, current_user["id"], company_id, current_user["id"], "server_restart",
                )
            raise HTTPException(status_code=409, detail="La ejecución no está activa en este proceso y no puede cancelarse; se marcó interrumpida.")
        result = mdm_storage.request_run_cancellation(
            project_id, domain_id, run_id, current_user["id"], company_id, current_user["id"], request.reason,
        )
        mdm_jobs.request_cancel(run_id)
        return result
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates",
            dependencies=[Depends(authorize_company_context)])
def read_mdm_candidates(
    project_id: str,
    domain_id: str,
    run_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    status: str | None = Query(default=None, max_length=20),
    search: str | None = Query(default=None, max_length=100),
    strategy: str | None = Query(default=None, max_length=20),
    has_contradiction: bool | None = Query(default=None),
    source_id: UUID | None = Query(default=None),
    min_score: float | None = Query(default=None, ge=0, le=1),
    max_score: float | None = Query(default=None, ge=0, le=1),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        run = mdm_storage.get_run(project_id, domain_id, str(UUID(run_id)), current_user["id"], company_id)
        _mdm_assert_run_current(project_id, domain, run, current_user["id"], company_id, current_user["id"])
        if status and status not in {"pending", "blocked", "confirmed", "rejected", "related", "deferred"}:
            raise HTTPException(status_code=422, detail="Filtro de estado de candidato no válido.")
        if strategy and strategy not in {"exact", "prefix", "tokens", "ngram", "compound"}:
            raise HTTPException(status_code=422, detail="Filtro de blocking no válido.")
        if min_score is not None and max_score is not None and min_score > max_score:
            raise HTTPException(status_code=422, detail="El rango de puntuación es inválido.")
        return mdm_storage.list_candidates(project_id, domain_id, run_id, current_user["id"], company_id,
                                           offset=offset, limit=limit, status=status, search=search,
                                           strategy=strategy, has_contradiction=has_contradiction,
                                           source_id=str(source_id) if source_id else None,
                                           min_score=min_score, max_score=max_score)
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/runs/{run_id}/candidates/{candidate_id}/decision",
             dependencies=[Depends(authorize_company_write_context)])
def decide_mdm_candidate(
    project_id: str,
    domain_id: str,
    run_id: str,
    candidate_id: str,
    request: MdmDecisionRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        run = mdm_storage.get_run(project_id, domain_id, str(UUID(run_id)), current_user["id"], company_id)
        _mdm_assert_run_current(project_id, domain, run, current_user["id"], company_id, current_user["id"])
        return mdm_storage.apply_decision(
            project_id, domain_id, run_id, str(UUID(candidate_id)), current_user["id"], company_id,
            current_user["id"], request.expected_revision, domain, request.decision, request.reason, request.conditions,
        )
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/golden-records", dependencies=[Depends(authorize_company_context)])
def read_mdm_golden_records(
    project_id: str,
    domain_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        str(UUID(domain_id))
        return mdm_storage.list_golden_records(project_id, domain_id, current_user["id"], company_id,
                                                offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/members",
            dependencies=[Depends(authorize_company_context)])
def read_mdm_golden_members(
    project_id: str,
    domain_id: str,
    master_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.list_golden_members(project_id, str(UUID(domain_id)), str(UUID(master_id)),
                                               current_user["id"], company_id, offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.patch("/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/attributes",
              dependencies=[Depends(authorize_company_write_context)])
def override_mdm_golden_attribute(
    project_id: str,
    domain_id: str,
    master_id: str,
    request: MdmGoldenOverrideRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        attribute = next((item for item in domain["attributes"] if item["attribute_id"] == request.attribute_id), None)
        if attribute is None:
            raise HTTPException(status_code=404, detail="Atributo no disponible en el dominio.")
        if request.value is None and attribute["required"]:
            raise HTTPException(status_code=422, detail="No se puede dejar vacío un atributo obligatorio.")
        if request.value is not None:
            expected_type = {"text": str, "reference": str, "number": (int, float), "boolean": bool}.get(attribute["data_type"])
            if expected_type and (isinstance(request.value, bool) and expected_type != bool or not isinstance(request.value, expected_type)):
                raise HTTPException(status_code=422, detail="El valor manual no coincide con el tipo declarado del atributo.")
        return mdm_storage.set_golden_override(
            project_id, domain_id, master_id, current_user["id"], company_id, current_user["id"],
            request.expected_revision, request.attribute_id, request.value, request.reason, domain,
        )
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.delete("/projects/{project_id}/mdm/domains/{domain_id}/golden-records/{master_id}/members/{source_id}/{record_key}",
               dependencies=[Depends(authorize_company_write_context)])
def remove_mdm_golden_member(
    project_id: str,
    domain_id: str,
    master_id: str,
    source_id: str,
    record_key: str,
    expected_revision: int = Query(ge=1),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        return mdm_storage.remove_golden_member(
            project_id, domain_id, master_id, str(UUID(source_id)), record_key, current_user["id"], company_id,
            current_user["id"], expected_revision, domain,
        )
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/relations", dependencies=[Depends(authorize_company_context)])
def read_mdm_relations(
    project_id: str,
    domain_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.list_relations(project_id, str(UUID(domain_id)), current_user["id"], company_id,
                                          offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.delete("/projects/{project_id}/mdm/domains/{domain_id}/relations/{relation_id}",
               dependencies=[Depends(authorize_company_write_context)])
def remove_mdm_relation(
    project_id: str,
    domain_id: str,
    relation_id: str,
    request: MdmRelationDeleteRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.delete_relation(
            project_id, str(UUID(domain_id)), str(UUID(relation_id)), current_user["id"],
            company_id, current_user["id"], request.expected_revision,
        )
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/dictionary", dependencies=[Depends(authorize_company_context)])
def read_mdm_dictionary(
    project_id: str,
    domain_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.list_dictionary(project_id, str(UUID(domain_id)), current_user["id"], company_id,
                                           offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/dictionary", status_code=201,
             dependencies=[Depends(authorize_company_write_context)])
def create_mdm_dictionary_entry(
    project_id: str,
    domain_id: str,
    request: MdmDictionaryWrite,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.save_dictionary_entry(
            project_id, str(UUID(domain_id)), str(UUID(request.entry_id)), current_user["id"], company_id,
            current_user["id"], request.model_dump(mode="json", exclude={"expected_revision", "entry_id"}),
            request.expected_revision,
        )
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.put("/projects/{project_id}/mdm/domains/{domain_id}/dictionary/{entry_id}",
            dependencies=[Depends(authorize_company_write_context)])
def update_mdm_dictionary_entry(
    project_id: str,
    domain_id: str,
    entry_id: str,
    request: MdmDictionaryWrite,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.save_dictionary_entry(
            project_id, str(UUID(domain_id)), str(UUID(entry_id)), current_user["id"], company_id,
            current_user["id"], request.model_dump(mode="json", exclude={"expected_revision", "entry_id"}),
            request.expected_revision,
        )
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.delete("/projects/{project_id}/mdm/domains/{domain_id}/dictionary/{entry_id}",
               dependencies=[Depends(authorize_company_write_context)])
def deactivate_mdm_dictionary_entry(
    project_id: str,
    domain_id: str,
    entry_id: str,
    request: MdmRelationDeleteRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.deactivate_dictionary_entry(
            project_id, str(UUID(domain_id)), str(UUID(entry_id)), current_user["id"],
            company_id, current_user["id"], request.expected_revision,
        )
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/audit", dependencies=[Depends(authorize_company_context)])
def read_mdm_audit(
    project_id: str,
    domain_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return mdm_storage.list_audit(project_id, str(UUID(domain_id)), current_user["id"], company_id,
                                      offset=offset, limit=limit)
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.post("/projects/{project_id}/mdm/domains/{domain_id}/publish",
             dependencies=[Depends(authorize_company_write_context)])
def publish_mdm_dataset(
    project_id: str,
    domain_id: str,
    request: MdmPublishRequest,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        domain = mdm_storage.get_domain(project_id, str(UUID(domain_id)), current_user["id"], company_id)
        if domain["revision"] != request.expected_revision:
            raise HTTPException(status_code=409, detail="El dominio cambió; recarga antes de publicar.")
        total = mdm_storage.list_golden_records(project_id, domain_id, current_user["id"], company_id, offset=0, limit=1)["total"]
        if total > 100_000:
            raise HTTPException(status_code=413, detail="El dataset maestro supera el límite de publicación de 100.000 registros.")
        current_fingerprints = _mdm_current_fingerprints(project_id, current_user["id"], company_id, domain)
        latest_run = mdm_storage.get_latest_completed_run(
            project_id, domain_id, current_user["id"], company_id,
        )
        if not latest_run or latest_run["revision"] != domain["revision"]:
            raise HTTPException(status_code=409, detail="Completa una ejecución MDM para la revisión actual antes de publicar.")
        if latest_run["source_fingerprints"] != current_fingerprints:
            raise HTTPException(status_code=409, detail="Una fuente cambió después del último análisis; ejecuta la reconciliación antes de publicar.")
        rows = []
        expected_golden_state = []
        for offset in range(0, total, 100):
            page = mdm_storage.list_golden_records(project_id, domain_id, current_user["id"], company_id,
                                                   offset=offset, limit=min(100, total - offset))
            for record in page["records"]:
                if record["status"] != "active" or record["conflicts"]:
                    raise HTTPException(status_code=409, detail="Resuelve conflictos antes de publicar Golden Records.")
                expected_golden_state.append({
                    "master_id": record["master_id"], "revision": record["revision"],
                    "status": record["status"], "conflicts": record["conflicts"],
                })
                output = {"master_id": record["master_id"], "mdm_domain_id": domain_id,
                          "mdm_revision": record["revision"], "mdm_status": record["status"]}
                provenance = {}
                for attribute_id, value in record["attributes"].items():
                    output[attribute_id] = value.get("value")
                    provenance[attribute_id] = value.get("provenance")
                output["mdm_attribute_provenance"] = json.dumps(provenance, ensure_ascii=False, sort_keys=True)
                rows.append(output)
        columns = ["master_id", "mdm_domain_id", "mdm_revision", "mdm_status",
                   *[item["attribute_id"] for item in domain["attributes"]], "mdm_attribute_provenance"]
        dataframe = pd.DataFrame(rows, columns=list(dict.fromkeys(columns)))
        from backend.services.consolidation import storage as project_storage

        latest_fingerprints = _mdm_current_fingerprints(project_id, current_user["id"], company_id, domain)
        if latest_fingerprints != current_fingerprints:
            raise HTTPException(status_code=409, detail="Una fuente cambió durante la publicación; no se publicó el snapshot.")
        fingerprint = project_storage.semantic_fingerprint(dataframe)
        published_source_id = str(uuid4())
        logical_name = (request.logical_name or f"Maestro · {domain['name']}")[:100]
        source = project_service.publish_master_data_source(
            project_id, current_user["id"], company_id, source_id=published_source_id,
            logical_name=f"{logical_name} · {published_source_id[:8]}", dataframe=dataframe,
            version="transformed",
        )
        try:
            result = mdm_storage.save_publication(
                project_id, domain_id, current_user["id"], company_id, current_user["id"],
                source["source_id"], request.expected_revision, len(dataframe), fingerprint,
                expected_golden_state=expected_golden_state,
            )
        except Exception as publication_error:
            try:
                removed = project_service.remove_master_data_source(
                    project_id, current_user["id"], company_id, source["source_id"],
                    source["dataset_version"],
                )
                if not removed:
                    logging.getLogger(__name__).error(
                        "No se confirmó ni se pudo revertir la fuente MDM %s tras fallo de metadata de publicación.",
                        source["source_id"],
                    )
                    raise HTTPException(
                        status_code=503,
                        detail=f"La publicación no se confirmó y la fuente derivada {source['source_id']} requiere revisión de limpieza.",
                    ) from publication_error
            except Exception:
                logging.getLogger(__name__).exception(
                    "Falló la compensación de la fuente MDM %s tras error de publicación.", source["source_id"],
                )
                raise HTTPException(
                    status_code=503,
                    detail=f"La publicación no se confirmó y la fuente derivada {source['source_id']} requiere revisión de limpieza.",
                ) from publication_error
            raise publication_error
        return {"project_id": project_id, "domain_id": domain_id, "published_source": source, "publication": result}
    except HTTPException:
        raise
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc


@router.get("/projects/{project_id}/mdm/domains/{domain_id}/publication", dependencies=[Depends(authorize_company_context)])
def read_mdm_publication(
    project_id: str,
    domain_id: str,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _mdm_project(project_id, current_user, company_id)
        return {"publication": mdm_storage.get_publication(project_id, str(UUID(domain_id)), current_user["id"], company_id)}
    except (ValueError, ConsolidationError, DataSessionError, mdm_storage.MdmStorageError) as exc:
        raise _mdm_error(exc) from exc