"""API autenticada para planificación de compras Proyectado."""

from __future__ import annotations

import os
import tempfile
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Response
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from backend.services import procurement_plans
from backend.services.arex_agent.storage import StorageError
from backend.schemas.projected import (
    ProcurementAdjustment,
    ProjectedCalculateRequest,
    ProjectedExportRequest,
    ProjectedQueryRequest,
    ProjectedSettingsUpdateRequest,
    ProjectedSqlInspectRequest,
)
from backend.schemas.data_preview import DataPreviewResponse
from backend.security import get_current_user
from backend.services.data_sessions import DataSessionError
from backend.services.projected import (
    calculate_projected,
    inspect_projected_sql,
    publish_projected_result,
    validate_projected_source,
)
from backend.services.projected_settings import (
    ProjectedSettingsError,
    list_projected_companies,
    record_projected_run,
    read_projected_settings,
    save_projected_settings,
    verify_projected_company,
    verify_projected_company_write,
)
from backend.services.projected_procurement import (
    ProcurementSourceError,
    list_model_versions,
    list_published_models,
    published_version_context,
    source_mapping_suggestions,
    source_preview,
)
from backend.services.projected_sessions import (
    ProjectedResultError,
    delete_projected_result,
    format_date_columns,
    get_filtered_projected_result,
    get_projected_result,
    query_projected_result,
)
from backend.services.projected_export import write_projected_xlsx
from backend.services.related_tables import RelatedConnectionError

router = APIRouter(prefix="/projected", tags=["projected"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (DataSessionError, ProjectedResultError, RelatedConnectionError, ProjectedSettingsError, ProcurementSourceError)):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/companies")
def companies(current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    try:
        return {"companies": list_projected_companies(current_user)}
    except ProjectedSettingsError as exc:
        raise _http_error(exc) from exc


def _verify_optional_company(current_user: dict[str, str], company_id: str | None) -> None:
    if company_id:
        verify_projected_company(current_user, company_id)


@router.get("/published-models")
def published_models(
    search: str | None = Query(default=None, max_length=120),
    offset: int = Query(default=0, ge=0, le=50_000),
    limit: int = Query(default=25, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _verify_optional_company(current_user, company_id)
        return list_published_models(current_user["id"], company_id, search=search, offset=offset, limit=limit)
    except (ProcurementSourceError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.get("/published-models/{model_id}/versions")
def published_model_versions(
    model_id: UUID,
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> list[dict]:
    try:
        _verify_optional_company(current_user, company_id)
        return list_model_versions(str(model_id), current_user["id"], company_id)
    except (ProcurementSourceError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.get("/published-models/{model_id}/versions/{version}")
def published_model_version(
    model_id: UUID,
    version: int = Path(ge=1),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _verify_optional_company(current_user, company_id)
        return published_version_context(str(model_id), version, current_user["id"], company_id)
    except (ProcurementSourceError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.get("/published-models/{model_id}/versions/{version}/sources/{source_id}/mapping-suggestions")
def published_source_suggestions(
    model_id: UUID,
    source_id: UUID,
    version: int = Path(ge=1),
    expected_snapshot_sha256: str = Query(pattern=r"^[0-9a-f]{64}$"),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _verify_optional_company(current_user, company_id)
        return source_mapping_suggestions(
            str(model_id), version, str(source_id), current_user["id"], company_id, expected_snapshot_sha256,
        )
    except (ProcurementSourceError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.get("/published-models/{model_id}/versions/{version}/sources/{source_id}/preview")
def published_source_rows(
    model_id: UUID,
    source_id: UUID,
    version: int = Path(ge=1),
    expected_snapshot_sha256: str = Query(pattern=r"^[0-9a-f]{64}$"),
    offset: int = Query(default=0, ge=0, le=250_000),
    limit: int = Query(default=50, ge=1, le=100),
    company_id: str | None = Header(default=None, alias="X-AREX-Company"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        _verify_optional_company(current_user, company_id)
        return source_preview(
            str(model_id), version, str(source_id), current_user["id"], company_id,
            expected_snapshot_sha256, offset=offset, limit=limit,
        )
    except (ProcurementSourceError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.get("/settings")
def read_settings(
    company_id: str = Query(min_length=36, max_length=64),
    dataset_id: str | None = Query(default=None, max_length=64),
    source_type: str = Query(default="dataset", pattern="^(dataset|published_model)$"),
    model_id: UUID | None = Query(default=None),
    model_version: int | None = Query(default=None, ge=1),
    source_id: UUID | None = Query(default=None),
    expected_snapshot_sha256: str | None = Query(default=None, pattern=r"^[0-9a-f]{64}$"),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return read_projected_settings(
            current_user, company_id, dataset_id, source_type=source_type,
            model_id=str(model_id) if model_id else None, model_version=model_version,
            source_id=str(source_id) if source_id else None,
            expected_snapshot_sha256=expected_snapshot_sha256,
        )
    except (ProjectedSettingsError, ProcurementSourceError) as exc:
        raise _http_error(exc) from exc


@router.put("/settings")
def update_settings(
    request: ProjectedSettingsUpdateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return save_projected_settings(current_user, request)
    except (ProjectedSettingsError, ProcurementSourceError) as exc:
        raise _http_error(exc) from exc


@router.post("/inspect-sql")
def inspect_sql_source(
    request: ProjectedSqlInspectRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return inspect_projected_sql(request, current_user["id"])
    except (RelatedConnectionError, ValueError) as exc:
        raise _http_error(exc) from exc


@router.post("/calculate")
def calculate(
    request: ProjectedCalculateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        calculation = calculate_projected(request, current_user["id"])
        if request.company_id and not calculation.get("google_data"):
            try:
                record_projected_run(current_user, request.company_id, calculation)
            except ProjectedSettingsError as exc:
                calculation["persistence_warning"] = exc.detail
        return calculation
    except (
        DataSessionError,
        ProjectedResultError,
        RelatedConnectionError,
        ProjectedSettingsError,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        raise _http_error(exc) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail="No se pudo calcular Proyectado con la fuente y los parámetros seleccionados.",
        ) from exc


@router.post("/validate")
def validate_source(
    request: ProjectedCalculateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        if request.company_id:
            verify_projected_company(current_user, request.company_id)
        return validate_projected_source(request, current_user["id"])
    except (DataSessionError, RelatedConnectionError, ProjectedSettingsError, ValueError, KeyError, TypeError) as exc:
        raise _http_error(exc) from exc


def _check_result_scope(
    result_id: str,
    company: str | None = Header(None, alias="X-AREX-Company"),
    current_user: dict = Depends(get_current_user),
):
    try:
        result = get_projected_result(result_id, current_user["id"])
        if result.company_id != (company or None):
            raise HTTPException(404, "Resultado no disponible en esta empresa.")
        if company:
            verify_projected_company(current_user, company)
    except (ProjectedResultError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc


@router.post("/results/{result_id}/query", dependencies=[Depends(_check_result_scope)])
def query_result(
    result_id: str,
    request: ProjectedQueryRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return query_projected_result(
            result_id,
            current_user["id"],
            request.search,
            request.only_purchase,
            request.page,
            request.page_size,
            {
                "marca": request.marca,
                "categoria_abc": request.categoria_abc,
                "familia": request.familia,
            }, order=request.order, descending=request.descending,
        )
    except ProjectedResultError as exc:
        raise _http_error(exc) from exc


@router.post("/results/{result_id}/publish", response_model=DataPreviewResponse, dependencies=[Depends(_check_result_scope)])
def publish_result(
    result_id: str,
    replace_dataset_id: str | None = Query(default=None, max_length=64),
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataPreviewResponse:
    try:
        return DataPreviewResponse(**publish_projected_result(result_id, current_user["id"], replace_dataset_id))
    except (DataSessionError, ProjectedResultError) as exc:
        raise _http_error(exc) from exc


@router.post("/results/{result_id}/export", dependencies=[Depends(_check_result_scope)])
def export_result(
    result_id: str,
    request: ProjectedExportRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        result, positions = get_filtered_projected_result(
            result_id,
            current_user["id"],
            request.search,
            request.only_purchase,
            {
                "marca": request.marca,
                "categoria_abc": request.categoria_abc,
                "familia": request.familia,
            },
        )
        if request.expected_version not in (None, result.edit_version):
            raise ProjectedResultError("El resultado cambió. Solicita una nueva exportación.", 409)
    except (ProjectedResultError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc

    # get_filtered_projected_result returns a request-local snapshot.
    result.dataframe = result.detail.visible(result.dataframe)
    if request.format == "xlsx":
        temporary_path = ''
        try:
            temporary = tempfile.NamedTemporaryFile(prefix="arex-proyectado-", suffix=".xlsx", delete=False)
            temporary_path = temporary.name
            temporary.close()
            write_projected_xlsx(result.dataframe, positions, temporary_path)
        except Exception as exc:
            if temporary_path:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass
            raise HTTPException(status_code=422, detail="No se pudo generar el archivo Excel.") from exc
        return FileResponse(
            path=temporary_path,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            filename="arex_proyectado.xlsx",
            background=BackgroundTask(os.unlink, temporary_path),
        )

    def csv_chunks():
        if len(positions) == 0:
            yield "\ufeff" + result.dataframe.iloc[:0].to_csv(index=False, lineterminator="\n")
            return
        for start in range(0, len(positions), 5_000):
            chunk_positions = positions[start:start + 5_000]
            chunk = format_date_columns(result.dataframe.iloc[chunk_positions])
            content = chunk.to_csv(index=False, header=start == 0, lineterminator="\n")
            yield ("\ufeff" if start == 0 else "") + content

    return StreamingResponse(
        csv_chunks(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="arex_proyectado.csv"'},
    )


@router.delete("/results/{result_id}", status_code=204, dependencies=[Depends(_check_result_scope)])
def delete_result(
    result_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    delete_projected_result(result_id, current_user["id"])
    return Response(status_code=204)


def _plan_call(action, current_user, company, *args):
    try:
        _verify_optional_company(current_user, company)
        return action(*args, current_user["id"], company)
    except (ProjectedSettingsError, ProcurementSourceError, ProjectedResultError, StorageError) as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


@router.post("/results/{result_id}/adjust", dependencies=[Depends(_check_result_scope)])
def adjust_plan(result_id: str, request: ProcurementAdjustment,
                company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    try:
        if company:
            verify_projected_company_write(user, company)
        return procurement_plans.adjust(result_id, request, user["id"], company)
    except (ValueError, ProjectedSettingsError, ProjectedResultError) as exc:
        raise _http_error(exc) from exc


@router.post("/results/{result_id}/plans")
def save_plan(result_id: str, revision: int = Query(ge=0),
              company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    return _plan_call(procurement_plans.save, user, company, result_id, revision)


@router.get("/plans")
def list_plans(model_id: UUID, offset: int = Query(0, ge=0, le=100000),
               company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    return _plan_call(lambda owner, scope: procurement_plans.plans(model_id, owner, scope, offset), user, company)


@router.get("/plans/{plan_id}")
def read_plan(plan_id: UUID, offset: int = Query(0, ge=0, le=1000000),
              compare: str | None = Query(None, max_length=64),
              company: str | None = Header(None, alias="X-AREX-Company"), user=Depends(get_current_user)):
    return _plan_call(lambda owner, scope: procurement_plans.read(plan_id, owner, scope, offset, compare), user, company)
