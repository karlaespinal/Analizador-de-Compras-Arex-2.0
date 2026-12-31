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


def test_company_routes_are_registered_on_public_application() -> None:
    client = TestClient(public_app)
    response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert {"get"} <= paths["/api/v1/companies/context"].keys()
    assert {"get", "post", "patch"} <= paths["/api/v1/companies/{company_id}/members"].keys()
    assert "/api/v1/api/v1/companies/context" not in paths

    context = client.get("/api/v1/companies/context")
    members = client.get("/api/v1/companies/00000000-0000-4000-8000-000000000001/members")
    missing = client.get("/api/v1/companies/not-a-real-route")
    assert context.status_code == 401
    assert members.status_code == 401
    assert missing.status_code == 404



def test_private_browser_profiles_are_not_static_assets(tmp_path, monkeypatch):
    from backend import main

    # Exercise the allowlist without relying on a developer's configuration or browser data.
    (tmp_path / "index.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "config.js").write_bytes((main.FRONTEND_DIR / "config.example.js").read_bytes())
    profile = tmp_path / "tests/.smoke-chrome-profile-phase41/Default"
    profile.mkdir(parents=True)
    (profile / "Preferences").write_text("{}", encoding="utf-8")
    (tmp_path / "tests/private.mjs").write_text("export {}", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIR", tmp_path)
    client = TestClient(main.create_app())
    assert client.get("/config.js").status_code == 200
    assert client.get("/tests/private.mjs").status_code == 404
    assert client.get("/tests/.smoke-chrome-profile-phase41/Default/Preferences").status_code == 404
    denied = client.get("/api/v1/consolidation/projects")
    assert denied.status_code == 401
    assert len(denied.headers["X-AREX-Request-ID"]) == 32
