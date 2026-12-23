"""Estado y aceptación personal, independientes del contexto de empresa."""
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictBool

from backend.security import get_authenticated_user
from backend.services import privacy

router = APIRouter(prefix="/privacy", tags=["privacy"])


class Acceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy_version: str
    accepted: StrictBool


class PrivacyStatus(BaseModel):
    policy_version: str
    accepted: bool
    accepted_at: AwareDatetime | None


def _status(response: Response, user: dict, *, record=False) -> PrivacyStatus:
    response.headers["Cache-Control"] = "private, no-store"
    when = privacy.receipt(user, record=record)
    return PrivacyStatus(policy_version=privacy.POLICY_VERSION, accepted=when is not None, accepted_at=when)


@router.get("/status")
def status(response: Response, user: dict = Depends(get_authenticated_user)) -> PrivacyStatus:
    return _status(response, user)


@router.post("/accept")
def accept(body: Acceptance, response: Response, user: dict = Depends(get_authenticated_user)) -> PrivacyStatus:
    if body.policy_version != privacy.POLICY_VERSION:
        raise HTTPException(409, "El compromiso cambió. Actualiza la página para revisarlo.")
    if not body.accepted:
        raise HTTPException(422, "Se requiere la aceptación expresa del compromiso.")
    return _status(response, user, record=True)
