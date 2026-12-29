"""Offline checks for the container's login document and request limits."""
import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from infra.start import ApiConcurrency, install_frontend, public_config

NATIVE = Path(__file__).resolve().parents[1] / "frontend/native"
URL = "https://example.invalid"
KEY = "sb_publishable_test"


def test_document_includes_only_validated_settings_before_modules():
    app = FastAPI()
    install_frontend(app, NATIVE, URL, KEY)
    client = TestClient(app)
    script = public_config(URL, KEY)
    assert client.get("/config.js").text == script
    for path in ("/", "/index.html"):
        response = client.get(path)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        assert '<script src="./config.js">' not in response.text
        assert response.text.index(script) < response.text.index('type="module"')
        assert client.head(path).status_code == 200

    with pytest.raises(ValueError):
        install_frontend(FastAPI(), NATIVE, URL, "sb_secret_test")


def test_legacy_key_cannot_end_script_tag():
    app = FastAPI()
    install_frontend(app, NATIVE, URL, "a.eyJyb2xlIjoiYW5vbiJ9.b</script>")
    html = TestClient(app).get("/").text
    assert "b</script>" not in html
    assert r"b\u003c/script>" in html


def test_saturated_api_leaves_login_and_health_available():
    async def exercise():
        app = FastAPI()
        app.add_middleware(ApiConcurrency, limit=1)
        install_frontend(app, NATIVE, URL, KEY)
        entered, release = asyncio.Event(), asyncio.Event()

        @app.get("/api/v1/slow")
        async def slow():
            entered.set()
            await release.wait()
            return "ok"

        @app.get("/api/v1/health")
        async def health():
            return "ok"

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=URL) as client:
            first = asyncio.create_task(client.get("/api/v1/slow"))
            await entered.wait()
            try:
                assert (await client.get("/api/v1/slow")).status_code == 503
                for path in ("/", "/config.js", "/api/v1/health"):
                    assert (await client.get(path)).status_code == 200
            finally:
                release.set()
                await first
            assert (await client.get("/api/v1/slow")).status_code == 200

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))
