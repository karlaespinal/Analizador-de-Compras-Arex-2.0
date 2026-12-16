"""Request-level tenant checks shared by every consumer of temporary data."""
from fastapi import Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from backend.security import get_current_user
from backend.services.data_sessions import dataset_scope
from backend.services.projected_settings import ProjectedSettingsError, verify_projected_company


async def bind_dataset_scope(request: Request, user: dict = Depends(get_current_user)):
    company = request.headers.get("X-AREX-Company", "").strip() or None
    # Older upload clients supply the company only in their multipart form.
    if not company and request.url.path == "/api/v1/data/preview":
        company = (await request.form()).get("company_id") or None
    checked = False

    def authorize(owner: str) -> str | None:
        nonlocal checked
        if owner != user["id"]:
            raise HTTPException(404, "Fuente no disponible.")
        if company and not checked:
            try:
                verify_projected_company(user, company)
            except ProjectedSettingsError as exc:
                raise HTTPException(exc.status_code, exc.detail) from exc
            checked = True
        return company

    # The header selects a context. Only the authenticated Supabase RPC grants access.
    if company and request.url.path.startswith("/api/v1/data/"):
        await run_in_threadpool(authorize, user["id"])
    with dataset_scope(authorize):
        yield
