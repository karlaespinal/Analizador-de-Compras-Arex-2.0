from pathlib import Path
import unittest

import pandas as pd
from streamlit.testing.v1 import AppTest
from unittest.mock import patch

from auth import session as auth_session
from core.arex_herramientas import HERRAMIENTAS
from ui import proyectado
from ui.proyectado import _filtrar_resultado, _pagina_resultado


class PruebasInterfazProyectado(unittest.TestCase):
    def test_configuracion_usa_efectividad_minima_segura_si_es_none(self):
        with patch.object(proyectado.st, "session_state", {"cfg_efectividad_min": None}):
            config = proyectado._config_calculo()

        self.assertEqual(config["efectividad_min"], 50)

    def test_configuracion_usa_factor_seguridad_seguro_si_es_none(self):
        with patch.object(proyectado.st, "session_state", {"cfg_seg": None}):
            config = proyectado._config_calculo()

        self.assertEqual(config["seguridad"], 20)

    def test_configuracion_usa_nivel_servicio_seguro_si_es_none(self):
        with patch.object(proyectado.st, "session_state", {"cfg_servicio": None}):
            config = proyectado._config_calculo()

        self.assertEqual(config["servicio"], 95)

    def test_configuracion_usa_agrupar_codigos_seguro_si_es_none(self):
        with patch.object(proyectado.st, "session_state", {"cfg_agrupar_codigos": None}):
            config = proyectado._config_calculo()

        self.assertIs(config["agrupar"], True)

    def test_configuracion_de_equivalencias_desactivada_por_defecto_y_conserva_eleccion(self):
        for valor, esperado in ((None, False), (False, False), (True, True)):
            with self.subTest(valor=valor):
                with patch.object(proyectado.st, "session_state", {"cfg_consolidar_equivalentes": valor}):
                    config = proyectado._config_calculo()

                self.assertIs(config["consolidar_equivalentes"], esperado)

    def test_configuracion_usa_efectividad_segura_si_es_none_y_conserva_false(self):
        for valor, esperado in ((None, True), (False, False)):
            with self.subTest(valor=valor):
                with patch.object(proyectado.st, "session_state", {"cfg_efectividad": valor}):
                    config = proyectado._config_calculo()

                self.assertIs(config["usar_efectividad"], esperado)

    def test_configuracion_usa_pendiente_seguro_si_es_none_y_conserva_false(self):
        for valor, esperado in ((None, True), (False, False)):
            with self.subTest(valor=valor):
                with patch.object(proyectado.st, "session_state", {"cfg_pendiente": valor}):
                    config = proyectado._config_calculo()

                self.assertIs(config["usar_pendiente"], esperado)

    def test_configuracion_usa_transito_stock_seguro_si_es_none_y_conserva_booleanos(self):
        for valor, esperado in ((None, False), (False, False), (True, True)):
            with self.subTest(valor=valor):
                with patch.object(proyectado.st, "session_state", {"cfg_transito_stock": valor}):
                    config = proyectado._config_calculo()

                self.assertIs(config["transito_en_stock"], esperado)

    def test_configuracion_usa_abc_seguro_si_es_none_y_conserva_false(self):
        for valor, esperado in ((None, True), (False, False), (True, True)):
            with self.subTest(valor=valor):
                with patch.object(proyectado.st, "session_state", {"cfg_abc": valor}):
                    config = proyectado._config_calculo()

                self.assertIs(config["usar_abc"], esperado)

    def test_tabla_de_planificacion_filtra_y_pagina_sin_perder_filas(self):
        df = pd.DataFrame({
            "SKU": ["A-1", "B-2", "A-3"],
            "Sugerido de compra": [2, 0, 5],
        })

        filtrado = _filtrar_resultado(df, solo_compra=True, buscar="A-")
        pagina = _pagina_resultado(filtrado, pagina=2, tamano=1)

        self.assertEqual(filtrado["SKU"].tolist(), ["A-1", "A-3"])
        self.assertEqual(pagina["SKU"].tolist(), ["A-3"])
        self.assertEqual(df["SKU"].tolist(), ["A-1", "B-2", "A-3"])
    def test_arex_expone_herramientas_para_analizar_y_modificar_planificacion(self):
        herramientas = {herramienta.__name__ for herramienta in HERRAMIENTAS}
        self.assertIn("analizar_planificacion", herramientas)
        self.assertIn("modificar_planificacion", herramientas)

    def test_aplicacion_renderiza_resultado_con_tendencias(self):
        meses = {f"M.{12 - i}": [4, 1] for i in range(12)}
        df = pd.DataFrame({
            "SKU": ["A", "B"], "Stock": [0, 8], "Mínimo": [4, 2], "Máximo": [20, 10], **meses,
        })
        archivo_app = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        app = AppTest.from_file(str(archivo_app))
        app.session_state["df"] = df
        app.session_state["proy_origen"] = "Datos cargados"
        app.session_state["cfg_hist"] = 12
        app.session_state["cfg_seg"] = None
        app.session_state["cfg_servicio"] = None
        app.session_state["cfg_leadtime"] = 7
        app.session_state["cfg_efectividad"] = None
        app.session_state["cfg_efectividad_min"] = None
        app.session_state["cfg_agrupar_codigos"] = None
        app.session_state["cfg_consolidar_equivalentes"] = None
        app.session_state["cfg_pendiente"] = None
        app.session_state["cfg_abc"] = None
        app.session_state["cfg_abc_base"] = "Unidades vendidas"
        app.session_state["cfg_abc_origen"] = "Calculada por Arex"
        app.session_state["cfg_transito_stock"] = None
        app.session_state["map_codigo"] = "SKU"
        app.session_state["map_stock"] = "Stock"
        app.session_state["map_minimo"] = "Mínimo"
        app.session_state["map_maximo"] = "Máximo"
        app.session_state["map_ventas_ultimo"] = "M.12"
        app.session_state["map_ventas_actual"] = "M.1"
        app.session_state["pestanas_principales"] = "📈 Proyectado"

        with patch.object(auth_session, "render_gate", return_value=True):
            app.run(timeout=20)
            app.button(key="proy_btn_parametros").click()
            app.run(timeout=20)

        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["cfg_seg"], 20)
        self.assertEqual(app.session_state["cfg_servicio"], 95)
        self.assertIs(app.session_state["cfg_agrupar_codigos"], True)
        self.assertIs(app.session_state["cfg_consolidar_equivalentes"], False)
        self.assertTrue(any(
            elemento.label == "Consolidar códigos equivalentes" for elemento in app.checkbox
        ))
        self.assertIs(app.session_state["cfg_efectividad"], True)
        self.assertIs(app.session_state["cfg_pendiente"], True)
        self.assertIs(app.session_state["cfg_transito_stock"], False)
        self.assertIs(app.session_state["cfg_abc"], True)
        self.assertEqual(app.session_state["cfg_efectividad_min"], 50)
        self.assertIn("proy_resultado", app.session_state, (
            f"Fuente: {app.session_state.get('proy_origen')}; "
            f"datos activos: {isinstance(app.session_state.get('df'), pd.DataFrame)}; "
            f"datos de Proyectado: {isinstance(app.session_state.get('proy_datos_fuente'), pd.DataFrame)}"
        ))
        resultado = app.session_state["proy_resultado"]
        self.assertEqual(len(resultado), 2)
        self.assertIn("Tendencia", resultado.columns)
        self.assertIn("Comentario de tendencia", resultado.columns)

        app_dashboard = AppTest.from_file(str(archivo_app))
        app_dashboard.session_state["df"] = df
        app_dashboard.session_state["map_codigo"] = "SKU"
        app_dashboard.session_state["map_stock"] = "Stock"
        app_dashboard.session_state["map_minimo"] = "Mínimo"
        app_dashboard.session_state["map_maximo"] = "Máximo"
        app_dashboard.session_state["map_ventas_ultimo"] = "M.12"
        app_dashboard.session_state["map_ventas_actual"] = "M.1"
        app_dashboard.session_state["proy_resultado"] = df.assign(
            Tendencia=["A Alza", "Moderada"],
            **{"Tendencia (%)": [15.0, -2.0], "Comentario de tendencia": ["A Alza", "Moderada"]},
        )
        app_dashboard.session_state["proy_resultado_mapeo"] = {
            "codigo": "SKU", "stock": "Stock", "minimo": "Mínimo", "tendencia": "Tendencia",
        }
        app_dashboard.session_state["pestanas_principales"] = "Dashboard"
        app_dashboard.session_state["categorias_dashboard"] = "Ventas"
        with patch.object(auth_session, "render_gate", return_value=True):
            app_dashboard.run(timeout=20)
        self.assertFalse(app_dashboard.exception)
        self.assertEqual(
            set(app_dashboard.session_state["dash_tendencias_filtro"]),
            {"A Alza", "Moderada", "Ventas Bajas"},
        )


if __name__ == "__main__":
    unittest.main()