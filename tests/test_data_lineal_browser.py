"""Datos Lineal en Chromium, FastAPI local y membresía simulada."""
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend import dataset_access
from backend.main import app
from backend.security import get_current_user
from backend.services import data_sessions as store


def test_excel_restore_replace_and_cleanup(monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(store, "_sessions", OrderedDict())
    monkeypatch.setattr(store, "MAX_USER_DATASETS", 2)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: {"id": "demo"})
    monkeypatch.setattr(dataset_access, "verify_projected_company", lambda *_: None)
    root = Path(__file__).resolve().parents[1] / "frontend/native"
    frame = pd.DataFrame({"SKU": ["A", "B"], "Stock": [3, 4]})
    other = store.create_data_session("demo", "otro.csv", frame, "company")
    book = BytesIO()
    frame.to_excel(book, index=False)
    block_delete = False
    previews = []
    lose_response = False

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            return route.abort()
        if url.path.startswith("/api/"):
            assert request.headers.get("x-arex-company") == "company"
            if url.path.endswith("/preview"):
                previews.append(request.url)
            if block_delete and request.method == "DELETE":
                return route.fulfill(status=503, json={"detail": "offline"})
            result = client.request(request.method, url.path, content=request.post_data_buffer,
                                    headers=request.headers)
            if lose_response and url.path.endswith("/preview"):
                assert result.status_code == 200
                return route.abort()
            return route.fulfill(status=result.status_code, body=result.content,
                                 content_type=result.headers.get("content-type"))
        if url.path.startswith("/js/"):
            file = (root / url.path.lstrip("/")).resolve()
            assert file.is_relative_to(root)
            return route.fulfill(path=file, content_type="text/javascript")
        return route.fulfill(body="<main></main>", content_type="text/html")

    def mount():
        page.evaluate("""async () => {
          const {setActiveCompanyId} = await import('/js/services/active-company.js')
          const {setDatasetOwner} = await import('/js/services/active-dataset.js')
          const {renderDataLineal} = await import('/js/modules/data-lineal.js')
          setDatasetOwner('demo')
          setActiveCompanyId('company')
          renderDataLineal(document.querySelector('main'), 'synthetic')
        }""")

    with TestClient(app) as client, playwright.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.route("**/*", handle)
        page.goto("http://localhost/#/datos-lineal")
        mount()
        for name in ["inicial.xlsx", "siguiente.xlsx"]:
            page.locator('input[type=file]').set_input_files({
                "name": name, "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "buffer": book.getvalue(),
            })
            before = len(previews)
            page.locator('[name="header-row"]').fill("1")
            assert len(previews) == before
            page.click("button[type=submit]")
            page.get_by_role("heading", name=name).wait_for()
            page.locator('select[name="sheet"]').dispatch_event("change")
            page.click("button[type=submit]")
            page.wait_for_function("() => !document.querySelector('button[type=submit]').disabled")
            assert len(previews) == before + 1
            assert len(store._sessions) == 2
            page.reload()
            mount()
            page.get_by_role("heading", name=name).wait_for()
            page.get_by_role("button", name="Limpiar sesión temporal", exact=True).wait_for()
        assert page.evaluate("""async () => {
          const {setActiveCompanyId} = await import('/js/services/active-company.js')
          const {setDatasetOwner, getActiveDataset} = await import('/js/services/active-dataset.js')
          const saved = getActiveDataset().dataset_id
          setActiveCompanyId('different')
          if (getActiveDataset()) return false
          setDatasetOwner('other-user')
          setActiveCompanyId('company')
          if (getActiveDataset()) return false
          setDatasetOwner('demo')
          setActiveCompanyId('company')
          return getActiveDataset()?.dataset_id === saved
        }""")
        page.get_by_text("Ver mis fuentes en memoria").click()
        page.on("dialog", lambda dialog: dialog.accept())
        page.get_by_role("button", name="Liberar", exact=True).click()
        page.get_by_text("Tienes 1 fuente", exact=False).wait_for()
        assert other not in store._sessions
        block_delete = True
        page.get_by_role("button", name="Limpiar sesión temporal", exact=True).click()
        page.get_by_text("No se pudo confirmar", exact=False).wait_for()
        assert len(store._sessions) == 1
        block_delete = False
        page.get_by_role("button", name="Limpiar sesión temporal", exact=True).click()
        page.get_by_text("Sin archivo cargado", exact=True).wait_for()
        assert not store._sessions
        lose_response = True
        page.locator('input[type=file]').set_input_files({
            "name": "lost.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "buffer": book.getvalue(),
        })
        page.click("button[type=submit]")
        page.get_by_role("alert").wait_for()
        page.get_by_text("Importación sin confirmar", exact=True).wait_for()
        assert len(store._sessions) == 1
        page.get_by_role("button", name="Limpiar sesión temporal", exact=True).click()
        page.get_by_text("El servidor confirmó", exact=False).wait_for()
        assert not store._sessions
        lose_response = False
        page.evaluate("""async () => {
          const {setActiveCompanyId} = await import('/js/services/active-company.js')
          const send = window.fetch
          window.fetch = async (...args) => {
            const response = await send(...args)
            if (response.url.endsWith('/preview')) setActiveCompanyId('different')
            return response
          }
        }""")
        page.locator('input[type=file]').set_input_files({
            "name": "switch.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "buffer": book.getvalue(),
        })
        with page.expect_response(lambda r: r.request.method == "DELETE") as cleanup:
            page.click("button[type=submit]")
        assert cleanup.value.json() == {"status": "deleted"}
        assert not store._sessions
        browser.close()
