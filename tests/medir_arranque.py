"""Mide el login de Streamlit y las importaciones que preceden al Dashboard."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["AREX_AUTH_METRICS"] = "1"

MODULOS_POST_LOGIN = (
    "auth.logout",
    "database.consultas",
    "database.conexion",
    "ui.graficos",
    "ui.arex",
    "ui.dashboard",
    "ui.datos_lineal",
    "ui.estilos",
    "ui.configuraciones",
    "ui.panel_control",
    "ui.tablas_relacionadas",
    "ui.en_vivo",
    "ui.proyectado",
    "core.estado",
)


def medir_login() -> dict:
    from streamlit.testing.v1 import AppTest
    from auth import session as auth_session

    cliente = SimpleNamespace(auth=SimpleNamespace())
    app = AppTest.from_file(str(ROOT / "streamlit_app.py"))
    with patch.object(auth_session, "obtener_cliente_supabase", return_value=cliente):
        inicio = time.perf_counter()
        app.run(timeout=30)
        primer_run = time.perf_counter() - inicio
        if app.exception:
            raise RuntimeError("AppTest falló en el primer render del login.")

        inicio = time.perf_counter()
        app.run(timeout=30)
        rerun = time.perf_counter() - inicio
        if app.exception:
            raise RuntimeError("AppTest falló en el rerun del login.")

    bytes_markdown = sum(
        len(str(element.value).encode("utf-8")) for element in app.markdown
    )
    return {
        "primer_run_login_segundos": round(primer_run, 6),
        "rerun_login_segundos": round(rerun, 6),
        "markdown_login_bytes": bytes_markdown,
    }


def medir_importaciones() -> dict[str, float]:
    entorno = os.environ.copy()
    entorno["PYTHONPATH"] = str(ROOT)
    for nombre in tuple(entorno):
        if nombre.startswith(("SUPABASE_", "GEMINI_")):
            entorno.pop(nombre)
    duraciones = {}
    for modulo_objetivo in MODULOS_POST_LOGIN:
        codigo = f"import {modulo_objetivo}"
        proceso = subprocess.run(
            [sys.executable, "-X", "importtime", "-c", codigo],
            cwd=ROOT,
            env=entorno,
            capture_output=True,
            text=True,
            check=False,
        )
        if proceso.returncode:
            raise RuntimeError(
                "Falló la importación medida (código "
                f"{proceso.returncode}); no se muestra stderr para evitar registrar datos sensibles."
            )
        salida_importtime = f"{proceso.stdout}\n{proceso.stderr}"
        for linea in salida_importtime.splitlines():
            partes = linea.split("|")
            if len(partes) < 3 or not partes[0].startswith("import time:"):
                continue
            modulo = linea.rsplit("|", 1)[-1].strip().lstrip("| ").strip()
            if modulo == modulo_objetivo:
                try:
                    duraciones[modulo] = round(int(partes[1].strip()) / 1000, 3)
                except ValueError:
                    continue
                break
        if modulo_objetivo not in duraciones:
            raise RuntimeError(f"No se encontró el tiempo de importación de {modulo_objetivo}.")
    return duraciones


def main() -> None:
    metricas = {
        "python": sys.version.split()[0],
        **medir_login(),
        "importaciones_post_login_ms": medir_importaciones(),
    }
    print(json.dumps(metricas, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()