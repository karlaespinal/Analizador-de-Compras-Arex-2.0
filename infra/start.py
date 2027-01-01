"""Container entrypoint. Serve only explicitly public Supabase settings."""
import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import re

import uvicorn
from fastapi.responses import Response
from fastapi.routing import APIRoute


def public_config(url, key):
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+", url):
        raise ValueError("Invalid SUPABASE_URL")
    if not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key):
        try:
            _, payload, _ = key.split(".")
            role = json.loads(base64.urlsafe_b64decode(payload + "==="))["role"]
        except (KeyError, ValueError, TypeError):
            role = None
        if role != "anon":
            raise ValueError("Expected a public Supabase key")
    legal = (Path(__file__).resolve().parents[1] / "frontend/native/legal/pagina.html").is_file()
    values = dict(apiBaseUrl="", supabaseUrl=url, supabaseAnonKey=key, authRedirectUrl="",
                  legalDocuments=legal, googleConnector=os.getenv("AREX_GOOGLE_CONNECTOR_ENABLED") == "true",
                  googleOwnerPilot=os.getenv("AREX_GOOGLE_OWNER_PILOT") == "true")
    return "window.AREX_CONFIG = Object.freeze(" + json.dumps(values) + ");"


class GoogleCallbackScheme:
    """Private container only. The Worker strips any client-provided attestation."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/api/v1/integrations/google/callback":
            from starlette.datastructures import Headers
            headers = Headers(scope=scope)
            if (scope["method"] != "GET" or headers.getlist("host") != ["arexanalytics.com"]
                    or headers.getlist("x-arex-google-callback") != ["https"]):
                return await Response(status_code=400, headers={
                    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"
                })(scope, receive, send)
            scope = {**scope, "scheme": "https"}
        return await self.app(scope, receive, send)


class ApiConcurrency:
    """Bound API work (including streaming) independently of static file connections."""

    def __init__(self, app, limit):
        self.app = app
        self.slots = asyncio.Semaphore(limit)

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or not scope["path"].startswith("/api/")
                or scope["path"] == "/api/v1/health"):
            return await self.app(scope, receive, send)
        if self.slots.locked():
            busy = Response("Service Unavailable", status_code=503, media_type="text/plain",
                            headers={"Retry-After": "1", "Cache-Control": "no-store"})
            return await busy(scope, receive, send)
        async with self.slots:
            return await self.app(scope, receive, send)


def install_frontend(app, directory, url, key):
    # Deliver validated public settings with the document, before any module imports.
    script = public_config(url, key)
    template = (directory / "index.html").read_text(encoding="utf-8")
    if not (directory / "legal/pagina.html").is_file():
        template = re.sub(r'<!-- legal:start -->.*?<!-- legal:end -->', '', template, flags=re.S)
    tag = '<script src="./config.js"></script>'
    if template.count(tag) != 1:
        raise RuntimeError("Expected one public configuration script in index.html")
    inline = script.replace("<", "\\u003c")
    html = template.replace(tag, f"<script>{inline}</script>")
    headers = {"Cache-Control": "private, no-store"}

    async def index():
        return Response(html, media_type="text/html", headers=headers)

    async def config_js():
        # Older pages can still request this file.
        return Response(script, media_type="application/javascript", headers=headers)

    for path, handler in (("/", index), ("/index.html", index), ("/config.js", config_js)):
        app.router.routes.insert(0, APIRoute(path, handler, methods=["GET", "HEAD"], include_in_schema=False))


def check_space_startup():
    """One read-only probe per container. A failure leaves other modules available."""
    from uuid import uuid4
    from backend.api.routes import health
    from backend.services.arex_agent.storage import connection
    from backend.services.space_objects import BoundObjects, PREFIX

    if os.getenv("AREX_SPACE_STORE") != "binding":
        return
    try:
        BoundObjects().request("HEAD", PREFIX + str(uuid4()) + ".table")
        with connection() as db:
            db.execute("set transaction read only")
            db.execute("set local role arex_agent_runtime")
            db.execute("set local statement_timeout='5s'")
            db.execute("select * from arex_space.sources s join arex_space.versions v on s.id=v.source_id limit 0")
            db.execute("select * from arex_space.active_sources limit 0")
            if db.execute("select count(*) from arex_space.settings").fetchone() != (1,):
                raise RuntimeError("Missing settings")
        health.space_startup = "ready"
    except Exception as exc:
        health.space_startup = "unavailable"
        logging.warning("space startup check failed: %s", type(exc).__name__)


if __name__ == "__main__":
    metrics_logger = logging.getLogger("backend.services.data_sessions")
    metrics_logger.setLevel(logging.INFO)
    if not metrics_logger.handlers:
        metrics_logger.addHandler(logging.StreamHandler())
    metrics_logger.propagate = False
    from backend.main import FRONTEND_DIR, app
    check_space_startup()

    install_frontend(app, FRONTEND_DIR, os.getenv("SUPABASE_URL", "").rstrip("/"),
                     os.getenv("SUPABASE_ANON_KEY", ""))
    limit = int(os.environ.get("AREX_CONCURRENCY", "16"))
    if limit < 1:
        raise ValueError("AREX_CONCURRENCY must be positive")
    app.add_middleware(ApiConcurrency, limit=limit)
    app.add_middleware(GoogleCallbackScheme)
    # Uvicorn also counts idle keep-alive connections and parallel CSS/JS downloads.
    uvicorn.run(app, host="0.0.0.0", port=8080, workers=1, proxy_headers=False,
                limit_concurrency=limit + 128,
                access_log=False, log_config=None)
