from __future__ import annotations

import io
import sys
import types
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core import arex as core_arex, estado
from core.voz import (
    limpiar_texto_tts,
    normalizar_entrada_chat,
    partir_en_frases,
    streamlit_acepta_audio,
    validar_audio_wav,
)
from ui import arex as ui_arex, voz
from streamlit.testing.v1 import AppTest


def wav_de_prueba(segundos: float = 1.0) -> bytes:
    archivo = io.BytesIO()
    with wave.open(archivo, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\0\0" * int(16000 * segundos))
    return archivo.getvalue()


class PruebasVozArex(unittest.TestCase):
    def test_chat_input_pasa_audio_solo_si_streamlit_lo_admite(self):
        with (
            patch.object(ui_arex, "STREAMLIT_VOZ_DISPONIBLE", True),
            patch.object(ui_arex.st, "session_state", {"cfg_voz_mic": True}),
            patch.object(ui_arex.st, "chat_input", return_value=None) as chat_input,
        ):
            ui_arex._entrada_chat()
        self.assertIs(chat_input.call_args.kwargs["accept_audio"], True)
        self.assertEqual(chat_input.call_args.kwargs["audio_sample_rate"], 16000)
        self.assertEqual(chat_input.call_args.kwargs["max_upload_size"], 10)

        with (
            patch.object(ui_arex, "STREAMLIT_VOZ_DISPONIBLE", False),
            patch.object(ui_arex.st, "chat_input", return_value=None) as chat_input,
        ):
            ui_arex._entrada_chat()
        self.assertNotIn("accept_audio", chat_input.call_args.kwargs)

        with (
            patch.object(ui_arex, "STREAMLIT_VOZ_DISPONIBLE", True),
            patch.object(ui_arex.st, "session_state", {"cfg_voz_mic": False}),
            patch.object(ui_arex.st, "chat_input", return_value=None) as chat_input,
        ):
            ui_arex._entrada_chat()
        self.assertNotIn("accept_audio", chat_input.call_args.kwargs)

    def test_lectura_automatica_se_consume_una_sola_vez(self):
        sesion = {"cfg_voz_auto": True, "arex_tts_auto_pendiente": 4}
        with patch.object(ui_arex.st, "session_state", sesion):
            self.assertTrue(ui_arex._tomar_lectura_automatica(4))
            self.assertFalse(ui_arex._tomar_lectura_automatica(4))

    def test_respuesta_del_chat_entrega_auto_play_y_consume_pendiente(self):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "st.session_state['arex_abierto'] = True\n"
            "st.session_state.setdefault('arex_historial', [])\n"
            "st.session_state['cfg_voz_auto'] = True\n"
            "from ui.arex import _panel\n"
            "_panel()"
        )
        render_lector = Mock()
        with (
            patch.object(ui_arex, "_entrada_chat", side_effect=["pregunta nueva", None, None]),
            patch.object(ui_arex, "_bajar_al_final"),
            patch.object(ui_arex, "obtener_api_key", return_value="clave-simulada"),
            patch.object(ui_arex, "construir_contexto", return_value="contexto"),
            patch.object(ui_arex, "consultar_arex", return_value="respuesta nueva"),
            patch.object(ui_arex, "obtener_mapeo", return_value={}),
            patch.object(ui_arex, "render_lector", render_lector),
            patch.object(ui_arex, "limpiar_turno"),
        ):
            app.run(timeout=20)
            app.run(timeout=20)

        self.assertFalse(app.exception)
        self.assertIs(app.session_state["cfg_voz_auto"], True)
        self.assertNotIn("arex_tts_auto_pendiente", app.session_state)
        self.assertTrue(any(
            llamada.args[1] == "respuesta nueva" and llamada.kwargs.get("automatico") is True
            for llamada in render_lector.call_args_list
        ))

    def test_configuracion_de_voz_renderiza_con_componente_simulado(self):
        app = AppTest.from_string(
            "from ui.voz import render_configuracion\nrender_configuracion()"
        )
        with (
            patch.object(voz, "_componente", return_value=lambda **_kwargs: None),
            patch.object(voz, "streamlit_acepta_audio", return_value=False),
        ):
            app.run(timeout=20)
        self.assertFalse(app.exception)
        self.assertIn("Activar micrófono en el chat", [w.label for w in app.checkbox])
        self.assertIn("Leer respuestas automáticamente", [w.label for w in app.checkbox])
        self.assertIn("Leer mientras Arex responde (en tiempo real)", [w.label for w in app.checkbox])
        self.assertTrue(any("Actualiza Streamlit a ≥ 1.52" in w.value for w in app.warning))

    def test_audio_transcrito_se_envia_al_flujo_existente_de_arex(self):
        audio = SimpleNamespace(size=len(wav_de_prueba()), getvalue=wav_de_prueba)
        entrada = SimpleNamespace(text="", audio=audio)
        consultas = []

        def consultar(pregunta, contexto, historial):
            consultas.append((pregunta, contexto, historial))
            return "Respuesta simulada"

        app = AppTest.from_string(
            "import streamlit as st\n"
            "st.session_state['arex_abierto'] = True\n"
            "st.session_state.setdefault('arex_historial', [])\n"
            "st.session_state['cfg_voz_mic'] = True\n"
            "from ui.arex import _panel\n"
            "_panel()"
        )
        with (
            patch.object(ui_arex, "_entrada_chat", side_effect=[entrada, None]),
            patch.object(ui_arex, "_bajar_al_final"),
            patch.object(ui_arex, "obtener_api_key", return_value="clave-simulada"),
            patch.object(ui_arex, "transcribir_audio_arex", return_value="pregunta dictada"),
            patch.object(ui_arex, "construir_contexto", return_value="contexto simulado"),
            patch.object(ui_arex, "consultar_arex", side_effect=consultar),
            patch.object(ui_arex, "obtener_mapeo", return_value={}),
            patch.object(ui_arex, "render_lector"),
            patch.object(ui_arex, "limpiar_turno"),
        ):
            app.run(timeout=20)

        self.assertFalse(app.exception)
        self.assertEqual(len(consultas), 1)
        self.assertEqual(consultas[0][0], "pregunta dictada")
        self.assertEqual(app.session_state["arex_historial"][0]["content"], "🎤 pregunta dictada")

    def test_transcripcion_vacia_no_invoca_el_modelo_principal(self):
        audio = SimpleNamespace(size=len(wav_de_prueba()), getvalue=wav_de_prueba)
        entrada = SimpleNamespace(text="", audio=audio)
        consulta = Mock(return_value="No debería llamarse")
        app = AppTest.from_string(
            "import streamlit as st\n"
            "st.session_state['arex_abierto'] = True\n"
            "st.session_state.setdefault('arex_historial', [])\n"
            "st.session_state['cfg_voz_mic'] = True\n"
            "from ui.arex import _panel\n"
            "_panel()"
        )
        with (
            patch.object(ui_arex, "_entrada_chat", side_effect=[entrada, None]),
            patch.object(ui_arex, "_bajar_al_final"),
            patch.object(ui_arex, "obtener_api_key", return_value="clave-simulada"),
            patch.object(ui_arex, "transcribir_audio_arex", return_value=""),
            patch.object(ui_arex, "consultar_arex", consulta),
            patch.object(ui_arex, "render_lector"),
        ):
            app.run(timeout=20)

        consulta.assert_not_called()
        self.assertIn("No te escuché bien, ¿puedes repetirlo?", [
            mensaje["content"] for mensaje in app.session_state["arex_historial"]
        ])

    def test_audio_solo_se_habilita_desde_streamlit_152(self):
        self.assertFalse(streamlit_acepta_audio("1.51.0"))
        self.assertTrue(streamlit_acepta_audio("1.52.0"))
        self.assertTrue(streamlit_acepta_audio("1.67.0"))

    def test_acepta_entrada_textual_y_chat_input_value(self):
        self.assertEqual(normalizar_entrada_chat("  hola  "), ("hola", None))
        audio = SimpleNamespace(getvalue=lambda: b"wav")
        self.assertEqual(
            normalizar_entrada_chat(SimpleNamespace(text="", audio=audio)),
            ("", audio),
        )

    def test_el_texto_tiene_prioridad_si_chat_input_incluye_texto_y_audio(self):
        audio = SimpleNamespace(getvalue=lambda: b"no debe enviarse")
        self.assertEqual(
            normalizar_entrada_chat(SimpleNamespace(text="  consulta  ", audio=audio)),
            ("consulta", None),
        )

    def test_audio_wav_valida_duracion_y_rechaza_audio_vacio_o_corto(self):
        self.assertAlmostEqual(validar_audio_wav(wav_de_prueba(1.25)), 1.25, places=2)
        for audio in (b"", wav_de_prueba(0.1)):
            with self.subTest(tamano=len(audio)), self.assertRaises(ValueError):
                validar_audio_wav(audio)

    def test_audio_wav_rechaza_duracion_y_tamano_excesivos(self):
        with self.assertRaisesRegex(ValueError, "60 segundos"):
            validar_audio_wav(wav_de_prueba(61))
        with self.assertRaisesRegex(ValueError, "tamaño máximo"):
            validar_audio_wav(b"x" * (10 * 1024 * 1024 + 1))

    def test_limpia_markdown_emojis_urls_y_resume_tablas(self):
        texto = limpiar_texto_tts(
            "## 📊 **Ventas**: 25% en US$\n[reporte](https://ejemplo.test)\n\n"
            "| Mes | Total |\n| --- | ---: |\n| M1 | 25 |"
        )
        self.assertIn("Ventas", texto)
        self.assertIn("25 por ciento", texto)
        self.assertIn("dólares", texto)
        self.assertIn("Te muestro una tabla en pantalla", texto)
        self.assertNotIn("https://", texto)
        self.assertNotIn("**", texto)
        self.assertNotIn("📊", texto)
        self.assertIn("Primero. Segundo.", limpiar_texto_tts("- Primero\n- Segundo"))

    def test_partir_en_frases_no_supera_el_limite(self):
        frases = partir_en_frases("Una frase larga. " + "palabra " * 20, max_chars=40)
        self.assertTrue(frases)
        self.assertTrue(all(len(frase) <= 40 for frase in frases))

    def test_transcripcion_usa_part_wav_y_modelo_configurado_sin_llamada_real(self):
        llamadas = []

        class ModelosFalsos:
            def generate_content(self, **kwargs):
                llamadas.append(kwargs)
                return SimpleNamespace(text="  texto reconocido  ")

        class ClienteFalso:
            def __init__(self, **_kwargs):
                self.models = ModelosFalsos()

            def close(self):
                pass

        class PartFalsa:
            @staticmethod
            def from_bytes(**kwargs):
                return kwargs

        modulo_tipos = types.ModuleType("google.genai.types")
        modulo_tipos.Part = PartFalsa
        modulo_genai = types.ModuleType("google.genai")
        modulo_genai.Client = ClienteFalso
        modulo_genai.types = modulo_tipos
        modulo_google = types.ModuleType("google")
        modulo_google.genai = modulo_genai

        with (
            patch.object(core_arex, "obtener_api_key", return_value="clave-prueba"),
            patch.dict(sys.modules, {
                "google": modulo_google,
                "google.genai": modulo_genai,
                "google.genai.types": modulo_tipos,
            }),
        ):
            transcripcion = core_arex.transcribir_audio_arex(b"contenido-wav")

        self.assertEqual(transcripcion, "texto reconocido")
        self.assertEqual(llamadas[0]["model"], core_arex.MODELO_DEFAULT)
        self.assertEqual(llamadas[0]["contents"][1], {
            "data": b"contenido-wav", "mime_type": "audio/wav",
        })

    def test_preferencias_de_voz_se_incluyen_en_la_lista_blanca(self):
        preferencias_voz = {
            "cfg_voz_mic": True,
            "cfg_voz_tts": True,
            "cfg_voz_auto": False,
            "cfg_voz_stream": True,
            "cfg_voz_idioma": "es-MX",
            "cfg_voz_voz": "Voz local",
            "cfg_voz_nombre": "Español",
            "cfg_voz_velocidad": 1.1,
            "cfg_voz_tono": 1.0,
            "cfg_voz_volumen": 0.8,
        }
        with patch.object(estado.st, "session_state", preferencias_voz):
            guardadas = estado._construir_preferencias()

        for clave, valor in preferencias_voz.items():
            self.assertEqual(guardadas[clave], valor)


if __name__ == "__main__":
    unittest.main()