"""Endpoints autenticados para contexto y administración de membresías."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from backend.schemas.companies import CompanyMemberRequest, CompanyMemberUpdateRequest
from backend.security import get_current_user
from backend.services.companies import (
    CompanyManagementError,
    add_company_member,
    get_company_context,
    list_company_members,
    update_company_member,
)

router = APIRouter(prefix="/companies", tags=["companies"])


def _raise_http_error(exc: CompanyManagementError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


@router.get("/context")
def context(current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    try:
        return get_company_context(current_user)
    except CompanyManagementError as exc:
        raise _raise_http_error(exc) from exc


@router.get("/{company_id}/members")
def members(company_id: UUID, current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    try:
        return list_company_members(current_user, str(company_id))
    except CompanyManagementError as exc:
        raise _raise_http_error(exc) from exc


@router.post("/{company_id}/members", status_code=201)
def add_member(
    company_id: UUID,
    request: CompanyMemberRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return add_company_member(current_user, str(company_id), request.email, request.role_code)
    except CompanyManagementError as exc:
        raise _raise_http_error(exc) from exc


@router.patch("/{company_id}/members")
def update_member(
    company_id: UUID,
    request: CompanyMemberUpdateRequest,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return update_company_member(
            current_user, str(company_id), request.email, request.role_code, request.active,
        )
    except CompanyManagementError as exc:
        raise _raise_http_error(exc) from exc