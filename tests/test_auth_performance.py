from __future__ import annotations

import ast
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from auth import login, metricas


class PruebasRendimientoAutenticacion(unittest.TestCase):
    def test_css_y_fondo_se_cachean_por_version_del_archivo(self):
        login._css_login_cacheado.cache_clear()
        with TemporaryDirectory() as carpeta:
            imagen = Path(carpeta) / "login.jpg"
            imagen.write_bytes(b"imagen de prueba")
            with (
                patch.object(login, "_RUTAS_IMAGEN_LOGIN", (imagen,)),
                patch.object(login.st, "get_option", return_value=False),
                patch.object(login.st, "markdown") as markdown,
            ):
                login._aplicar_estilos_login()
                login._aplicar_estilos_login()

            self.assertEqual(markdown.call_count, 2)
            self.assertEqual(login._css_login_cacheado.cache_info().misses, 1)
            self.assertEqual(login._css_login_cacheado.cache_info().hits, 1)
            self.assertIn("data:image/jpeg;base64,", markdown.call_args.args[0])
        login._css_login_cacheado.cache_clear()

    def test_fondo_usa_la_imagen_de_assets_aunque_haya_servicio_estatico(self):
        with TemporaryDirectory() as carpeta:
            imagen = Path(carpeta) / "login.jpg"
            imagen.write_bytes(b"imagen de assets")
            with (
                patch.object(login, "_RUTAS_IMAGEN_LOGIN", (imagen,)),
                patch.object(login.st, "get_option", return_value=True),
                patch.object(login.st, "markdown") as markdown,
            ):
                login._aplicar_estilos_login()

        css = markdown.call_args.args[0]
        self.assertIn("data:image/jpeg;base64,", css)
        self.assertNotIn("/app/static/login_hero.jpg", css)

    def test_metricas_cuentan_llamadas_y_tiempos_sin_almacenar_datos(self):
        estado = {}
        with (
            patch.object(metricas.st, "session_state", estado),
            patch.dict(os.environ, {"AREX_AUTH_METRICS": "0"}),
        ):
            resultado = metricas.medir_operacion(
                "supabase.prueba", lambda: "respuesta confidencial",
                llamada_supabase=True, remota=True,
            )
            metricas.registrar_rerun()
            metricas.registrar_duracion("pantalla_login", 0.01)

        resumen = estado["_auth_metricas"]
        self.assertEqual(resultado, "respuesta confidencial")
        self.assertEqual(resumen["reruns"], 1)
        self.assertEqual(resumen["llamadas_supabase"], 1)
        self.assertEqual(resumen["solicitudes_remotas"], 1)
        self.assertGreaterEqual(resumen["operaciones"]["supabase.prueba"]["duracion_ms_ultima"], 0)
        self.assertNotIn("respuesta confidencial", repr(resumen))

    def test_modulos_pesados_se_importan_despues_de_la_puerta_de_acceso(self):
        archivo = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        arbol = ast.parse(archivo.read_text(encoding="utf-8"))
        importaciones_superiores = [
            nodo for nodo in arbol.body if isinstance(nodo, (ast.Import, ast.ImportFrom))
        ]
        self.assertFalse(any(
            isinstance(nodo, ast.ImportFrom)
            and (nodo.module or "").startswith(("ui", "core.estado"))
            for nodo in importaciones_superiores
        ))
        funcion_main = next(
            nodo for nodo in arbol.body
            if isinstance(nodo, ast.FunctionDef) and nodo.name == "main"
        )
        self.assertTrue(any(
            isinstance(nodo, ast.ImportFrom) and (nodo.module or "").startswith("ui")
            for nodo in ast.walk(funcion_main)
        ))

    def test_login_no_consulta_usuario_ni_empresa_antes_de_enviar(self):
        from auth import session as auth_session
        from streamlit.testing.v1 import AppTest

        cliente = Mock()
        archivo = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        app = AppTest.from_file(str(archivo))
        with patch.object(auth_session, "obtener_cliente_supabase", return_value=cliente):
            app.run(timeout=20)

        self.assertFalse(app.exception)
        cliente.auth.get_user.assert_not_called()
        cliente.rpc.assert_not_called()
        cliente.table.assert_not_called()
        self.assertTrue(any(campo.label == "Correo electrónico" for campo in app.text_input))


if __name__ == "__main__":
    unittest.main()