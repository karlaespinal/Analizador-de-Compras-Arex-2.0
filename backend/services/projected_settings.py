"""Configuraciones de Proyectado persistidas en preferencias RLS de Supabase."""

from __future__ import annotations

from datetime import datetime, timezone
import logging

from backend.services.arex_agent.storage import request_id

from supabase import create_client

from backend.config import get_supabase_credentials
from backend.schemas.projected import PROJECTED_MAPPING_ROLES, ProjectedConfig, ProjectedSettingsUpdateRequest
from backend.services.data_sessions import DataSessionError, get_data_session
from core.carga import detectar_mapeo


class ProjectedSettingsError(ValueError):
    """Error controlado al leer o guardar ajustes de Proyectado."""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _client_for_user(access_token: str | None):
    credentials = get_supabase_credentials()
    if credentials is None:
        raise ProjectedSettingsError("La persistencia de ajustes no está configurada en Supabase.", 503)
    if not access_token:
        raise ProjectedSettingsError("No se recibió una sesión autenticada para guardar la configuración.", 401)
    try:
        client = create_client(*credentials)
        client.postgrest.auth(access_token)
        return client
    except Exception as exc:
        raise ProjectedSettingsError("No se pudo inicializar la conexión segura con Supabase.", 503) from exc


def _company_failure(exc, stage, message):
    code = getattr(exc, "code", None)
    known = ("42501", "42P01", "42883", "PGRST202", "PGRST205", "PGRST301", "PGRST303", "22P02")
    logging.getLogger(__name__).warning("request=%s stage=%s error=%s code=%s",
                                        request_id.get(), stage, type(exc).__name__, code if code in known else "-")
    if code in ("PGRST301", "PGRST303"):
        return ProjectedSettingsError("La sesión no es válida o ha expirado.", 401)
    if code == "42501":
        return ProjectedSettingsError("Supabase denegó el acceso a la empresa activa.", 403)
    if code in ("42P01", "42883", "PGRST202", "PGRST205"):
        return ProjectedSettingsError("El esquema multiempresa de Supabase no está disponible.", 503)
    if code == "22P02" and stage == "company_membership":
        return ProjectedSettingsError("Identificador de empresa no válido.", 422)
    return ProjectedSettingsError(message, 503)


def _data(query) -> list[dict]:
    try:
        response = query.execute()
    except Exception as exc:
        raise _company_failure(exc, "company_data", "No se pudo consultar la configuración multiempresa.") from None
    result = response.data or []
    return result if isinstance(result, list) else [result]


def _verify_company(client, company_id: str) -> None:
    try:
        response = client.rpc("es_miembro_empresa", {"p_empresa_id": company_id}).execute()
    except Exception as exc:
        raise _company_failure(exc, "company_membership", "No se pudo validar la pertenencia a la empresa activa.") from None
    if response.data is not True:
        raise ProjectedSettingsError("No tienes acceso a la empresa seleccionada.", 403)


def verify_projected_company(user: dict[str, str], company_id: str) -> None:
    client = _client_for_user(user.get("access_token"))
    _verify_company(client, company_id)


def verify_projected_company_write(user: dict[str, str], company_id: str) -> None:
    """Permite escritura consolidada solo a administradores y analistas autenticados."""
    client = _client_for_user(user.get("access_token"))
    _verify_company(client, company_id)
    memberships = _data(
        client.table("empresa_usuarios")
        .select("roles!inner(codigo)")
        .eq("empresa_id", company_id)
        .eq("usuario_id", user["id"])
        .eq("activo", True)
        .limit(1)
    )
    role = memberships[0].get("roles", {}).get("codigo") if memberships else None
    if role not in {"admin_empresa", "analista"}:
        raise ProjectedSettingsError("Tu rol de empresa tiene permiso de lectura, pero no de modificación.", 403)


def list_projected_companies(user: dict[str, str]) -> list[dict]:
    """Devuelve empresas autorizadas mediante RLS, nunca desde un ID confiado al navegador."""
    client = _client_for_user(user.get("access_token"))
    memberships = _data(
        client.table("empresa_usuarios")
        .select("empresa_id, empresas!inner(id, nombre, nombre_comercial, pais)")
        .eq("usuario_id", user["id"])
        .eq("activo", True)
    )
    companies = [
        membership["empresas"]
        for membership in memberships
        if isinstance(membership.get("empresas"), dict) and membership["empresas"].get("id")
    ]
    if companies:
        return companies

    profiles = _data(client.table("perfiles").select("rol_global_id").eq("usuario_id", user["id"]).limit(1))
    if not profiles or not profiles[0].get("rol_global_id"):
        return []
    roles = _data(client.table("roles").select("codigo").eq("id", profiles[0]["rol_global_id"]).limit(1))
    if not roles or roles[0].get("codigo") != "superadmin_arex":
        return []
    return _data(client.table("empresas").select("id, nombre, nombre_comercial, pais").order("nombre"))


def _read_preferences(client, user_id: str, company_id: str) -> dict:
    rows = _data(
        client.table("preferencias_usuario")
        .select("preferencias")
        .eq("usuario_id", user_id)
        .eq("empresa_id", company_id)
        .limit(1)
    )
    preferences = rows[0].get("preferencias") if rows else {}
    return preferences if isinstance(preferences, dict) else {}


def _source_snapshot(dataset_id: str | None, user_id: str) -> tuple[list[str], int | None]:
    if not dataset_id:
        return [], None
    try:
        source = get_data_session(dataset_id, user_id)
    except DataSessionError as exc:
        raise ProjectedSettingsError(exc.detail, exc.status_code) from exc
    return [str(column) for column in source.dataframe.columns], source.edit_version


def _published_settings_key(model_id: str, model_version: int, source_id: str, snapshot_sha256: str) -> str:
    return f"published:{model_id}:{model_version}:{source_id}:{snapshot_sha256}"


def read_projected_settings(
    user: dict[str, str],
    company_id: str,
    dataset_id: str | None = None,
    *,
    source_type: str = "dataset",
    model_id: str | None = None,
    model_version: int | None = None,
    source_id: str | None = None,
    expected_snapshot_sha256: str | None = None,
) -> dict:
    client = _client_for_user(user.get("access_token"))
    _verify_company(client, company_id)
    preferences = _read_preferences(client, user["id"], company_id)
    projected = preferences.get("arex_projected")
    projected = projected if isinstance(projected, dict) else {}
    sources = projected.get("sources") if isinstance(projected.get("sources"), dict) else {}
    key = dataset_id
    columns, version = _source_snapshot(dataset_id, user["id"]) if source_type == "dataset" else ([], None)
    if source_type == "published_model":
        if not (model_id and model_version and source_id and expected_snapshot_sha256):
            raise ProjectedSettingsError("La configuración publicada requiere una referencia completa de modelo y versión.")
        from backend.services.projected_procurement import published_source_columns

        try:
            columns = published_source_columns(
                model_id, model_version, source_id, user["id"], company_id, expected_snapshot_sha256,
            )
        except ValueError as exc:
            raise ProjectedSettingsError(getattr(exc, "detail", str(exc)), getattr(exc, "status_code", 422)) from exc
        version = model_version
        key = _published_settings_key(model_id, model_version, source_id, expected_snapshot_sha256)
    source_settings = sources.get(key, {}) if key else {}
    if not isinstance(source_settings, dict):
        source_settings = {}

    detected = detectar_mapeo(columns) if columns else {role: None for role in PROJECTED_MAPPING_ROLES}
    mapping = {role: detected.get(role) for role in PROJECTED_MAPPING_ROLES}
    saved_mapping = source_settings.get("mapping")
    if isinstance(saved_mapping, dict):
        mapping.update({
            role: column
            for role, column in saved_mapping.items()
            if role in mapping and (column is None or column in columns)
        })

    raw_config = source_settings.get("config") or projected.get("default_config")
    try:
        config = ProjectedConfig.model_validate(raw_config or {}).model_dump(mode="json")
    except Exception:
        config = ProjectedConfig().model_dump(mode="json")
    return {
        "company_id": company_id,
        "source_type": source_type,
        "dataset_id": dataset_id,
        "model_id": model_id,
        "model_version": model_version,
        "source_id": source_id,
        "expected_snapshot_sha256": expected_snapshot_sha256,
        "source_key": key,
        "data_version": version,
        "columns": columns,
        "mapping": mapping,
        "has_saved_mapping": isinstance(saved_mapping, dict),
        "config": config,
        "last_run": projected.get("last_run"),
        "updated_at": source_settings.get("updated_at") or projected.get("updated_at"),
    }


def save_projected_settings(user: dict[str, str], request: ProjectedSettingsUpdateRequest) -> dict:
    client = _client_for_user(user.get("access_token"))
    _verify_company(client, request.company_id)
    key = request.dataset_id
    if request.source_type == "published_model":
        from backend.services.projected_procurement import published_source_columns

        try:
            columns = published_source_columns(
                str(request.model_id), request.model_version, str(request.source_id), user["id"],
                request.company_id, request.expected_snapshot_sha256,
            )
        except ValueError as exc:
            raise ProjectedSettingsError(getattr(exc, "detail", str(exc)), getattr(exc, "status_code", 422)) from exc
        version = request.model_version
        key = _published_settings_key(
            str(request.model_id), request.model_version, str(request.source_id), request.expected_snapshot_sha256,
        )
    else:
        columns, version = _source_snapshot(request.dataset_id, user["id"])
    invalid_columns = [column for column in request.mapping.values() if column is not None and columns and column not in columns]
    if invalid_columns:
        raise ProjectedSettingsError("Una o más columnas del mapeo ya no pertenecen a la fuente activa.")

    preferences = _read_preferences(client, user["id"], request.company_id)
    projected = preferences.get("arex_projected")
    projected = dict(projected) if isinstance(projected, dict) else {}
    sources = projected.get("sources")
    sources = dict(sources) if isinstance(sources, dict) else {}
    updated_at = datetime.now(timezone.utc).isoformat()
    config = request.config.model_dump(mode="json")
    if key:
        sources[key] = {
            "mapping": request.mapping,
            "config": config,
            "data_version": version,
            "source_type": request.source_type,
            "model_id": str(request.model_id) if request.model_id else None,
            "model_version": request.model_version,
            "source_id": str(request.source_id) if request.source_id else None,
            "expected_snapshot_sha256": request.expected_snapshot_sha256,
            "updated_at": updated_at,
        }
    else:
        projected["default_config"] = config
    projected.update({"sources": sources, "updated_at": updated_at})
    preferences["arex_projected"] = projected

    try:
        client.table("preferencias_usuario").upsert(
            {
                "usuario_id": user["id"],
                "empresa_id": request.company_id,
                "preferencias": preferences,
            },
            on_conflict="usuario_id,empresa_id",
        ).execute()
    except Exception as exc:
        raise ProjectedSettingsError("No se pudieron guardar los ajustes en PostgreSQL.", 503) from exc
    return read_projected_settings(
        user, request.company_id, request.dataset_id,
        source_type=request.source_type, model_id=str(request.model_id) if request.model_id else None,
        model_version=request.model_version, source_id=str(request.source_id) if request.source_id else None,
        expected_snapshot_sha256=request.expected_snapshot_sha256,
    )


def record_projected_run(user: dict[str, str], company_id: str, calculation: dict) -> None:
    """Persiste la trazabilidad compacta del cálculo, sin almacenar DataFrames completos."""
    client = _client_for_user(user.get("access_token"))
    _verify_company(client, company_id)
    preferences = _read_preferences(client, user["id"], company_id)
    projected = preferences.get("arex_projected")
    projected = dict(projected) if isinstance(projected, dict) else {}
    projected["last_run"] = {
        "result_id": calculation.get("result_id"),
        "source_id": calculation.get("source_id"),
        "source_type": calculation.get("source_type"),
        "source": calculation.get("source"),
        "source_version": calculation.get("source_version"),
        "model": calculation.get("model"),
        "calculated_at": calculation.get("calculated_at"),
        "mapping": calculation.get("mapping", {}),
        "config": calculation.get("config", {}),
        "summary": calculation.get("summary", {}),
    }
    projected["updated_at"] = datetime.now(timezone.utc).isoformat()
    preferences["arex_projected"] = projected
    try:
        client.table("preferencias_usuario").upsert(
            {
                "usuario_id": user["id"],
                "empresa_id": company_id,
                "preferencias": preferences,
            },
            on_conflict="usuario_id,empresa_id",
        ).execute()
    except Exception as exc:
        raise ProjectedSettingsError("No se pudo guardar la trazabilidad del cálculo.", 503) from exc


__all__ = [
    "ProjectedSettingsError",
    "list_projected_companies",
    "record_projected_run",
    "read_projected_settings",
    "save_projected_settings",
    "verify_projected_company",
]