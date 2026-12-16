"""Endpoints de preferencias personales."""

from fastapi import APIRouter, Depends, HTTPException

from backend.schemas.appearance import AppearancePreferences
from backend.security import get_current_user
from backend.services.appearance import AppearanceSettingsError, read_appearance, save_appearance

router = APIRouter(prefix="/preferences", tags=["preferences"])


@router.get("/appearance", response_model=AppearancePreferences)
def get_appearance(current_user: dict[str, str] = Depends(get_current_user)) -> dict:
    try:
        return read_appearance(current_user)
    except AppearanceSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.put("/appearance", response_model=AppearancePreferences)
def put_appearance(
    preferences: AppearancePreferences,
    current_user: dict[str, str] = Depends(get_current_user),
) -> dict:
    try:
        return save_appearance(current_user, preferences)
    except AppearanceSettingsError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
