"""Registro de privacidad bajo el JWT del usuario, sin privilegios de servicio."""
from datetime import datetime, timezone
from functools import lru_cache
import logging

from backend.services.arex_agent.storage import request_id

import httpx
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict

from backend.config import get_supabase_credentials

# Solo cambiar tras una revisión del compromiso, nunca con el número de compilación.
POLICY_VERSION = "1.0"


class _Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str
    policy_version: str
    accepted_at: AwareDatetime


@lru_cache(maxsize=1)
def _transport():
    # Compartir conexiones, nunca tokens ni decisiones de acceso entre peticiones.
    return httpx.Client(timeout=httpx.Timeout(6, connect=3), follow_redirects=False)


def receipt(user: dict[str, str], *, record: bool = False) -> datetime | None:
    credentials = get_supabase_credentials()
    unavailable = "No se pudo verificar el compromiso de privacidad. Inténtalo de nuevo."
    stage = "privacy_accept" if record else "privacy_status"

    def fail(reason, http_status=None):
        logging.getLogger(__name__).warning("request=%s stage=%s error=%s upstream=%s",
                                            request_id.get(), stage, reason, http_status or "-")
        if http_status == 401:
            raise HTTPException(401, "La sesión no es válida o ha expirado.",
                                headers={"WWW-Authenticate": "Bearer"}) from None
        if http_status == 403:
            raise HTTPException(403, "Supabase denegó el acceso al registro de privacidad.") from None
        raise HTTPException(503, unavailable) from None

    if not credentials or not user.get("access_token"):
        fail("configuration")
    url, anon = credentials
    headers = {"apikey": anon, "Authorization": "Bearer " + user["access_token"]}
    try:
        if record:
            response = _transport().post(
                url + "/rest/v1/rpc/accept_arex_privacy",
                json={"p_version": POLICY_VERSION}, headers=headers,
            )
        else:
            response = _transport().get(
                url + "/rest/v1/user_privacy_acceptances",
                params={"select": "user_id,policy_version,accepted_at",
                        "user_id": "eq." + user["id"], "policy_version": "eq." + POLICY_VERSION},
                headers=headers,
            )
        if response.status_code != 200:
            # Solo códigos conocidos, sin cuerpos, JWT ni datos del comprobante.
            try:
                body = response.json()
                code = body.get("code") if isinstance(body, dict) else None
            except ValueError:
                code = None
            known = ("42501", "42P01", "42883", "PGRST202", "PGRST205", "PGRST301", "PGRST303")
            fail(code if code in known else "upstream", response.status_code)
        rows = response.json()
        if rows == [] and not record:
            return None
        if not isinstance(rows, list) or len(rows) != 1:
            raise ValueError("Invalid receipt count")
        row = _Receipt.model_validate(rows[0])
        if row.user_id != user["id"] or row.policy_version != POLICY_VERSION:
            raise ValueError("Mismatched receipt")
        return row.accepted_at.astimezone(timezone.utc)
    except (httpx.HTTPError, ValueError) as exc:
        fail(type(exc).__name__)
