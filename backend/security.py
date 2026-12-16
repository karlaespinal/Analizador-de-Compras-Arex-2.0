"""Autenticación de solicitudes de la API con tokens de Supabase Auth."""

from __future__ import annotations

import base64
import json

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.config import get_supabase_credentials

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, str]:
    """Valida el token contra Supabase Auth; no confía en claims del navegador."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Se requiere una sesión válida.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    configuration = get_supabase_credentials()
    if configuration is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="La autenticación del backend no está configurada.",
        )

    try:
        from supabase import create_client

        response = create_client(*configuration).auth.get_user(credentials.credentials)
        user = response.user
        # Supabase has authenticated this exact JWT. Its AMR can only restrict
        # access here. Identity and permissions never come from a local decode.
        _, payload, _ = credentials.credentials.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "==="))
        recovery = any(item.get("method") == "recovery" for item in claims.get("amr", []))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="La sesión no es válida o ha expirado.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if user is None or not getattr(user, "id", None):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="La sesión no es válida o ha expirado.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if recovery:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Completa la recuperación de contraseña e inicia sesión para acceder a AREX.",
        )

    return {
        "id": str(user.id),
        "email": str(getattr(user, "email", "") or ""),
        "access_token": credentials.credentials,
    }