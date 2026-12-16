from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

from core.voz import SegmentadorTTS, limpiar_texto_tts, partir_en_frases
from core import arex as core_arex
from ui import voz as ui_voz
from ui import arex as ui_arex


class PruebasSegmentadorTTS(unittest.TestCase):
    def segmentar(self, texto: str, tamano_fragmento: int = 1, **opciones) -> list[str]:
        segmentador = SegmentadorTTS(**opciones)
        frases: list[str] = []
        for inicio in range(0, len(texto), tamano_fragmento):
            frases.extend(segmentador.alimentar(texto[inicio:inicio + tamano_fragmento]))
        frases.extend(segmentador.finalizar())
        return frases

    def test_fragmentos_de_un_caracter_equivalen_a_la_lectura_completa(self):
        texto = (
            "### Resumen\n- Ventas de US$ 1.234,56 subieron 3.5%.\n"
            "El Dr. Pérez revisó los datos. Luego confirmó el resultado.\n"
            "| Mes | Total |\n|---|---|\n| M.1 | 12 |\n"
            "```python\nprint('no leer')\n```\nFin del análisis."
        )
        obtenido = self.segmentar(texto)
        esperado = partir_en_frases(limpiar_texto_tts(texto))
        self.assertEqual(obtenido, esperado)

    def test_decimales_abreviaturas_y_puntos_suspensivos_no_cortan_mal(self):
        frases = self.segmentar("El Dr. Ruiz midió 3.5 unidades... luego comparó. Fin")
        self.assertEqual(frases, ["El Dr. Ruiz midió 3.5 unidades... luego comparó.", "Fin"])

    def test_tabla_y_codigo_incompletos_se_resumen_una_vez(self):
        texto = "|A|B|\n|---|---|\n|1|2|\n```py\nprint(1)\n```\nFin."
        frases = self.segmentar(texto)
        unido = " ".join(frases)
        self.assertEqual(unido.count("Te muestro una tabla en pantalla."), 1)
        self.assertEqual(unido.count("Hay código en pantalla."), 1)
        self.assertNotIn("print", unido)

    def test_limite_total_avisa_una_vez_y_no_supera_el_maximo(self):
        frases = self.segmentar("Palabra larga. " * 30, max_chars=80)
        unido = " ".join(frases)
        self.assertLessEqual(len(unido), 80)
        self.assertEqual(unido.count("Hay más texto en pantalla."), 1)

    def test_frase_corta_sin_puntuacion_se_emite_al_finalizar(self):
        segmentador = SegmentadorTTS()
        self.assertEqual(segmentador.alimentar("Respuesta breve"), [])
        self.assertEqual(segmentador.finalizar(), ["Respuesta breve"])
        self.assertEqual(segmentador.finalizar(), [])

    def test_emite_frase_completa_sin_esperar_el_fin_de_la_linea(self):
        segmentador = SegmentadorTTS()
        self.assertEqual(segmentador.alimentar("Respuesta inmediata. "), ["Respuesta inmediata."])
        self.assertEqual(segmentador.alimentar("La siguiente"), [])
        self.assertEqual(segmentador.finalizar(), ["La siguiente"])

    def test_libera_antes_en_una_pausa_natural(self):
        segmentador = SegmentadorTTS(min_palabras_stream=12, min_palabras_coma=5)
        self.assertEqual(
            segmentador.alimentar("Las ventas crecieron de forma sostenida durante este trimestre, y los "),
            ["Las ventas crecieron de forma sostenida durante este trimestre,"],
        )

    def test_libera_en_limite_de_palabra_sin_puntuacion(self):
        segmentador = SegmentadorTTS(min_palabras_stream=8, min_palabras_coma=5)
        texto = "Los datos recientes muestran que las ventas netas crecieron de forma estable "
        self.assertEqual(
            segmentador.alimentar(texto),
            ["Los datos recientes muestran que las ventas netas"],
        )
        self.assertEqual(segmentador.finalizar(), ["crecieron de forma estable"])

    def test_no_corta_en_decimales_con_coma(self):
        segmentador = SegmentadorTTS(min_palabras_stream=12, min_palabras_coma=4)
        self.assertEqual(
            segmentador.alimentar("El índice aumentó hasta 1.234,56 durante el período "),
            [],
        )

    def test_no_libera_estructura_markdown_incompleta(self):
        segmentador = SegmentadorTTS(min_palabras_stream=5, min_palabras_coma=3)
        self.assertEqual(segmentador.alimentar("```python\nprint('una frase larga sin terminar todavía "), [])
        self.assertEqual(segmentador.alimentar("\n```\n"), ["Hay código en pantalla."])


class PruebasGeminiEnStreaming(unittest.TestCase):
    @staticmethod
    def chunk(texto: str):
        return SimpleNamespace(text=texto, candidates=[])

    def consultar_con_cliente(self, cliente):
        parche_api = patch.object(core_arex, "obtener_api_key", return_value="clave-prueba")
        parche_cliente = patch("google.genai.Client", return_value=cliente)
        return parche_api, parche_cliente

    def test_entrega_fragmentos_en_orden_y_cierra_cliente(self):
        cliente = Mock()
        cliente.models.generate_content_stream.return_value = iter([
            self.chunk("Primera frase. "), self.chunk("Segunda frase."),
        ])
        api, sdk = self.consultar_con_cliente(cliente)
        with api, sdk:
            self.assertEqual(list(core_arex.consultar_arex_stream("hola", "contexto", [])), [
                "Primera frase. ", "Segunda frase.",
            ])
        cliente.close.assert_called_once()
        self.assertIn("tools", cliente.models.generate_content_stream.call_args.kwargs["config"])

    def test_texto_previo_a_herramienta_se_conserva_en_la_respuesta(self):
        llamada = SimpleNamespace(text=None, function_call=SimpleNamespace(name="analizar_datos"))
        chunk_con_texto_previo = SimpleNamespace(
            text="Voy a revisar los datos. ",
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[llamada]))],
        )
        cliente = Mock()
        cliente.models.generate_content_stream.return_value = iter([
            chunk_con_texto_previo, self.chunk("El resultado es 12."),
        ])
        api, sdk = self.consultar_con_cliente(cliente)
        with api, sdk:
            respuesta = "".join(core_arex.consultar_arex_stream("analiza", "contexto", []))
        self.assertEqual(respuesta, "Voy a revisar los datos. El resultado es 12.")
        cliente.close.assert_called_once()

    def test_reintenta_sin_herramientas_solo_si_no_emitio_texto(self):
        cliente = Mock()
        cliente.models.generate_content_stream.side_effect = [
            RuntimeError("fallo inicial"), iter([self.chunk("Respuesta recuperada.")]),
        ]
        api, sdk = self.consultar_con_cliente(cliente)
        with api, sdk:
            self.assertEqual(list(core_arex.consultar_arex_stream("hola", "contexto", [])), [
                "Respuesta recuperada.",
            ])
        self.assertEqual(cliente.models.generate_content_stream.call_count, 2)
        self.assertNotIn("tools", cliente.models.generate_content_stream.call_args.kwargs["config"])
        cliente.close.assert_called_once()

    def test_error_despues_de_emitir_no_reintenta_y_cierra_cliente(self):
        cliente = Mock()

        def fragmentos_con_error():
            yield self.chunk("Respuesta parcial. ")
            raise RuntimeError("fallo de red")

        cliente.models.generate_content_stream.return_value = fragmentos_con_error()
        api, sdk = self.consultar_con_cliente(cliente)
        with api, sdk:
            generador = core_arex.consultar_arex_stream("hola", "contexto", [])
            self.assertEqual(next(generador), "Respuesta parcial. ")
            with self.assertRaisesRegex(RuntimeError, "no se reintentó"):
                next(generador)
        self.assertEqual(cliente.models.generate_content_stream.call_count, 1)
        cliente.close.assert_called_once()


class PruebasLectorStreaming(unittest.TestCase):
    @staticmethod
    def placeholder():
        class Place:
            vaciados = 0

            def empty(self):
                self.vaciados += 1
                return None

            @contextmanager
            def container(self):
                yield

        return Place()

    def test_renderiza_modo_stream_solo_con_autolectura_y_tts_activos(self):
        componente = Mock()
        contexto_st = SimpleNamespace(session_state={
            "cfg_voz_tts": True, "cfg_voz_auto": True, "cfg_voz_stream": True,
        })
        placeholder = self.placeholder()
        with (
            patch.object(ui_voz, "st", contexto_st),
            patch.object(ui_voz, "_componente", return_value=componente),
        ):
            ui_voz.render_lector_stream(placeholder, "conv_2", ["Hola."], False)
        datos = componente.call_args.kwargs["data"]
        self.assertEqual(datos["mode"], "stream")
        self.assertEqual(datos["chunks"], ["Hola."])
        self.assertFalse(datos["done"])
        self.assertTrue(datos["auto_play"])
        self.assertEqual(placeholder.vaciados, 0)

    def test_modo_stream_no_se_monta_si_autolectura_o_tts_estan_apagados(self):
        for tts, automatico, streaming in ((False, True, True), (True, False, True), (True, True, False)):
            with self.subTest(tts=tts, automatico=automatico, streaming=streaming):
                componente = Mock()
                contexto_st = SimpleNamespace(session_state={
                    "cfg_voz_tts": tts, "cfg_voz_auto": automatico, "cfg_voz_stream": streaming,
                })
                with (
                    patch.object(ui_voz, "st", contexto_st),
                    patch.object(ui_voz, "_componente", return_value=componente),
                ):
                    ui_voz.render_lector_stream(self.placeholder(), "conv_1", ["Hola."], False)
                componente.assert_not_called()

    def test_chat_actualiza_texto_mientras_stream_y_no_programa_lectura_duplicada(self):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "st.session_state['arex_abierto'] = True\n"
            "st.session_state.setdefault('arex_historial', [])\n"
            "st.session_state.update({'cfg_voz_tts': True, 'cfg_voz_auto': True, 'cfg_voz_stream': True})\n"
            "st.session_state['arex_cambios_turno'] = ['cambio de datos']\n"
            "from ui.arex import _panel\n"
            "_panel()\n"
        )
        stream_render = Mock()
        reader_render = Mock()
        fragmentos = iter(["Primera frase. ", "Segunda frase."])
        with (
            patch.object(ui_arex, "_entrada_chat", side_effect=["consulta nueva", None, None]),
            patch.object(ui_arex, "_bajar_al_final"),
            patch.object(ui_arex, "obtener_api_key", return_value="clave-simulada"),
            patch.object(ui_arex, "construir_contexto", return_value="contexto"),
            patch.object(ui_arex, "consultar_arex_stream", return_value=fragmentos),
            patch.object(ui_arex, "obtener_mapeo", return_value={}),
            patch.object(ui_arex, "render_lector", reader_render),
            patch.object(ui_arex, "render_lector_stream", stream_render),
            patch.object(ui_arex, "limpiar_turno"),
        ):
            app.run(timeout=20)
            app.run(timeout=20)

        self.assertFalse(app.exception)
        respuesta = app.session_state["arex_historial"][-1]["content"]
        self.assertIn("Primera frase. Segunda frase.", respuesta)
        self.assertIn("Cambios aplicados", respuesta)
        self.assertNotIn("arex_tts_auto_pendiente", app.session_state)
        self.assertEqual(stream_render.call_args.kwargs["terminado"], True)
        frases_stream = stream_render.call_args.args[2]
        self.assertNotIn("cambio de datos", " ".join(frases_stream))
        self.assertTrue(all(call.kwargs.get("automatico") is False for call in reader_render.call_args_list))

    def test_respuesta_corta_registra_el_primer_segmento_al_finalizar(self):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "st.session_state['arex_abierto'] = True\n"
            "st.session_state.setdefault('arex_historial', [])\n"
            "st.session_state.update({'cfg_voz_tts': True, 'cfg_voz_auto': True, 'cfg_voz_stream': True})\n"
            "from ui.arex import _panel\n"
            "_panel()\n"
        )
        stream_render = Mock()
        with (
            patch.object(ui_arex, "_entrada_chat", side_effect=["consulta corta", None, None]),
            patch.object(ui_arex, "_bajar_al_final"),
            patch.object(ui_arex, "obtener_api_key", return_value="clave-simulada"),
            patch.object(ui_arex, "construir_contexto", return_value="contexto"),
            patch.object(ui_arex, "consultar_arex_stream", return_value=iter(["Respuesta breve"])),
            patch.object(ui_arex, "obtener_mapeo", return_value={}),
            patch.object(ui_arex, "render_lector", Mock()),
            patch.object(ui_arex, "render_lector_stream", stream_render),
            patch.object(ui_arex, "limpiar_turno"),
        ):
            app.run(timeout=20)
            app.run(timeout=20)

        self.assertFalse(app.exception)
        metricas = stream_render.call_args.kwargs["metricas"]
        self.assertIn("primer_texto_ms", metricas)
        self.assertIn("primer_segmento_ms", metricas)
        self.assertEqual(stream_render.call_args.args[2], ["Respuesta breve"])


if __name__ == "__main__":
    unittest.main()