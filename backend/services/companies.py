"""Acceso multiempresa con la identidad y las políticas RLS de Supabase."""

from __future__ import annotations

from typing import Any

import httpx
from supabase import create_client

from backend.config import get_supabase_credentials


class CompanyManagementError(ValueError):
    """Error controlado al leer o modificar empresas y membresías."""

    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _client_for_user(access_token: str | None):
    credentials = get_supabase_credentials()
    if credentials is None:
        raise CompanyManagementError("La conexión de autenticación multiempresa no está configurada.")
    if not access_token:
        raise CompanyManagementError("Se requiere una sesión autenticada.", 401)
    try:
        client = create_client(*credentials)
        client.postgrest.auth(access_token)
        return client
    except Exception as exc:
        raise CompanyManagementError("No se pudo iniciar una conexión segura con Supabase.") from exc


def _rows(query, detail: str) -> list[dict[str, Any]]:
    try:
        response = query.execute()
    except Exception as exc:
        raise CompanyManagementError(detail) from exc
    result = response.data or []
    return result if isinstance(result, list) else [result]


def _rpc(client, name: str, params: dict | None = None, detail: str = "No se pudo validar el acceso multiempresa."):
    try:
        response = client.rpc(name, params or {}).execute()
        return response.data
    except Exception as exc:
        raise CompanyManagementError(detail) from exc


def _ensure_not_blocked(client) -> None:
    if _rpc(
        client,
        "arex_usuario_actual_bloqueado",
        detail="No se pudo comprobar el estado de la cuenta.",
    ) is True:
        raise CompanyManagementError("La cuenta está bloqueada y no puede administrar empresas.", 403)


def _require_company_access(client, company_id: str) -> None:
    if _rpc(client, "es_miembro_empresa", {"p_empresa_id": company_id}) is not True:
        raise CompanyManagementError("No tienes acceso a la empresa seleccionada.", 403)


def _require_company_admin(client, company_id: str) -> None:
    if _rpc(client, "es_admin_empresa", {"p_empresa_id": company_id}) is not True:
        raise CompanyManagementError("Se requiere permiso de administración para esta empresa.", 403)


def _require_global_admin(client) -> None:
    _ensure_not_blocked(client)
    if _rpc(client, "es_superadministrador") is not True:
        raise CompanyManagementError("Solo el titular de AREX puede administrar cuentas globales.", 403)


def list_global_users(user: dict[str, str]) -> dict:
    client = _client_for_user(user.get("access_token"))
    _require_global_admin(client)
    users = _rpc(client, "arex_directorio_global", detail="No se pudo cargar el directorio global.")
    if not isinstance(users, list):
        raise CompanyManagementError("Directorio global no disponible.")
    return {"users": users}


def set_global_block(user: dict[str, str], target: str, blocked: bool) -> dict:
    client = _client_for_user(user.get("access_token"))
    _require_global_admin(client)
    if target == user["id"]:
        raise CompanyManagementError("No puedes modificar el acceso de tu propia cuenta.", 403)
    # The deployed name of supabase/functions/control-accesos is swift-responder.
    # Only the Edge Function has admin credentials. It checks the caller again.
    url, key = get_supabase_credentials()
    try:
        result = httpx.post(
            f"{url}/functions/v1/swift-responder",
            headers={"apikey": key, "Authorization": f"Bearer {user['access_token']}"},
            json={"usuario_id": target, "bloquear": blocked}, timeout=15,
        )
        if result.status_code in (401, 403, 409):
            raise CompanyManagementError("El cambio de acceso no está autorizado.", result.status_code)
        result.raise_for_status()
        if result.json().get("ok") is not True:
            raise CompanyManagementError("No se confirmó el cambio de acceso.")
    except CompanyManagementError:
        raise
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise CompanyManagementError("No se confirmó el cambio. Actualiza el directorio antes de reintentar.") from exc
    return {"ok": True}


def get_company_context(user: dict[str, str]) -> dict:
    """Devuelve exclusivamente el contexto que Supabase autoriza al usuario."""
    client = _client_for_user(user.get("access_token"))
    _ensure_not_blocked(client)
    context = _rpc(
        client,
        "obtener_contexto_usuario",
        detail="No se pudo recuperar el contexto empresarial autorizado.",
    )
    if isinstance(context, list) and len(context) == 1:
        context = context[0]
    if not isinstance(context, dict):
        raise CompanyManagementError("Supabase devolvió un contexto empresarial no válido.")
    if context.get("bloqueado") is True:
        raise CompanyManagementError("La cuenta está bloqueada y no puede acceder a AREX.", 403)

    global_role = context.get("rol_global")
    global_code = global_role.get("codigo") if isinstance(global_role, dict) else None
    if global_code == "superadmin_arex" and _rpc(client, "es_superadministrador") is not True:
        global_role = global_code = None
    companies: dict[str, dict] = {}
    for membership in context.get("membresias", []):
        if not isinstance(membership, dict) or membership.get("activo") is not True:
            continue
        company = membership.get("empresa")
        role = membership.get("rol")
        if not isinstance(company, dict) or not company.get("id") or not isinstance(role, dict):
            continue
        if role.get("codigo") == "superadmin_arex":
            continue
        companies[str(company["id"])] = {
            "id": str(company["id"]),
            "nombre": company.get("nombre") or "Empresa",
            "nombre_comercial": company.get("nombre_comercial"),
            "pais": company.get("pais"),
            "role_code": role.get("codigo"),
            "role_name": role.get("nombre"),
            "active": True,
        }

    if global_code == "superadmin_arex":
        for company in context.get("empresas", []):
            if not isinstance(company, dict) or not company.get("id"):
                continue
            if str(company["id"]) in companies:
                continue
            companies[str(company["id"])] = {
                "id": str(company["id"]),
                "nombre": company.get("nombre") or "Empresa",
                "nombre_comercial": company.get("nombre_comercial"),
                "pais": company.get("pais"),
                "role_code": "superadmin_arex",
                "role_name": global_role.get("nombre", "Superadministrador AREX"),
                "active": True,
            }

    return {
        "companies": sorted(companies.values(), key=lambda item: (item["nombre"].casefold(), item["id"])),
        "global_role": global_role if isinstance(global_role, dict) else None,
    }


def _list_company_members(client, company_id: str) -> tuple[list[dict], bool]:
    _ensure_not_blocked(client)
    _require_company_access(client, company_id)
    can_manage = _rpc(client, "es_admin_empresa", {"p_empresa_id": company_id}) is True
    members = _rows(
        client.table("empresa_usuarios")
        .select("empresa_id, usuario_id, rol_id, activo, created_at, roles!inner(codigo, nombre)")
        .eq("empresa_id", company_id)
        .order("created_at"),
        "No se pudieron consultar los miembros autorizados de la empresa.",
    )
    user_ids = [str(row["usuario_id"]) for row in members if row.get("usuario_id")]
    profiles = _rows(
        client.table("perfiles")
        .select("usuario_id, nombre_completo, email")
        .in_("usuario_id", user_ids),
        "No se pudieron consultar los perfiles visibles para esta empresa.",
    ) if user_ids else []
    profiles_by_id = {str(profile.get("usuario_id")): profile for profile in profiles}
    result = []
    for row in members:
        profile = profiles_by_id.get(str(row.get("usuario_id")), {})
        role = row.get("roles") or {}
        result.append({
            "user_id": str(row.get("usuario_id", "")),
            "name": profile.get("nombre_completo") or "—",
            "email": profile.get("email") or None,
            "role_code": role.get("codigo"),
            "role_name": role.get("nombre") or "Sin rol",
            "active": bool(row.get("activo")),
            "joined_at": row.get("created_at"),
        })
    return result, can_manage


def list_company_members(user: dict[str, str], company_id: str) -> dict:
    client = _client_for_user(user.get("access_token"))
    members, can_manage = _list_company_members(client, company_id)
    summary = None
    if can_manage:
        active = [member for member in members if member["active"]]
        summary = {
            "total_members": len(members),
            "active_users": len(active),
            "inactive_users": len(members) - len(active),
            "administrators": sum(member["role_code"] == "admin_empresa" for member in active),
            "analysts": sum(member["role_code"] == "analista" for member in active),
        }
    return {"company_id": company_id, "can_manage": can_manage, "summary": summary, "members": members}


def _call_manage_rpc(client, company_id: str, email: str, role_code: str, active: bool) -> str:
    try:
        response = client.rpc("administrar_miembro_empresa", {
            "p_empresa_id": company_id,
            "p_email": email,
            "p_rol_codigo": role_code,
            "p_activo": active,
        }).execute()
    except Exception as exc:
        message = str(exc).casefold()
        if "bloquead" in message:
            raise CompanyManagementError("La cuenta destino está bloqueada; no se modificó la membresía.", 422) from exc
        if "permiso" in message or "permission" in message or "sesión autenticada" in message:
            raise CompanyManagementError("Supabase rechazó la operación por permisos.", 403) from exc
        if "último administrador" in message or "al menos un administrador" in message:
            raise CompanyManagementError("La empresa debe conservar al menos un administrador activo.", 409) from exc
        if "cuenta confirmada" in message or "correo confirmado" in message:
            raise CompanyManagementError("No existe una cuenta con correo confirmado para esa dirección.", 404) from exc
        if "rol" in message and "inválido" in message:
            raise CompanyManagementError("El rol solicitado no está permitido.", 422) from exc
        raise CompanyManagementError("No se pudo completar la operación de membresía.") from exc
    return str(response.data or "")


def add_company_member(user: dict[str, str], company_id: str, email: str, role_code: str) -> dict:
    email = email.strip().casefold()
    client = _client_for_user(user.get("access_token"))
    _ensure_not_blocked(client)
    _require_company_admin(client, company_id)
    existing, _ = _list_company_members(client, company_id)
    if any((member.get("email") or "").casefold() == email.casefold() for member in existing):
        raise CompanyManagementError("Ese usuario ya tiene una membresía en esta empresa; edita la existente.", 409)
    user_id = _call_manage_rpc(client, company_id, email, role_code, True)
    return {"user_id": user_id, "active": True, "role_code": role_code}


def update_company_member(user: dict[str, str], company_id: str, email: str, role_code: str, active: bool) -> dict:
    email = email.strip().casefold()
    client = _client_for_user(user.get("access_token"))
    _ensure_not_blocked(client)
    _require_company_admin(client, company_id)
    existing, _ = _list_company_members(client, company_id)
    if not any((member.get("email") or "").casefold() == email.casefold() for member in existing):
        raise CompanyManagementError("El usuario no es miembro de esta empresa.", 404)
    user_id = _call_manage_rpc(client, company_id, email, role_code, active)
    return {"user_id": user_id, "active": active, "role_code": role_code}