"""Chromium local contra FastAPI en memoria, sin llamadas externas."""
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session, get_data_session
from backend.tests.test_arex_agent import fake_gemini


def test_chat_confirm_and_undo(monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    owner = "browser-agent"
    root = Path(__file__).resolve().parents[1] / "frontend/native"
    key = create_data_session(owner, "test.csv", pd.DataFrame(dict(SKU=["A", "B"], Stock=[2, 5])))
    fake_gemini(monkeypatch, [
        ("buscar_articulos", dict(filters=[dict(column="SKU", value="B")])),
        ("editar_datos", dict(operaciones=[dict(op="multiply_values", column="Stock", previous=True, value=2)])),
    ])
    app.dependency_overrides[get_current_user] = lambda: {"id": owner}
    client = TestClient(app)

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path.startswith("/api/"):
            response = client.request(request.method, url.path, content=request.post_data_buffer,
                                      headers={"Content-Type": "application/json"})
            route.fulfill(status=response.status_code, body=response.content, content_type=response.headers["content-type"])
        elif url.path.startswith("/js/"):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript")
        else:
            route.fulfill(content_type="text/html", body="<main></main>")

    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_default_timeout(6000)
            page.route("**/*", handle)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto("http://localhost/#/datos-lineal")
            page.evaluate("""async key => {
                const { setActiveDataset } = await import('/js/services/active-dataset.js')
                setActiveDataset({dataset_id:key, rows:2, filename:'test.csv'})
                const { renderArexChat } = await import('/js/modules/arex-chat.js')
                window.changes = []
                window.addEventListener('arex:dataset-updated', e => changes.push(e.detail.version))
                renderArexChat(document.querySelector('main'), 'test', 'browser-agent')
            }""", key)
            page.locator(".arex-native-launcher").click()
            page.locator("textarea").fill("Duplica el stock de B")
            page.locator(".arex-native-send").click()
            page.get_by_text("Confirmar cambios").wait_for()
            assert get_data_session(key, owner).edit_version == 0
            assert page.locator("table").count() == 1
            page.get_by_text("Confirmar cambios").click()
            page.get_by_text("Deshacer cambios").wait_for()
            assert get_data_session(key, owner).dataframe.Stock.tolist() == [2, 10]
            page.get_by_text("Deshacer cambios").click()
            page.get_by_text("Se deshicieron los cambios.").wait_for()
            assert get_data_session(key, owner).dataframe.Stock.tolist() == [2, 5]
            assert page.evaluate("changes") == [1, 2]
            assert page.evaluate("""async () => {
                const {requestView} = await import('/js/services/agent.js')
                return !requestView({type:'navigate',route:'javascript:alert(1)'})
                  && requestView({type:'navigate',route:'dashboard',tab:'ventas'})
                  && location.hash === '#/dashboard'
            }""")
            assert not errors
            browser.close()
    finally:
        app.dependency_overrides.pop(get_current_user)
        delete_data_session(key, owner)
