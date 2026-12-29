"""Lectura y guardado de apariencia personal con autorización RLS de Supabase."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.config import get_supabase_credentials
from backend.schemas.appearance import AppearancePreferences


class AppearanceSettingsError(ValueError):
    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _create_client(credentials: tuple[str, str]):
    from supabase import create_client

    return create_client(*credentials)


def _client_for_user(access_token: str | None):
    credentials = get_supabase_credentials()
    if credentials is None:
        raise AppearanceSettingsError("La persistencia de apariencia no está configurada en Supabase.")
    if not access_token:
        raise AppearanceSettingsError("Se requiere una sesión autenticada para leer la apariencia.", 401)
    try:
        client = _create_client(credentials)
        client.postgrest.auth(access_token)
        return client
    except Exception as exc:
        raise AppearanceSettingsError("No se pudo iniciar la conexión segura con las preferencias.") from exc


def read_appearance(user: dict[str, str]) -> dict:
    client = _client_for_user(user.get("access_token"))
    try:
        response = (
            client.table("preferencias_apariencia")
            .select("font_family,base_size_px,advanced_analysis_visible")
            .eq("usuario_id", user["id"])
            .limit(1)
            .execute()
        )
    except Exception as exc:
        raise AppearanceSettingsError("No se pudieron recuperar las preferencias de apariencia.") from exc

    rows = response.data or []
    stored = rows[0] if rows and isinstance(rows[0], dict) else {}
    try:
        return AppearancePreferences.model_validate(stored).model_dump()
    except Exception:
        return AppearancePreferences().model_dump()


def save_appearance(user: dict[str, str], preferences: AppearancePreferences) -> dict:
    client = _client_for_user(user.get("access_token"))
    values = preferences.model_dump()
    try:
        client.table("preferencias_apariencia").upsert(
            {
                "usuario_id": user["id"],
                **values,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            on_conflict="usuario_id",
        ).execute()
    except Exception as exc:
        raise AppearanceSettingsError("No se pudieron guardar las preferencias de apariencia.") from exc
    return values
