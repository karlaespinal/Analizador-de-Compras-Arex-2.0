"""Configuración del backend AREX 2.0."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from core.arex_prompt import MODELO_DEFAULT

load_dotenv()
load_dotenv(Path(__file__).with_name(".env"), override=False)


def get_allowed_origins() -> list[str]:
    """Devuelve los orígenes permitidos para la API, configurables por entorno."""
    raw_origins = os.getenv(
        "AREX_CORS_ORIGINS",
        "",
    )
    return [origin.strip().rstrip("/") for origin in raw_origins.split(",") if origin.strip()]


def get_analytics_max_concurrent_queries() -> int:
    """Límite interactivo por proceso; no se comparte entre workers Uvicorn."""
    try:
        value = int(os.getenv("AREX_ANALYTICS_MAX_CONCURRENT_QUERIES", "2"))
    except ValueError:
        return 2
    return value if 1 <= value <= 4 else 2


def get_supabase_credentials() -> tuple[str, str] | None:
    """Devuelve la URL y la clave pública requeridas para validar tokens de Supabase."""
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    anon_key = os.getenv("SUPABASE_ANON_KEY", "").strip()
    return (url, anon_key) if url and anon_key else None


def get_gemini_api_key() -> str:
    """Lee la clave de Gemini solo desde configuración del servidor."""
    return os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()


def get_gemini_model() -> str:
    """Permite elegir el modelo desde el entorno manteniendo el modelo heredado por defecto."""
    return os.getenv("AREX_GEMINI_MODEL", "").strip() or MODELO_DEFAULT


def get_allowed_database_endpoints() -> set[tuple[str, int]]:
    """Pares host/puerto permitidos para reducir conexiones salientes arbitrarias."""
    raw_endpoints = os.getenv("AREX_DB_ENDPOINT_ALLOWLIST", "")
    endpoints = set()
    for entry in raw_endpoints.split(","):
        value = entry.strip()
        if not value:
            continue
        if value.startswith("[") and "]" in value:
            host, separator, raw_port = value[1:].partition("]:")
            if not separator:
                continue
        else:
            host, separator, raw_port = value.rpartition(":")
            if not separator:
                continue
        try:
            port = int(raw_port)
        except ValueError:
            continue
        if host and 1 <= port <= 65535:
            endpoints.add((host.rstrip(".").casefold(), port))
    return endpoints
