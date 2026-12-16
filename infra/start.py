"""Container entrypoint. Serve only explicitly public Supabase settings."""
import base64
import json
import logging
import os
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
    values = dict(apiBaseUrl="", supabaseUrl=url, supabaseAnonKey=key, authRedirectUrl="")
    return "window.AREX_CONFIG = Object.freeze(" + json.dumps(values) + ");"


if __name__ == "__main__":
    script = public_config(os.getenv("SUPABASE_URL", "").rstrip("/"),
                           os.getenv("SUPABASE_ANON_KEY", ""))
    metrics_logger = logging.getLogger("backend.services.data_sessions")
    metrics_logger.setLevel(logging.INFO)
    if not metrics_logger.handlers:
        metrics_logger.addHandler(logging.StreamHandler())
    metrics_logger.propagate = False
    from backend.main import app

    def config_js():
        return Response(script, media_type="application/javascript",
                        headers={"Cache-Control": "private, no-store"})

    app.router.routes.insert(0, APIRoute("/config.js", config_js, include_in_schema=False))
    uvicorn.run(app, host="0.0.0.0", port=8080, workers=1, proxy_headers=False,
                limit_concurrency=int(os.environ.get("AREX_CONCURRENCY", "16")),
                access_log=False, log_config=None)
