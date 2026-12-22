"""Instancia aislada para ensayos locales de Supabase. Ejecutar con python -m infra.agent_lab."""
import base64
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

LAB = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "AREX" / "agent-lab-20261217" / "private"
API = "http://127.0.0.1:54321"
ORIGIN = "http://127.0.0.1:8011"


def config():
    values = dotenv_values(LAB / "agent.env", interpolate=False)
    db = urlsplit(values.get("AREX_AGENT_DATABASE_URL", ""))
    if (values.get("SUPABASE_URL") != API or db.hostname != "127.0.0.1" or db.port != 54322
            or db.username != "arex_lab_api" or db.path != "/postgres" or db.query or db.fragment):
        raise RuntimeError("El laboratorio solo admite el PostgreSQL de Supabase local.")
    key = values["SUPABASE_ANON_KEY"]
    if json.loads(base64.urlsafe_b64decode(key.split(".")[1] + "===")).get("role") != "anon":
        raise RuntimeError("La clave pública del laboratorio debe tener el rol anon.")
    return values


def main():
    cfg = config()
    os.environ.update(PYTHON_DOTENV_DISABLED="1", SUPABASE_URL=API, SUPABASE_ANON_KEY=cfg["SUPABASE_ANON_KEY"],
                      AREX_AGENT_DATABASE_URL=cfg["AREX_AGENT_DATABASE_URL"], AREX_AGENT_REQUIRE_DATABASE="1",
                      AREX_CORS_ORIGINS=ORIGIN, AREX_DB_ENDPOINT_ALLOWLIST="", GEMINI_API_KEY="", GOOGLE_API_KEY="",
                      OPENAI_API_KEY="", ANTHROPIC_API_KEY="")
    import uvicorn
    from fastapi.responses import Response
    from fastapi.routing import APIRoute
    from backend.main import app

    def local_config():
        public = dict(apiBaseUrl="", supabaseUrl=API, supabaseAnonKey=cfg["SUPABASE_ANON_KEY"],
                      authRedirectUrl=ORIGIN + "/")
        return Response("window.AREX_CONFIG = Object.freeze(" + json.dumps(public) + ");",
                        media_type="application/javascript", headers={"Cache-Control": "no-store"})

    app.router.routes.insert(0, APIRoute("/config.js", local_config, include_in_schema=False))
    uvicorn.run(app, host="127.0.0.1", port=8011, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
