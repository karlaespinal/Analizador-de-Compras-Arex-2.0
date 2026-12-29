"""Chromium checks for the native AREX chat layout without per-message consent."""

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest


ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / "frontend" / "native"

HARNESS = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="/css/base/tokens.css"><link rel="stylesheet" href="/css/base/base.css">
<link rel="stylesheet" href="/css/modules/arex.css"></head><body>
<main id="chat-host"></main>
<script type="module">
import { renderArexChat } from '/js/modules/arex-chat.js'
import { bindAgent } from '/js/services/agent.js'
let projectContext = {
  projectName: 'Proyecto de prueba', projectRevision: 4, projectContextStatus: 'ready',
  projectSources: [{ source_id: 'source-test', logical_name: '01_Ventas' }],
  project: { project_id: 'project-test', revision: 4, source_ids: ['source-test'] },
  conversation_id: 'conversation-test',
}
window.changeContext = context => {
  projectContext = context
  window.dispatchEvent(new CustomEvent('arex:project-context'))
}
window.changeProject = name => window.changeContext({
  ...projectContext, projectName: name, projectRevision: projectContext.projectRevision + 1,
  project: { ...projectContext.project, project_id: name.replaceAll(' ', '-'), revision: projectContext.projectRevision + 1 },
})
window.addEventListener('arex:edit-project-sources', () => { window.sourceSelectionRequested = true })
bindAgent('consolidacion-datos', () => projectContext)
renderArexChat(document.querySelector('#chat-host'), 'test-token', 'test-user')
</script></body></html>"""


def test_native_chat_layout_without_request_consent(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    errors = []
    chat_requests = []

    def serve(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "arex.test":
            return route.abort()
        if url.path == "/tests/arex-chat-layout.html":
            return route.fulfill(content_type="text/html", body=HARNESS)
        if url.path == "/api/v1/arex/configuration":
            return route.fulfill(json={"configured": False})
        if url.path == "/api/v1/arex/chat/stream":
            chat_requests.append(json.loads(request.post_data or "{}"))
            long_answer = "Detalle validado.\n" * 80
            return route.fulfill(content_type="text/event-stream", body=(
                'data: {"text":"Respuesta simulada por streaming.\\n"}\n\n'
                "data: " + json.dumps({"text": long_answer}, ensure_ascii=False) + "\n\n"
                'data: {"done":true}\n\n'
            ))
        if url.path.startswith(("/js/", "/css/")):
            target = (NATIVE / url.path.lstrip("/")).resolve()
            if target.is_relative_to(NATIVE) and target.is_file() and target.suffix in (".js", ".css"):
                content_type = "text/javascript" if target.suffix == ".js" else "text/css"
                return route.fulfill(path=target, content_type=content_type)
        return route.abort()

    with playwright.sync_playwright() as engine:
        browser = engine.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, color_scheme="light")
        page.set_default_timeout(10000)
        page.route("**/*", serve)
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto("https://arex.test/tests/arex-chat-layout.html#/consolidacion-datos")
            page.get_by_role("button", name="Abrir chat de Arex").click()
            page.locator(".arex-native-panel").wait_for()
            assert page.get_by_text("Proyecto activo: Proyecto de prueba · revisión 4").is_visible()
            assert page.get_by_text("Fuentes incluidas: 01_Ventas").is_visible()
            page.get_by_role("button", name="Cambiar las fuentes seleccionadas del proyecto").click()
            assert page.evaluate("window.sourceSelectionRequested") is True

            evidence = tmp_path / "AREX_CHATBOX_ANTES.png"
            page.screenshot(path=evidence, full_page=True)

            assert not page.locator(".arex-project-external-consent").count()
            textarea = page.locator(".arex-native-entry textarea")
            assert textarea.is_visible()
            initial_height = textarea.evaluate("node => node.getBoundingClientRect().height")
            assert 48 <= initial_height <= 64, f"Altura inicial del editor: {initial_height}px"
            assert page.locator(".arex-native-voice-launch").is_visible()
            assert page.locator(".arex-native-voice").is_visible()
            assert page.locator(".arex-native-composer").evaluate(
                "node => getComputedStyle(node).flexDirection") == "column"


            for width in (320, 375, 480, 580):
                page.set_viewport_size({"width": width, "height": 640})
                panel = page.locator(".arex-native-panel")
                assert panel.is_visible()
                assert panel.evaluate("node => node.scrollWidth <= node.clientWidth + 1"), width
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), width
                assert textarea.is_visible(), width
                assert page.locator(".arex-native-send").is_visible(), width
                assert page.locator(".arex-native-voice-launch").evaluate(
                    "node => node.getBoundingClientRect().bottom <= document.querySelector('.arex-native-composer').getBoundingClientRect().top")

            page.set_viewport_size({"width": 375, "height": 360})
            assert textarea.is_visible()
            assert page.locator(".arex-native-header").is_visible()
            assert page.locator(".arex-native-panel").evaluate(
                "node => node.getBoundingClientRect().bottom <= innerHeight")

            page.set_viewport_size({"width": 390, "height": 844})
            zoom_session = page.context.new_cdp_session(page)
            for zoom in ("80%", "100%", "125%", "150%"):
                scale = int(zoom.removesuffix("%")) / 100
                zoom_session.send("Emulation.setDeviceMetricsOverride", {
                    "width": round(390 / scale), "height": round(844 / scale),
                    "deviceScaleFactor": scale, "mobile": False,
                })
                assert textarea.is_visible(), zoom
                assert page.locator(".arex-native-send").is_visible(), zoom
                assert page.locator(".arex-native-panel").evaluate("""node => {
                  const rect = node.getBoundingClientRect()
                  return node.scrollWidth <= node.clientWidth + 1 && rect.left >= -1 && rect.right <= innerWidth + 1
                }"""), zoom
            zoom_session.send("Emulation.clearDeviceMetricsOverride")

            textarea.fill("Primera línea\nSegunda línea\nTercera línea\nCuarta línea\nQuinta línea")
            assert page.locator(".arex-native-entry textarea").evaluate(
                "node => node.getBoundingClientRect().height") > initial_height
            assert page.locator(".arex-native-entry textarea").evaluate(
                "node => node.getBoundingClientRect().height") <= 120
            textarea.fill("\n".join(f"Línea {line}" for line in range(20)))
            textarea_scroll = textarea.evaluate("""node => ({
              height: node.getBoundingClientRect().height,
              scrollHeight: node.scrollHeight,
              clientHeight: node.clientHeight,
              overflowY: getComputedStyle(node).overflowY
            })""")
            assert textarea_scroll["height"] <= 120
            assert textarea_scroll["scrollHeight"] > textarea_scroll["clientHeight"]
            assert textarea_scroll["overflowY"] == "auto"
            page.locator(".arex-native-send").click()
            page.get_by_text("Respuesta simulada por streaming.").wait_for()
            page.wait_for_function("document.querySelector('.arex-native-entry textarea')?.value === ''")
            assert len(chat_requests) == 1
            assert "allow_external_metadata" not in chat_requests[0]
            assert page.locator(".arex-native-messages").evaluate(
                "node => node.scrollHeight > node.clientHeight")
            pinned = page.evaluate("""() => {
              const header = document.querySelector('.arex-native-header').getBoundingClientRect().top
              const input = document.querySelector('.arex-native-composer').getBoundingClientRect().top
              const messages = document.querySelector('.arex-native-messages')
              messages.scrollTop = 0
              messages.scrollTop = messages.scrollHeight
              return [header, input, document.querySelector('.arex-native-header').getBoundingClientRect().top,
                document.querySelector('.arex-native-composer').getBoundingClientRect().top, messages.scrollTop]
            }""")
            assert pinned[0] == pinned[2] and pinned[1] == pinned[3] and pinned[4] > 0

            textarea.fill("Solicitud siguiente sin autorización heredada")
            page.locator(".arex-native-send").click()
            page.wait_for_function("document.querySelectorAll('.arex-native-message--user').length === 2")
            page.locator(".arex-native-messages").get_by_text("Detalle validado.").last.wait_for()
            assert len(chat_requests) == 2
            assert "allow_external_metadata" not in chat_requests[1]
            page.evaluate("window.changeProject('Proyecto alternativo')")
            assert page.locator(".arex-native-scope select option[value=active]").text_content() == "Proyecto alternativo"
            assert not page.get_by_text("Respuesta simulada por streaming.").count()
            page.evaluate("""window.changeContext({
              projectName: 'Proyecto alternativo', projectRevision: 8, projectContextStatus: 'ready',
              projectSources: [{ source_id: 'sales-alt', logical_name: 'Ventas_Q4' }],
              project: { project_id: 'project-alt', revision: 8, source_ids: ['sales-alt'] },
              conversation_id: 'conversation-alt',
            })""")
            assert page.get_by_text("Fuentes incluidas: Ventas_Q4").is_visible()
            textarea = page.locator(".arex-native-entry textarea")
            textarea.fill("Consulta con el contexto actualizado")
            page.locator(".arex-native-send").click()
            page.wait_for_function("document.querySelectorAll('.arex-native-message--user').length === 1")
            page.locator(".arex-native-messages").get_by_text("Respuesta simulada por streaming.").wait_for()
            assert chat_requests[-1]["project"]["project_id"] == "project-alt"
            assert chat_requests[-1]["project"]["source_ids"] == ["sales-alt"]

            request_count = len(chat_requests)
            page.evaluate("""window.changeContext({
              projectName: 'Proyecto alternativo', projectRevision: 8, projectContextStatus: 'empty',
              projectSources: [], project: { project_id: 'project-alt', revision: 8, source_ids: [] },
              conversation_id: 'conversation-alt',
            })""")
            textarea = page.locator(".arex-native-entry textarea")
            textarea.fill("No debe enviarse sin fuentes")
            page.locator(".arex-native-send").click()
            page.get_by_text("No hay fuentes incluidas en el contexto.").wait_for()
            assert len(chat_requests) == request_count

            page.evaluate("""window.changeContext({
              projectName: 'Proyecto alternativo', projectRevision: 9, projectContextStatus: 'stale',
              projectSources: [], project: null, conversation_id: 'conversation-alt',
            })""")
            textarea = page.locator(".arex-native-entry textarea")
            textarea.fill("No debe enviarse con contexto desactualizado")
            page.locator(".arex-native-send").click()
            page.get_by_text("El proyecto o la selección de fuentes cambió.").wait_for()
            assert len(chat_requests) == request_count

            light_surface = page.locator(".arex-native-panel").evaluate("node => getComputedStyle(node).backgroundColor")
            page.screenshot(path=tmp_path / "AREX_CHATBOX_DESPUES.png", full_page=True)
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            dark_surface = page.locator(".arex-native-panel").evaluate("node => getComputedStyle(node).backgroundColor")
            assert dark_surface != light_surface
            page.get_by_role("button", name="Minimizar chat").click()
            assert not page.locator(".arex-native-panel").count()
            page.get_by_role("button", name="Abrir chat de Arex").click()
            assert page.locator(".arex-native-entry textarea").is_visible()
            assert not errors, errors
        finally:
            browser.close()