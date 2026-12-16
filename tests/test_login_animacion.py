from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from auth import login
from auth import session as auth_session
from streamlit.testing.v1 import AppTest


class ContenedorFalso:
    def __init__(self):
        self.contenido = None

    def markdown(self, contenido, **_kwargs):
        self.contenido = contenido

    def empty(self):
        self.contenido = None


class PruebasAnimacionLogin(unittest.TestCase):
    def test_animacion_incluye_estilo_seguro_y_transicion_de_salida(self):
        contenedor = ContenedorFalso()

        login.mostrar_animacion_acceso("Validando <acceso>", contenedor, salida=True)

        self.assertIn("AREX", contenedor.contenido)
        self.assertIn("Validando &lt;acceso&gt;", contenedor.contenido)
        self.assertIn("arex-auth-loading--exit", contenedor.contenido)
        self.assertIn("arex-orbit-spin", contenedor.contenido)
        self.assertIn("prefers-reduced-motion", contenedor.contenido)

    def _app_login(self, cliente):
        app_path = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        app = AppTest.from_file(str(app_path))
        with patch.object(auth_session, "obtener_cliente_supabase", return_value=cliente):
            app.run(timeout=20)
            next(element for element in app.text_input if element.label == "Correo electrónico").set_value(
                "analista@example.com"
            )
            next(element for element in app.text_input if element.label == "Contraseña").set_value(
                "clave-segura"
            )
            next(element for element in app.button if element.label == "Iniciar sesión").click()
            app.run(timeout=20)
        return app

    def test_credenciales_incorrectas_y_fallo_de_conexion_quitan_la_animacion(self):
        for error in (RuntimeError("invalid credentials"), TimeoutError("connection timeout")):
            with self.subTest(error=type(error).__name__):
                cliente = SimpleNamespace(auth=SimpleNamespace(
                    sign_in_with_password=Mock(side_effect=error),
                    sign_out=Mock(),
                ))

                app = self._app_login(cliente)

                self.assertFalse(app.exception)
                self.assertTrue(any(
                    "No se pudo iniciar sesión" in str(element.value) for element in app.error
                ))
                self.assertNotIn("_auth_login_en_progreso", app.session_state)

    def test_login_exitoso_valida_contexto_y_finaliza_con_bienvenida(self):
        usuario = SimpleNamespace(
            id="usuario-prueba", email="analista@example.com",
            email_confirmed_at="2026-01-01T00:00:00Z", confirmed_at=None, user_metadata={},
        )
        cliente = SimpleNamespace(auth=SimpleNamespace(
            sign_in_with_password=Mock(return_value=SimpleNamespace(user=usuario)),
        ))
        contexto = (usuario, {
            "id": "usuario-prueba", "email": "analista@example.com",
            "nombre": "", "email_confirmado": True,
        }, [])
        with (
            patch.object(auth_session, "_asegurar_token_vigente", return_value=True),
            patch.object(auth_session, "_obtener_contexto_verificado", return_value=contexto),
            patch.object(auth_session, "_mostrar_empresa_activa", return_value=True),
        ):
            app = self._app_login(cliente)

        self.assertFalse(app.exception)
        self.assertNotIn("_auth_login_en_progreso", app.session_state)
        self.assertTrue(any(
            "Bienvenido a AREX" in str(element.value) for element in app.markdown
        ))


if __name__ == "__main__":
    unittest.main()