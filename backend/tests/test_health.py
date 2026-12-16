from fastapi.testclient import TestClient

from backend.main import app


def test_health_endpoint_reports_api_availability() -> None:
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    assert response.headers["X-AREX-Data-Protocol"] == "import-v2"
    assert response.json() == {
        "status": "ok",
        "service": "arex-api",
        "version": "0.1.0",
    }


def test_health_endpoint_uses_same_origin_without_cors_headers() -> None:
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
