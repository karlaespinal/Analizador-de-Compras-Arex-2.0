import unittest
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from ui.edicion_datos import listar_fuentes_compatibles


class EdicionDatosUITests(unittest.TestCase):
    def test_selector_acepta_solo_fuentes_excel_csv(self):
        fuentes = {
            "Excel / CSV": {"df": pd.DataFrame({"sku": ["A"]}), "origen": "archivo", "nombre": "inventario.xlsx"},
            "PostgreSQL": {"df": pd.DataFrame({"sku": ["B"]}), "origen": "sql:PostgreSQL"},
            "Integración de datos": {"df": pd.DataFrame({"sku": ["C"]}), "origen": "integracion"},
            "inválida": {"df": None, "origen": "archivo"},
        }
        compatibles = listar_fuentes_compatibles(fuentes)
        self.assertEqual([clave for clave, _ in compatibles], ["Excel / CSV"])

    def test_estado_vacio_se_renderiza_sin_fuentes(self):
        app = AppTest.from_string("from ui.edicion_datos import render\nrender()").run()
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("No hay archivos para editar" in elemento.value for elemento in app.markdown))

    def test_editor_se_renderiza_con_fuente_y_copia_aislada(self):
        original = pd.DataFrame({"Código": ["A-1", "B-2"], "Costo": [1, 2]})
        app = AppTest.from_string("from ui.edicion_datos import render\nrender()")
        app.session_state["df_fuentes"] = {
            "Excel / CSV": {"df": original, "origen": "archivo", "nombre": "inventario.csv"},
            "PostgreSQL": {"df": pd.DataFrame({"id": [1]}), "origen": "sql:PostgreSQL"},
        }
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertIn("edicion_df_trabajo", app.session_state)
        self.assertIsNot(app.session_state["edicion_df_trabajo"], original)
        self.assertEqual(app.session_state["edicion_df_trabajo"].shape, original.shape)
        self.assertEqual(original.columns.tolist(), ["Código", "Costo"])

    def test_encabezados_duplicados_muestran_vista_solo_lectura_sin_excepcion(self):
        original = pd.DataFrame([["A", 1], ["B", 2]], columns=["Código", "Código"])
        app = AppTest.from_string("from ui.edicion_datos import render\nrender()")
        app.session_state["df_fuentes"] = {
            "Excel / CSV": {"df": original, "origen": "archivo", "nombre": "duplicados.csv"},
        }
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("encabezados duplicados" in error.value for error in app.warning))
        next(elemento for elemento in app.text_input if elemento.label == "Buscar").set_value("A").run()
        self.assertEqual(len(app.exception), 0)

    def test_proyectado_resuelve_fuente_editada_del_propietario_activo(self):
        df_editado = pd.DataFrame({"Código": ["A-1"], "Stock": [4]})
        app = AppTest.from_string(
            "import streamlit as st\n"
            "from ui.proyectado import _fuente, _nombre_fuente_proyectado\n"
            "st.write(_fuente())\n"
            "st.write(_nombre_fuente_proyectado())"
        )
        app.session_state["proy_origen"] = "Datos editados"
        app.session_state["proy_nombre"] = "Datos editados · inventario.xlsx"
        app.session_state["_auth_usuario_id"] = "usuario-a"
        app.session_state["_auth_empresa_id"] = "empresa-a"
        app.session_state["df_fuentes"] = {
            "Datos editados": {
                "df": df_editado, "origen": "edicion_datos",
                "propietario": ("usuario-a", "empresa-a"),
            },
        }
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state["df_fuentes"]["Datos editados"]["df"].shape, (1, 2))

    def test_proyectado_no_resuelve_fuente_de_otra_empresa(self):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "from ui.proyectado import _fuente\n"
            "st.write(_fuente())"
        )
        app.session_state["proy_origen"] = "Datos editados"
        app.session_state["_auth_usuario_id"] = "usuario-a"
        app.session_state["_auth_empresa_id"] = "empresa-b"
        app.session_state["df_fuentes"] = {
            "Datos editados": {
                "df": pd.DataFrame({"Código": ["A-1"]}), "origen": "edicion_datos",
                "propietario": ("usuario-a", "empresa-a"),
            },
        }
        app.run()
        self.assertEqual(len(app.exception), 0)

    def test_proyectado_calcula_desde_datos_editados_y_redetecta_mapeo(self):
        meses = {f"M.{12 - indice}": [4, 1] for indice in range(12)}
        df_editado = pd.DataFrame({
            "SKU": ["A", "B"], "Stock": [0, 8], "Mínimo": [4, 2], "Máximo": [20, 10], **meses,
        })
        app = AppTest.from_string("from ui.proyectado import render\nrender()")
        app.session_state["proy_origen"] = "Datos editados"
        app.session_state["_proy_origen_inicializado"] = True
        app.session_state["proy_nombre"] = "Datos editados · inventario.xlsx"
        app.session_state["_auth_usuario_id"] = "usuario-a"
        app.session_state["_auth_empresa_id"] = "empresa-a"
        app.session_state["df_fuentes"] = {
            "Datos editados": {
                "df": df_editado, "origen": "edicion_datos",
                "propietario": ("usuario-a", "empresa-a"),
            },
        }
        app.run()
        self.assertEqual(len(app.exception), 0)
        self.assertIn("proy_mapeo", app.session_state)
        self.assertIn("proy_resultado", app.session_state)
        self.assertEqual(len(app.session_state["proy_resultado"]), 2)

    def test_interfaz_requiere_confirmacion_antes_de_eliminar_duplicados(self):
        original = pd.DataFrame({"sku": ["A", "A", "B"]})
        app = AppTest.from_string("from ui.edicion_datos import render\nrender()")
        app.session_state["df_fuentes"] = {
            "Excel / CSV": {"df": original, "origen": "archivo", "nombre": "inventario.csv"},
        }
        app.run()
        next(elemento for elemento in app.selectbox if elemento.label == "Selecciona una operación").set_value(
            "Eliminar duplicados"
        ).run()
        next(elemento for elemento in app.button if elemento.label == "Contar duplicados").click().run()
        self.assertEqual(len(app.session_state["edicion_df_trabajo"]), 3)
        next(elemento for elemento in app.checkbox if elemento.label == "Confirmo eliminar las filas duplicadas").check().run()
        next(elemento for elemento in app.button if elemento.label == "Eliminar duplicados").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(len(app.session_state["edicion_df_trabajo"]), 2)
        self.assertEqual(len(original), 3)

    def test_asistente_arex_prepara_y_confirma_cambios_antes_de_aplicarlos(self):
        original = pd.DataFrame({"sku": ["A", "A", "B"]})
        plan = {
            "respuesta": "Encontré una fila duplicada.", "necesita_aclaracion": False,
            "pregunta_aclaracion": "",
            "transformaciones": [{"tipo": "duplicados", "columnas": ["sku"], "conservar": "first"}],
        }
        app = AppTest.from_string("from ui.edicion_datos import render\nrender()")
        app.session_state["df_fuentes"] = {
            "Excel / CSV": {"df": original, "origen": "archivo", "nombre": "inventario.csv"},
        }
        with patch("ui.edicion_datos.solicitar_plan_edicion", return_value=plan):
            app.run()
            next(elemento for elemento in app.radio if elemento.label == "Modalidad").set_value(
                "Preparar cambios para aplicar"
            ).run()
            next(elemento for elemento in app.text_area if elemento.label == "¿Qué deseas revisar o transformar?").set_value(
                "Elimina duplicados por sku"
            ).run()
            next(elemento for elemento in app.button if elemento.label == "Consultar a Arex").click().run()
            self.assertEqual(len(app.session_state["edicion_df_trabajo"]), 3)
            aplicar = next(elemento for elemento in app.button if elemento.label == "Aplicar plan a la copia de trabajo")
            self.assertTrue(aplicar.disabled)
            next(elemento for elemento in app.checkbox if elemento.label == "Confirmo aplicar todas las operaciones propuestas").check().run()
            next(elemento for elemento in app.button if elemento.label == "Aplicar plan a la copia de trabajo").click().run()
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(len(app.session_state["edicion_df_trabajo"]), 2)
        self.assertEqual(len(original), 3)


if __name__ == "__main__":
    unittest.main()