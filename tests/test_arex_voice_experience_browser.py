"""Pruebas de navegador para la experiencia de voz nativa de Arex."""
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest


def test_voice_experience_can_minimize_restore_and_return_to_chat():
    playwright = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[1] / "frontend" / "native"

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path.startswith("/js/"):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript")
        elif url.path.startswith("/api/"):
            route.fulfill(status=503, content_type="application/json", body='{"detail":"No configurado"}')
        else:
            route.fulfill(content_type="text/html", body='<meta name="viewport" content="width=device-width, initial-scale=1"><main></main>')

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(4000)
        page.route("**/*", handle)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/")
        page.add_style_tag(content=(root / "css" / "modules" / "arex.css").read_text(encoding="utf-8"))
        page.evaluate("""async () => {
          Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {
            getUserMedia: async () => ({getTracks: () => [{stop() {}}]})
          }});
          window.MediaRecorder = class {
            constructor(stream) { this.stream = stream; this.mimeType = 'audio/webm'; this.state = 'inactive'; }
            static isTypeSupported() { return true; }
            start() { this.state = 'recording'; }
            stop() { this.state = 'inactive'; }
          };
          window.AudioContext = class {
            createMediaStreamSource() { return {connect() {}}; }
            createAnalyser() { return {fftSize: 32, getFloatTimeDomainData(samples) { samples.fill(0); }}; }
            resume() { return Promise.resolve(); }
            close() { return Promise.resolve(); }
          };
          const {renderArexChat} = await import('/js/modules/arex-chat.js');
          renderArexChat(document.querySelector('main'), 'test-token', 'voice-browser');
        }""")

        page.locator(".arex-native-launcher").click()
        page.get_by_role("button", name="Escuchar conversación").click()
        voice_window = page.locator(".arex-voice-window")
        voice_window.wait_for()
        page.get_by_text("Te estoy escuchando…", exact=True).wait_for()
        before_drag = voice_window.bounding_box()
        header = page.locator(".arex-voice-header").bounding_box()
        page.mouse.move(header["x"] + 45, header["y"] + 20)
        page.mouse.down()
        page.mouse.move(header["x"] + 105, header["y"] + 70, steps=4)
        page.mouse.up()
        after_drag = voice_window.bounding_box()
        assert after_drag["x"] > before_drag["x"] + 30
        assert after_drag["y"] > before_drag["y"] + 30
        page.set_viewport_size({"width": 390, "height": 844})
        page.evaluate("window.dispatchEvent(new Event('resize'))")
        voice_window.wait_for(state="visible")
        after_resize = voice_window.bounding_box()
        assert after_resize["x"] >= 0 and after_resize["y"] >= 0
        assert after_resize["x"] + after_resize["width"] <= 390, page.evaluate("window.innerWidth")
        assert after_resize["y"] + after_resize["height"] <= 844

        page.get_by_role("button", name="Minimizar experiencia de voz").click()
        page.get_by_role("button", name="Restaurar experiencia de voz").wait_for()
        page.get_by_role("button", name="Restaurar experiencia de voz").click()
        page.get_by_role("region", name="Experiencia de voz de Arex").wait_for()

        page.get_by_role("button", name="Volver al ChatBox").click()
        banner = page.locator(".arex-native-voice-banner-status")
        banner.wait_for()
        assert "Conversación de voz activa" in banner.inner_text()
        assert page.locator(".arex-native-panel").is_visible()
        assert page.get_by_role("button", name="El micrófono del modo de voz está activo").is_disabled()
        assert page.locator(".arex-voice-experience").count() == 0
        assert not errors
        browser.close()


def test_voice_activity_transcribes_sends_context_and_listens_again():
    playwright = pytest.importorskip("playwright.sync_api")
    root = Path(__file__).resolve().parents[1] / "frontend" / "native"
    transcriptions = []
    requests = []

    def handle(route):
        request = route.request
        url = urlsplit(request.url)
        if url.hostname != "localhost":
            route.abort()
        elif url.path.startswith("/js/"):
            path = (root / url.path.lstrip("/")).resolve()
            assert path.is_relative_to(root)
            route.fulfill(path=path, content_type="text/javascript")
        elif url.path == "/api/v1/arex/voice/transcribe":
            transcriptions.append(request.post_data)
            route.fulfill(content_type="application/json", body=json.dumps({"transcript": f"Pregunta {len(transcriptions)}"}))
        elif url.path == "/api/v1/arex/chat/stream":
            requests.append(json.loads(request.post_data))
            response = f'data: {{"text":"Respuesta {len(requests)}"}}\n\ndata: {{"done":true}}\n\n'
            route.fulfill(content_type="text/event-stream", body=response)
        elif url.path.startswith("/api/"):
            route.fulfill(status=503, content_type="application/json", body='{"detail":"No configurado"}')
        else:
            route.fulfill(content_type="text/html", body='<meta name="viewport" content="width=device-width, initial-scale=1"><main></main>')

    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(5000)
        page.route("**/*", handle)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://localhost/")
        page.add_style_tag(content=(root / "css" / "modules" / "arex.css").read_text(encoding="utf-8"))
        page.evaluate("""async () => {
          window.__voiceSignal = 0;
          window.__voiceTrackStopped = false;
          Object.defineProperty(navigator, 'mediaDevices', {configurable: true, value: {
            getUserMedia: async () => ({getTracks: () => [{stop() { window.__voiceTrackStopped = true; }}]})
          }});
          window.MediaRecorder = class {
            constructor(stream, options = {}) { this.stream = stream; this.mimeType = options.mimeType || 'audio/webm'; this.state = 'inactive'; }
            static isTypeSupported() { return true; }
            start() { this.state = 'recording'; }
            stop() {
              if (this.state === 'inactive') return;
              this.state = 'inactive';
              this.ondataavailable?.({data: new Blob(['audio'], {type: this.mimeType})});
              setTimeout(() => this.onstop?.(), 0);
            }
          };
          window.AudioContext = class {
            createMediaStreamSource() { return {connect() {}}; }
            createAnalyser() { return {fftSize: 32, getFloatTimeDomainData(samples) { samples.fill(window.__voiceSignal); }}; }
            resume() { return Promise.resolve(); }
            close() { return Promise.resolve(); }
          };
          const synthesizer = {
            speaking: false, pending: false, cancelCount: 0,
            cancel() { this.cancelCount += 1; this.speaking = false; this.pending = false; },
            speak(utterance) {
              this.speaking = true;
              setTimeout(() => {
                utterance.onstart?.({});
                const duration = utterance.text.includes('Respuesta 1') ? 1800 : 120;
                setTimeout(() => { this.speaking = false; utterance.onend?.({}); }, duration);
              }, 0);
            }
          };
          Object.defineProperty(window, 'speechSynthesis', {configurable: true, value: synthesizer});
          window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
          const {renderArexChat} = await import('/js/modules/arex-chat.js');
          renderArexChat(document.querySelector('main'), 'test-token', 'voice-flow');
        }""")

        page.locator(".arex-native-launcher").click()
        page.get_by_role("button", name="Escuchar conversación").click()
        page.get_by_text("Te estoy escuchando…", exact=True).wait_for()

        for index, expected in enumerate(("Pregunta 1", "Pregunta 2"), start=1):
            page.evaluate("window.__voiceSignal = 0.12")
            page.wait_for_timeout(420)
            page.evaluate("window.__voiceSignal = 0")
            page.get_by_text(f"AREX · Respuesta {index}").wait_for()
            if index == 1:
                page.get_by_text("AREX está respondiendo…", exact=True).wait_for()
                cancellations = page.evaluate("window.speechSynthesis.cancelCount")
                page.evaluate("window.__voiceSignal = 0.12")
                page.wait_for_timeout(420)
                page.evaluate("window.__voiceSignal = 0")
                page.get_by_text("Te estoy escuchando…", exact=True).wait_for()
                assert page.evaluate("window.speechSynthesis.cancelCount") > cancellations
            else:
                page.get_by_text("Te estoy escuchando…", exact=True).wait_for()
            page.get_by_text(f"TÚ · {expected}").wait_for()

        assert len(transcriptions) == 2
        assert len(requests) == 2
        assert requests[1]["message"] == "Pregunta 2"
        assert {item["content"] for item in requests[1]["history"]} >= {"Pregunta 1", "Respuesta 1"}
        assert page.locator(".arex-voice-orb--listening").count() == 1
        assert not errors
        page.get_by_role("button", name="Finalizar conversación de voz").click()
        page.wait_for_function("window.__voiceTrackStopped")
        assert page.locator(".arex-voice-experience").count() == 0
        browser.close()