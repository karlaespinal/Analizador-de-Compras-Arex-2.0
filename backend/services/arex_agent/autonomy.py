"""Autorización persistente y acotada para planificación semántica de AREX."""

from __future__ import annotations

from datetime import datetime, timezone
import logging

from supabase import create_client

from backend.config import get_supabase_credentials

CONSENT_VERSION = "arex-planning-v1"
PREFERENCE_KEY = "arex_autonomy"
TOOL_SCOPE = ["semantic_analytics_query"]
DATA_CATEGORIES = ["user_prompt", "schema_metadata", "structured_conversation_context"]
EXCLUDED_CATEGORIES = ["source_rows", "cell_values", "api_keys", "audio"]


class AutonomyError(ValueError):
    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _client_for_user(user: dict[str, str]):
    credentials = get_supabase_credentials()
    if credentials is None:
        raise AutonomyError("La autorización persistente requiere Supabase configurado.")
    if not user.get("access_token"):
        raise AutonomyError("Se requiere una sesión autenticada para revisar la autorización.", 401)
    try:
        client = create_client(*credentials)
        client.postgrest.auth(user["access_token"])
        return client
    except Exception:
        raise AutonomyError("No se pudo iniciar la conexión segura de configuración.") from None


def _verify_company(client, company_id: str) -> None:
    try:
        response = client.rpc("es_miembro_empresa", {"p_empresa_id": company_id}).execute()
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code in {"PGRST301", "PGRST303"}:
            raise AutonomyError("La sesión no es válida o ha expirado.", 401) from None
        if code == "42501":
            raise AutonomyError("No tienes acceso a la empresa seleccionada.", 403) from None
        raise AutonomyError("No se pudo validar la empresa para esta autorización.") from None
    if response.data is not True:
        raise AutonomyError("No tienes acceso a la empresa seleccionada.", 403)


def _preferences(client, user_id: str, company_id: str) -> dict:
    try:
        response = (client.table("preferencias_usuario").select("preferencias")
                    .eq("usuario_id", user_id).eq("empresa_id", company_id).limit(1).execute())
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code == "42501":
            raise AutonomyError("Supabase denegó el acceso a la autorización de esta empresa.", 403) from None
        if code in {"PGRST301", "PGRST303"}:
            raise AutonomyError("La sesión no es válida o ha expirado.", 401) from None
        raise AutonomyError("No se pudo recuperar la autorización persistente de AREX.") from None
    rows = response.data or []
    stored = rows[0].get("preferencias") if rows and isinstance(rows[0], dict) else {}
    return dict(stored) if isinstance(stored, dict) else {}


def _save(client, user_id: str, company_id: str, preferences: dict) -> None:
    try:
        client.table("preferencias_usuario").upsert({
            "usuario_id": user_id,
            "empresa_id": company_id,
            "preferencias": preferences,
        }, on_conflict="usuario_id,empresa_id").execute()
    except Exception as exc:
        code = getattr(exc, "code", None)
        if code == "42501":
            raise AutonomyError("Supabase denegó guardar la autorización en esta empresa.", 403) from None
        if code in {"PGRST301", "PGRST303"}:
            raise AutonomyError("La sesión no es válida o ha expirado.", 401) from None
        logging.getLogger(__name__).warning("AREX autonomy persistence failed type=%s code=%s",
                                            type(exc).__name__, code if code in {"42P01", "PGRST205"} else "-")
        raise AutonomyError("No se pudo guardar la autorización persistente de AREX.") from None


def _active(record: dict, provider: str, model: str) -> bool:
    return bool(
        record.get("enabled") is True
        and record.get("consent_version") == CONSENT_VERSION
        and record.get("provider") == provider
        and record.get("model") == model
        and record.get("tool_scope") == TOOL_SCOPE
        and record.get("data_categories") == DATA_CATEGORIES
        and record.get("excluded_categories") == EXCLUDED_CATEGORIES
    )


def _public(record: dict, provider: str, model: str, personal_key: bool) -> dict:
    valid = _active(record, provider, model)
    enabled = record.get("enabled") is True
    stale = enabled and not valid
    return {
        "enabled": enabled,
        "authorized": valid,
        "status": "authorized" if valid else "renew_consent" if stale else "revoked" if record.get("revoked_at") else "not_authorized",
        "consent_version": record.get("consent_version", CONSENT_VERSION),
        "granted_at": record.get("granted_at"),
        "revoked_at": record.get("revoked_at"),
        "provider": record.get("provider"),
        "model": record.get("model"),
        "current_provider": provider,
        "current_model": model,
        "personal_key_configured": personal_key,
        "tool_scope": list(TOOL_SCOPE),
        "data_categories": list(DATA_CATEGORIES),
        "excluded_categories": list(EXCLUDED_CATEGORIES),
    }


def read_authorization(user: dict[str, str], company_id: str, provider: str, model: str,
                       personal_key: bool) -> dict:
    client = _client_for_user(user)
    _verify_company(client, company_id)
    stored = _preferences(client, user["id"], company_id).get(PREFERENCE_KEY)
    record = stored if isinstance(stored, dict) else {}
    return _public(record, provider, model, personal_key)


def is_authorized(user: dict[str, str], company_id: str, provider: str, model: str) -> bool:
    return read_authorization(user, company_id, provider, model, False)["authorized"]


def update_authorization(user: dict[str, str], company_id: str, *, enabled: bool,
                         explicit_consent: bool, consent_version: str,
                         provider: str, model: str, personal_key: bool) -> dict:
    client = _client_for_user(user)
    _verify_company(client, company_id)
    preferences = _preferences(client, user["id"], company_id)
    previous = preferences.get(PREFERENCE_KEY)
    record = dict(previous) if isinstance(previous, dict) else {}
    now = datetime.now(timezone.utc).isoformat()

    if enabled:
        if consent_version != CONSENT_VERSION or not explicit_consent:
            raise AutonomyError("Confirma explícitamente el alcance vigente en Configuraciones.", 422)
        if not personal_key:
            raise AutonomyError("Configura y valida una API Key personal antes de autorizar la planificación.", 409)
        record = {
            "enabled": True,
            "consent_version": CONSENT_VERSION,
            "granted_at": now,
            "revoked_at": None,
            "provider": provider,
            "model": model,
            "tool_scope": list(TOOL_SCOPE),
            "data_categories": list(DATA_CATEGORIES),
            "excluded_categories": list(EXCLUDED_CATEGORIES),
        }
    elif record:
        record.update({"enabled": False, "revoked_at": now})
    else:
        return _public({}, provider, model, personal_key)

    preferences[PREFERENCE_KEY] = record
    _save(client, user["id"], company_id, preferences)
    return _public(record, provider, model, personal_key)