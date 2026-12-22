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


def test_projected_chat_template_and_history(monkeypatch):
    import json
    from backend.tests.test_projected import _source, _request
    from backend.services.projected_sessions import delete_projected_result

    playwright = pytest.importorskip("playwright.sync_api")
    owner = "projected-browser"
    root = Path(__file__).resolve().parents[1] / "frontend/native"
    key = create_data_session(owner, "test.xlsx", _source())
    fake_gemini(monkeypatch, [("proponer_cambios_proyectado", {"operaciones": [
        dict(op="add_formula_column", column="Unidades dobles", formula='col("Stock actual") * 2'),
        dict(op="move_column", column="Unidades dobles", position=1),
    ]}), ("incorporar_datos_lineal", {"code": "N-12", "quantity": 45})])
    extra_id = None
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"id": owner})
    client = TestClient(app)
    calc = client.post("/api/v1/projected/calculate", json=_request(key)).json()

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            return route.abort()
        if url.path.startswith("/api/"):
            response = client.request(request.method, url.path, content=request.post_data_buffer,
                                      headers={"Content-Type": request.headers.get("content-type", "application/json")})
            return route.fulfill(status=response.status_code, body=response.content,
                                 content_type=response.headers.get("content-type"))
        if url.path.startswith("/js/"):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            return route.fulfill(path=path, content_type="text/javascript")
        route.fulfill(content_type="text/html", body="<main></main><aside></aside>")

    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.set_default_timeout(12000)
            page.route("**/*", handle)
            page.on("dialog", lambda dialog: dialog.accept())
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto("http://localhost/#/proyectado")
            page.evaluate("""async calc => {
                const {setActiveDataset} = await import('/js/services/active-dataset.js')
                const {rememberProjection} = await import('/js/services/agent.js')
                const {renderProjected} = await import('/js/modules/projected.js')
                const {renderArexChat} = await import('/js/modules/arex-chat.js')
                setActiveDataset({dataset_id:calc.source_id, filename:'test.xlsx', mapping:calc.mapping})
                rememberProjection(calc)
                renderProjected(document.querySelector('main'), 'test')
                renderArexChat(document.querySelector('aside'), 'test', 'projected-browser')
            }""", calc)
            table = page.locator('.projected-native-table-card table')
            table.wait_for()
            table.get_by_role("checkbox", name="Seleccionar artículo A-1").check()
            selected = "async () => (await import('/js/services/agent.js')).agentScope().view.selected"
            assert page.evaluate(selected) == ["A-1"]
            page.locator(".arex-native-launcher").click()
            page.locator("textarea").fill("Agrega Unidades dobles y muévela a la primera posición")
            page.locator(".arex-native-send").click()
            page.get_by_text("Confirmar cambios", exact=True).click()
            table.get_by_text("Unidades dobles", exact=True).wait_for()
            assert page.evaluate(selected) == []
            with page.expect_download() as download:
                page.get_by_text("Guardar transformación", exact=True).click()
            file = download.value.path().read_bytes()
            assert len(json.loads(file)["operaciones"]) == 2
            panel = page.locator(".projected-detail-actions")
            panel.locator("summary").click()
            panel.get_by_text("Deshacer último cambio").click()
            page.wait_for_function("() => document.querySelector('.projected-native-table-card th')?.textContent === 'Código'")
            panel.locator("summary").click()
            panel.locator("input[type=file]").set_input_files({
                "name": "saved.json", "mimeType": "application/json", "buffer": file,
            })
            panel.get_by_text("Confirmar cambios", exact=True).click()
            table.get_by_text("Unidades dobles", exact=True).wait_for()
            assert table.locator("th").first.inner_text() == "Unidades dobles"
            from io import BytesIO
            extra = BytesIO()
            _source().iloc[:1].assign(SKU="N-12").to_excel(extra, index=False)
            with page.expect_file_chooser() as choose:
                page.get_by_role("button", name="Cargar fuente adicional").click()
            choose.value.set_files({"name": "otro.xlsx", "mimeType": "application/octet-stream", "buffer": extra.getvalue()})
            page.get_by_text("Lista para incorporar con AREX", exact=False).wait_for()
            extra_id = page.evaluate("async () => (await import('/js/services/agent.js')).agentScope().view.lineal_id")
            assert extra_id and extra_id != key
            page.locator("textarea").fill("Agrega N-12 de Datos Lineal con compra de 45")
            page.locator(".arex-native-send").click()
            page.get_by_text("Confirmar cambios", exact=True).last.click()
            table.get_by_text("N-12", exact=True).first.wait_for()
            assert len(get_data_session(key, owner).dataframe) == 3
            assert not errors
            browser.close()
    finally:
        if extra_id:
            delete_data_session(extra_id, owner)
        delete_projected_result(calc["result_id"], owner)
        delete_data_session(key, owner)
