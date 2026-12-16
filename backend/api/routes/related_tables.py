"""API autenticada para el módulo Tablas relacionadas."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from backend.schemas.related_tables import (
    ManualRelationCreate,
    RelatedConnectionCreate,
    RelatedJoinPreviewRequest,
    RelatedNavigationRequest,
    RelatedRowsRequest,
)
from backend.security import get_current_user
from backend.services import related_tables as service
from backend.services.related_tables import RelatedConnectionError

router = APIRouter(prefix="/related-tables", tags=["related-tables"])


def _raise_http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RelatedConnectionError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/connections")
def read_connections(current_user: dict[str, str] = Depends(get_current_user)) -> list[dict[str, str]]:
    return service.list_connections(current_user["id"])


@router.post("/connections")
def connect_database(
    payload: RelatedConnectionCreate,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict[str, str]:
    try:
        if payload.company_id:
            from backend.services.projected_settings import verify_projected_company, ProjectedSettingsError
            try:
                verify_projected_company(current_user, payload.company_id)
            except ProjectedSettingsError as exc:
                raise HTTPException(exc.status_code, exc.detail) from exc
        return service.create_connection(current_user["id"], payload)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.delete("/connections/{connection_id}", status_code=204)
def close_database_connection(
    connection_id: str,
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        service.delete_connection(connection_id, current_user["id"])
    except RelatedConnectionError as exc:
        raise _raise_http_error(exc) from exc
    return Response(status_code=204)


@router.get("/connections/{connection_id}/catalog")
def read_catalog(
    connection_id: str,
    schema: str | None = Query(default=None, max_length=128),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.get_catalog(connection_id, current_user["id"], schema)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.post("/connections/{connection_id}/catalog/refresh")
def force_catalog_refresh(
    connection_id: str,
    schema: str | None = Query(default=None, max_length=128),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.refresh_catalog(connection_id, current_user["id"], schema)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.get("/connections/{connection_id}/tables/{table}/columns")
def read_table_columns(
    connection_id: str,
    table: str,
    schema: str | None = Query(default=None, max_length=128),
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.get_table_columns(connection_id, current_user["id"], table, schema)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.post("/connections/{connection_id}/tables/rows")
def read_table_rows(
    connection_id: str,
    request: RelatedRowsRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.get_table_rows(
            connection_id,
            current_user["id"],
            request.table,
            request.schema_name,
            request.search,
            request.page,
            request.page_size,
            request.columns,
        )
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.post("/connections/{connection_id}/navigate")
def navigate_table(
    connection_id: str,
    request: RelatedNavigationRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.navigate_related(
            connection_id,
            current_user["id"],
            request.table,
            request.filters,
            request.schema_name,
        )
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.post("/connections/{connection_id}/suggestions")
def read_suggestions(
    connection_id: str,
    schema: str | None = Query(default=None, max_length=128),
    current_user: dict[str, str] = Depends(get_current_user),
) -> list[dict]:
    try:
        return service.get_suggestions(connection_id, current_user["id"], schema)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.post("/connections/{connection_id}/manual-relations")
def create_manual_relation(
    connection_id: str,
    request: ManualRelationCreate,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.add_manual_relation(connection_id, current_user["id"], request)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc


@router.delete("/connections/{connection_id}/manual-relations/{relation_key}", status_code=204)
def remove_manual_relation(
    connection_id: str,
    relation_key: str,
    schema: str | None = Query(default=None, max_length=128),
    current_user: dict[str, str] = Depends(get_current_user),
) -> Response:
    try:
        service.delete_manual_relation(connection_id, current_user["id"], relation_key, schema)
    except (RelatedConnectionError, ValueError) as exc:
        raise _raise_http_error(exc) from exc
    return Response(status_code=204)


@router.post("/connections/{connection_id}/join-preview")
def preview_related_join(
    connection_id: str,
    request: RelatedJoinPreviewRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return service.preview_join(connection_id, current_user["id"], request)
    except (RelatedConnectionError, ValueError, KeyError) as exc:
        raise _raise_http_error(exc) from exc