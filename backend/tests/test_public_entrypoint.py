from fastapi import FastAPI

from app import app as public_app
from backend.main import app as configured_app
from fastapi.testclient import TestClient


def test_app_module_exports_configured_fastapi_instance() -> None:
    assert isinstance(public_app, FastAPI)
    assert public_app is configured_app


def test_fastapi_serves_native_frontend_and_static_assets() -> None:
    client = TestClient(public_app)

    page = client.get("/")
    favicon = client.get("/favicon.ico")
    css = client.get("/css/base/base.css")
    javascript = client.get("/js/core/app.js")

    assert page.status_code == 200
    assert 'id="app"' in page.text
    assert 'href="/favicon.ico"' in page.text
    assert favicon.status_code == 200
    assert favicon.content[:4] == b"\x00\x00\x01\x00"
    assert css.status_code == 200
    assert javascript.status_code == 200


def test_api_docs_remain_available_with_frontend_mount() -> None:
    response = TestClient(public_app).get("/docs")

    assert response.status_code == 200
