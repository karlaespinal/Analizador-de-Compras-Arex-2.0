"""Validaciones de destino y política de red para certificaciones locales."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit


class LocalPreflightError(ValueError):
    """El destino de una prueba no pertenece al entorno local autorizado."""


def _parts(value: str, name: str):
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").casefold()
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise LocalPreflightError(f"{name} no es un destino válido.") from exc
    if not parsed.scheme or not host:
        raise LocalPreflightError(f"{name} no es un destino válido.")
    return parsed, host, port


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_local_test_targets(*, auth_url: str, database_url: str, app_url: str) -> tuple[str, ...]:
    """Falla cerrado salvo Auth, PostgreSQL y la app local en sus puertos previstos."""
    auth, auth_host, auth_port = _parts(auth_url, "Supabase Auth")
    database, database_host, database_port = _parts(database_url, "PostgreSQL")
    app, app_host, app_port = _parts(app_url, "FastAPI")

    if auth.scheme != "http" or auth.username or auth.password or not _is_loopback(auth_host) or auth_port != 54321:
        raise LocalPreflightError("Supabase Auth de pruebas debe ser HTTP loopback en el puerto 54321.")
    if database.scheme not in {"postgres", "postgresql"} or not _is_loopback(database_host) \
            or database_port != 54322 or database.path not in {"/postgres", "/postgres/"}:
        raise LocalPreflightError("PostgreSQL de pruebas debe usar el DSN dedicado loopback en 54322/postgres.")
    if app.scheme != "http" or app.username or app.password or not _is_loopback(app_host) or app_port != 18011:
        raise LocalPreflightError("FastAPI de certificación debe usar HTTP loopback en el puerto 18011.")

    if database.query not in {"", "sslmode=disable"} or database.fragment:
        raise LocalPreflightError("El DSN local no permite redirecciones ni parámetros adicionales.")
    if any(value.query or value.fragment or value.path not in {"", "/"} for value in (auth, app)):
        raise LocalPreflightError("Los servicios locales requieren orígenes simples.")
    return tuple(sanitize_destination(value) for value in (auth_url, database_url, app_url))


def sanitize_destination(value: str) -> str:
    """Registra origen/host/puerto únicamente; nunca usuario, ruta ni query."""
    parsed, host, port = _parts(value, "Destino de red")
    display_host = f"[{host}]" if ":" in host else host
    suffix = f":{port}" if port is not None else ""
    return f"{parsed.scheme.casefold()}://{display_host}{suffix}"


def browser_destination_allowed(value: str, *, app_url: str, auth_url: str) -> bool:
    """Permite solo los orígenes locales y hosts estáticos de frontend documentados."""
    try:
        parsed, host, _ = _parts(value, "Destino del navegador")
        app_parts, app_host, app_port = _parts(app_url, "FastAPI")
        auth_parts, auth_host, auth_port = _parts(auth_url, "Supabase Auth")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except LocalPreflightError:
        return False

    if parsed.username or parsed.password:
        return False

    if host == "supabase.co" or host.endswith(".supabase.co"):
        return False
    if (parsed.scheme, host, port) in {
        (app_parts.scheme, app_host, app_port),
        (auth_parts.scheme, auth_host, auth_port),
    }:
        return True
    return parsed.scheme == "https" and host in {
        "esm.sh", "fonts.googleapis.com", "fonts.gstatic.com",
    }


def browser_request_allowed(value: str, headers: dict[str, str], *, app_url: str, auth_url: str) -> bool:
    """Los hosts de terceros aprobados para estáticos nunca reciben credenciales."""
    if not browser_destination_allowed(value, app_url=app_url, auth_url=auth_url):
        return False
    parsed, host, port = _parts(value, "Destino del navegador")
    local_origins = set()
    for local_url in (app_url, auth_url):
        local, local_host, local_port = _parts(local_url, "Destino local")
        local_origins.add((local.scheme, local_host, local_port or (443 if local.scheme == "https" else 80)))
    if (parsed.scheme, host, port or (443 if parsed.scheme == "https" else 80)) in local_origins:
        return True
    sensitive_headers = {"authorization", "cookie", "proxy-authorization"}
    return not any(name.casefold() in sensitive_headers and value for name, value in headers.items())