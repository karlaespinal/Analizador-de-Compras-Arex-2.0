from __future__ import annotations

import unittest
from pathlib import Path

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # Playwright es opcional para ejecutar la suite
    sync_playwright = None


DIRECTORIO = Path(__file__).resolve().parents[1] / "ui" / "voz_componente"


@unittest.skipIf(sync_playwright is None, "Playwright no está instalado")
class PruebasComponenteVozArex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        try:
            cls.navegador = cls.playwright.chromium.launch(headless=True)
        except Exception as exc:
            cls.playwright.stop()
            raise unittest.SkipTest(f"Chromium no está disponible: {exc}") from exc

        html = (DIRECTORIO / "index.html").read_text(encoding="utf-8")
        javascript = (DIRECTORIO / "app.js").read_text(encoding="utf-8")
        javascript = javascript.replace(
            "export default function (component) {",
            "window.arexVoiceRender = function (component) {",
            1,
        )
        cls.html = html
        cls.javascript = javascript

    @classmethod
    def tearDownClass(cls):
        cls.navegador.close()
        cls.playwright.stop()

    def setUp(self):
        self.pagina = self.navegador.new_page(viewport={"width": 390, "height": 700})
        self.pagina.set_default_timeout(4000)
        self.debug_logs = []
        self.pagina.on("console", lambda mensaje: self.debug_logs.append(mensaje.text) if mensaje.type == "debug" else None)
        self.pagina.set_content(self.html)
        self.pagina.evaluate("""
          window.__AREX_TTS_DEBUG__ = true;
          const voces = [
            {name: 'Voz Español México', lang: 'es-MX', voiceURI: 'es-mx', localService: true},
            {name: 'Voz Español Online', lang: 'es-US', voiceURI: 'es-us', localService: false},
            {name: 'English Voice', lang: 'en-US', voiceURI: 'en-us', localService: true}
          ];
          const listeners = new Map();
          const sintetizador = {
            voces, consultasVoces: 0, reproducidas: [], cancelaciones: 0, desbloqueos: 0, bloqueadas: 0, reanudaciones: 0, omitidas: 0, habilitado: false,
            getVoices() { this.consultasVoces += 1; return this.voces; },
            speak(utterance) {
              if (!utterance.text && utterance.volume === 0) {
                this.habilitado = true;
                this.desbloqueos += 1;
                return;
              }
              if (!this.habilitado) {
                this.bloqueadas += 1;
                setTimeout(() => utterance.onerror?.({error: 'not-allowed'}), 0);
                return;
              }
              this.reproducidas.push(utterance);
              if (this.omitidas > 0) this.omitidas -= 1;
              else setTimeout(() => utterance.onstart?.({}), 0);
            },
            cancel() { this.cancelaciones += 1; },
            resume() { this.reanudaciones += 1; return Promise.resolve(); },
            addEventListener(nombre, callback) {
              if (!listeners.has(nombre)) listeners.set(nombre, new Set());
              listeners.get(nombre).add(callback);
            },
            removeEventListener(nombre, callback) { listeners.get(nombre)?.delete(callback); },
            emitir(nombre) { for (const callback of listeners.get(nombre) || []) callback(); }
          };
          Object.defineProperty(window, 'speechSynthesis', {configurable: true, value: sintetizador});
          window.SpeechSynthesisUtterance = class {
            constructor(text) { this.text = text; }
          };
          try { Object.defineProperty(window, 'isSecureContext', {configurable: true, value: true}); } catch (_) {}
          Object.defineProperty(navigator, 'mediaDevices', {
            configurable: true,
            value: {
              enumerateDevices: async () => [{kind: 'audioinput', label: 'Micrófono de prueba'}],
              getUserMedia: async () => ({getTracks: () => [{stop() { window.micStopped = true; }}]})
            }
          });
        """)
        self.pagina.add_script_tag(content=self.javascript)

    def tearDown(self):
        self.pagina.close()

    def renderizar(self, modo: str, **datos):
        self.pagina.evaluate("window.arexCleanup?.()")
        carga = {
            "mode": modo,
            "idioma": "es-419",
            "uri": "",
            "nombre": "",
            "velocidad": 1.0,
            "tono": 1.0,
            "volumen": 1.0,
            "streamlit_version": "1.67.0",
            "streamlit_audio_supported": True,
            **datos,
        }
        self.pagina.evaluate("""data => {
          window.componentEvents = [];
          window.arexCleanup = window.arexVoiceRender({
            data,
            setStateValue: (key, value) => window.componentEvents.push({key, value}),
            parentElement: document.querySelector('.arex-voz')
          });
        }""", carga)

    def test_lectura_encadena_fragmentos_y_detener_cancela(self):
        self.renderizar("reader", chunks=["Primera frase.", "Segunda frase."], message_id="respuesta-1")
        self.pagina.locator("#escuchar").click()
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.assertTrue(self.pagina.evaluate("window.__arexUtterances.has(window.speechSynthesis.reproducidas[0])"))
        self.assertEqual(
            self.pagina.evaluate("window.speechSynthesis.reproducidas[0].text"),
            "Primera frase.",
        )
        self.assertEqual(
            self.pagina.evaluate("window.speechSynthesis.reproducidas[0].voice.voiceURI"),
            "es-mx",
        )
        self.pagina.evaluate("window.speechSynthesis.reproducidas[0].onend()")
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 2")
        self.assertFalse(self.pagina.evaluate("window.__arexUtterances.has(window.speechSynthesis.reproducidas[0])"))
        cancelaciones_antes_de_detener = self.pagina.evaluate("window.speechSynthesis.cancelaciones")
        self.pagina.locator("#detener").click()
        self.assertGreater(
            self.pagina.evaluate("window.speechSynthesis.cancelaciones"),
            cancelaciones_antes_de_detener,
        )

    def test_lectura_automatica_del_mismo_mensaje_solo_se_inicia_una_vez(self):
        datos = {"chunks": ["Respuesta automática."], "message_id": "una-sola-vez", "auto_play": True}
        self.renderizar("reader", chunks=datos["chunks"], message_id=datos["message_id"], auto_play=False)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar("reader", **datos)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.pagina.evaluate("window.arexCleanup?.()")
        self.pagina.evaluate("""data => { window.arexCleanup = window.arexVoiceRender({
          data,
          setStateValue: () => {},
          parentElement: document.querySelector('.arex-voz')
        }); }""", {"mode": "reader", "idioma": "es-419", "velocidad": 1, "tono": 1, "volumen": 1, **datos})
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 1)

    def test_autolectura_bloqueada_muestra_aviso_y_clic_manual_desbloquea(self):
        self.renderizar("reader", chunks=["Respuesta bloqueada."], message_id="bloqueada", auto_play=True)
        self.pagina.wait_for_function("document.querySelector('#estado-lectura').textContent.includes('Toca 🔊')")
        self.assertFalse(self.pagina.evaluate("window.__arexAutoLeidos?.has('bloqueada') || false"))
        self.assertTrue(self.pagina.evaluate("document.querySelector('#escuchar').classList.contains('arex-tts-manual-required')"))
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.bloqueadas"), 1)

        self.pagina.locator("#escuchar").click()
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.pagina.wait_for_function("window.__arexAutoLeidos.has('bloqueada')")
        self.assertTrue(self.pagina.evaluate("window.__arexTtsDesbloqueado"))
        self.assertTrue(self.pagina.evaluate("window.__arexAutoLeidos.has('bloqueada')"))
        registros = " ".join(self.debug_logs)
        self.assertIn("speak", registros)
        self.assertIn("resultado esperarVoces", registros)
        self.assertIn("voz elegida", registros)
        self.assertIn("onerror", registros)
        self.assertIn("not-allowed", registros)

    def test_autolectura_reintenta_una_vez_si_no_hay_onstart(self):
        self.renderizar("reader", chunks=["Respuesta reintentada."], message_id="sin-onstart", auto_play=False)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.pagina.evaluate("window.speechSynthesis.omitidas = 1")
        self.renderizar("reader", chunks=["Respuesta reintentada."], message_id="sin-onstart", auto_play=True)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 2", timeout=5000)
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas[0].text"), "Respuesta reintentada.")
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas[1].text"), "Respuesta reintentada.")
        self.assertTrue(self.pagina.evaluate("window.__arexAutoLeidos.has('sin-onstart')"))

    def test_re_render_con_auto_play_false_no_cancela_lectura_activa(self):
        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="rerender", auto_play=False)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="rerender", auto_play=True)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        cancelaciones_antes = self.pagina.evaluate("window.speechSynthesis.cancelaciones")

        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="rerender", auto_play=False)

        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.cancelaciones"), cancelaciones_antes)
        self.assertTrue(self.pagina.evaluate("window.__arexTtsLectores.get('rerender')?.activa"))
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 1)

    def test_cancel_epoch_cancela_lectura_activa(self):
        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="epoch", auto_play=False, cancel_epoch=0)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="epoch", auto_play=True, cancel_epoch=0)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        cancelaciones_antes = self.pagina.evaluate("window.speechSynthesis.cancelaciones")

        self.renderizar("reader", chunks=["Respuesta en curso."], message_id="epoch", auto_play=False, cancel_epoch=1)

        self.assertGreater(self.pagina.evaluate("window.speechSynthesis.cancelaciones"), cancelaciones_antes)
        self.assertFalse(self.pagina.evaluate("window.__arexTtsLectores.get('epoch')?.activa"))

    def test_desmontaje_real_cancela_lectura(self):
        self.renderizar("reader", chunks=["Respuesta desmontada."], message_id="desmontada", auto_play=False)
        self.pagina.locator("#escuchar").click()
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        cancelaciones_antes = self.pagina.evaluate("window.speechSynthesis.cancelaciones")

        self.pagina.evaluate("window.arexCleanup?.()")

        self.pagina.wait_for_function(f"window.speechSynthesis.cancelaciones > {cancelaciones_antes}")
        self.assertIsNone(self.pagina.evaluate("window.__arexTtsLectores.get('desmontada')"))

    def test_stream_agrega_chunks_y_el_rerun_final_no_corta_ni_repite(self):
        identificador = "stream-conversacion_4"
        self.renderizar("stream", message_id=identificador, chunks=[], done=False, auto_play=True)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar("stream", message_id=identificador, chunks=["Primera frase."], done=False, auto_play=True)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.renderizar(
            "stream", message_id=identificador,
            chunks=["Primera frase.", "Segunda frase."], done=False, auto_play=True,
        )
        cancelaciones = self.pagina.evaluate("window.speechSynthesis.cancelaciones")
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 1)

        self.pagina.evaluate("window.speechSynthesis.reproducidas[0].onend()")
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 2")
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas[1].text"), "Segunda frase.")

        self.renderizar(
            "reader", message_id=identificador,
            chunks=["Primera frase.", "Segunda frase."], done=True, auto_play=False,
        )
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.cancelaciones"), cancelaciones)
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 2)
        self.assertTrue(self.pagina.evaluate("window.__arexTtsLectores.get('stream-conversacion_4')?.activa"))

        self.pagina.evaluate("window.speechSynthesis.reproducidas[1].onend()")
        self.pagina.wait_for_function("document.querySelector('#estado-lectura').textContent === 'Lectura completada'")
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 2)
        self.assertTrue(self.pagina.evaluate("window.__arexAutoLeidos.has('stream-conversacion_4')"))

    def test_precarga_y_reutiliza_voz_con_metricas_de_inicio(self):
        identificador = "stream-metricas"
        self.renderizar("stream", message_id=identificador, chunks=[], done=False, auto_play=True)
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.consultasVoces"), 1)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar(
            "stream", message_id=identificador, chunks=["La primera respuesta útil."],
            done=False, auto_play=True,
            metricas={"primer_texto_ms": 18.5, "primer_segmento_ms": 24.0},
        )
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.pagina.wait_for_function("window.__arexTtsMetrics.get('stream-metricas')?.inicioEfectivoMs != null")

        metricas = self.pagina.evaluate("window.__arexTtsMetrics.get('stream-metricas')")
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.consultasVoces"), 1)
        self.assertEqual(metricas["primerTextoGeminiMs"], 18.5)
        self.assertEqual(metricas["primerFragmentoListoMs"], 24.0)
        self.assertGreaterEqual(metricas["tiempoPythonTextoAFragmentoMs"], 0)
        self.assertGreaterEqual(metricas["recibidoASolicitudSpeakMs"], 0)
        self.assertGreaterEqual(metricas["speakToOnstartMs"], 0)
        self.assertGreaterEqual(metricas["receivedToOnstartMs"], 0)
        self.assertGreaterEqual(metricas["firstTextToOnstartEstimateMs"], 0)

    def test_voiceschanged_tardio_actualiza_la_precarga_sin_esperar_el_timeout(self):
        self.pagina.evaluate("window.speechSynthesis.voces = []")
        self.renderizar("stream", message_id="voces-tardias", chunks=[], done=False, auto_play=True)
        self.pagina.evaluate("""
          setTimeout(() => {
            window.speechSynthesis.voces = [
              {name: 'Voz Español México', lang: 'es-MX', voiceURI: 'es-mx', localService: true}
            ];
            window.speechSynthesis.emitir('voiceschanged');
          }, 40);
        """)
        self.pagina.wait_for_function("window.__arexVozCache.seleccionadas.size === 1", timeout=700)
        self.assertEqual(self.pagina.evaluate("window.__arexVozCache.voces.length"), 1)
        self.assertIsNone(self.pagina.evaluate("window.__arexVozCache.temporizadorEspera"))

    def test_detener_stream_mientras_espera_impide_reanudarlo(self):
        identificador = "stream-detenido"
        self.renderizar("stream", message_id=identificador, chunks=["Primera."], done=False, auto_play=False)
        self.pagina.locator("#escuchar").click()
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.pagina.evaluate("window.speechSynthesis.reproducidas[0].onend()")
        self.pagina.wait_for_function("document.querySelector('#estado-lectura').textContent.includes('Esperando')")
        self.pagina.locator("#detener").click()
        self.renderizar("stream", message_id=identificador, chunks=["Primera.", "Segunda."], done=False)
        self.assertEqual(self.pagina.evaluate("window.speechSynthesis.reproducidas.length"), 1)
        self.assertTrue(self.pagina.evaluate("window.__arexTtsLectores.get('stream-detenido').cancelado"))

    def test_desmontar_panel_durante_stream_cancela_la_sintesis(self):
        identificador = "stream-desmontado"
        self.renderizar("stream", message_id=identificador, chunks=[], done=False, auto_play=True)
        self.pagina.evaluate("window.dispatchEvent(new Event('pointerdown'))")
        self.renderizar("stream", message_id=identificador, chunks=["Respuesta en curso."], done=False, auto_play=True)
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        cancelaciones = self.pagina.evaluate("window.speechSynthesis.cancelaciones")

        self.pagina.evaluate("window.arexCleanup?.(); document.querySelector('.arex-voz').remove()")

        self.pagina.wait_for_function(f"window.speechSynthesis.cancelaciones > {cancelaciones}")
        self.assertIsNone(self.pagina.evaluate("window.__arexTtsLectores.get('stream-desmontado')"))

    def test_selector_usa_voces_del_navegador_y_prueba_micrófono(self):
        self.renderizar("settings")
        opciones = self.pagina.locator("#voz-select option").all_text_contents()
        self.assertEqual(len(opciones), 2)
        self.assertIn("En el dispositivo", opciones[0])
        self.assertIn("En línea", opciones[1])

        self.pagina.locator("#voz-select").select_option("es-us")
        eventos = self.pagina.evaluate("window.componentEvents")
        self.assertEqual(eventos[-1]["value"]["uri"], "es-us")

        self.pagina.locator("#probar-voz").click()
        self.pagina.wait_for_function("window.speechSynthesis.reproducidas.length === 1")
        self.assertIn("Hola, soy Arex", self.pagina.evaluate("window.speechSynthesis.reproducidas[0].text"))

        self.pagina.locator("#probar-microfono").click()
        self.pagina.wait_for_function("document.querySelector('#resultado-microfono').textContent.includes('Micrófono detectado')")
        self.assertTrue(self.pagina.evaluate("window.micStopped"))


if __name__ == "__main__":
    unittest.main()