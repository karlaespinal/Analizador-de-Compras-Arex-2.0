"""API autenticada para planificación de compras Proyectado."""

from __future__ import annotations

import os
import tempfile

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from backend.schemas.projected import (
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
)
from backend.services.projected_sessions import (
    ProjectedResultError,
    delete_projected_result,
    format_date_columns,
    get_filtered_projected_result,
    query_projected_result,
)
from backend.services.projected_export import write_projected_xlsx
from backend.services.related_tables import RelatedConnectionError

router = APIRouter(prefix="/projected", tags=["projected"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (DataSessionError, ProjectedResultError, RelatedConnectionError, ProjectedSettingsError)):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/companies")
def companies(current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    try:
        return {"companies": list_projected_companies(current_user)}
    except ProjectedSettingsError as exc:
        raise _http_error(exc) from exc


@router.get("/settings")
def read_settings(
    company_id: str = Query(min_length=36, max_length=64),
    dataset_id: str | None = Query(default=None, max_length=64),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return read_projected_settings(current_user, company_id, dataset_id)
    except ProjectedSettingsError as exc:
        raise _http_error(exc) from exc


@router.put("/settings")
def update_settings(
    request: ProjectedSettingsUpdateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return save_projected_settings(current_user, request)
    except ProjectedSettingsError as exc:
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
        if request.company_id:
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


@router.post("/results/{result_id}/query")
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


@router.post("/results/{result_id}/publish", response_model=DataPreviewResponse)
def publish_result(
    result_id: str,
    replace_dataset_id: str | None = Query(default=None, max_length=64),
    current_user: dict[str, str] = Depends(get_current_user),
) -> DataPreviewResponse:
    try:
        return DataPreviewResponse(**publish_projected_result(result_id, current_user["id"], replace_dataset_id))
    except (DataSessionError, ProjectedResultError) as exc:
        raise _http_error(exc) from exc


@router.post("/results/{result_id}/export")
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
        if result.company_id:
            verify_projected_company(current_user, result.company_id)
        if request.expected_version not in (None, result.edit_version):
            raise ProjectedResultError("El resultado cambió. Solicita una nueva exportación.", 409)
    except (ProjectedResultError, ProjectedSettingsError) as exc:
        raise _http_error(exc) from exc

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


@router.delete("/results/{result_id}", status_code=204)
def delete_result(
    result_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    delete_projected_result(result_id, current_user["id"])
    return Response(status_code=204)
