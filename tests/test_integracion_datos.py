import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from auth import session as auth_session

from core.integracion_datos import (
    analizar_conectores,
    exportar_excel_integracion,
    integrar_archivos,
    leer_archivo_integracion,
    listar_hojas_archivo,
    mascara_claves_duplicadas,
)


class PruebasIntegracionDatos(unittest.TestCase):
    def test_lectura_csv_y_encabezado_configurable(self):
        contenido = b"Reporte\nCodigo;Marca\n001;Acme\n002;Norte"

        df = leer_archivo_integracion(contenido, "productos.csv", fila_encabezado=2)

        self.assertEqual(listar_hojas_archivo(contenido, "productos.csv"), ["CSV"])
        self.assertEqual(list(df.columns), ["Codigo", "Marca"])
        self.assertEqual(df.iloc[0].tolist(), ["001", "Acme"])

    def test_left_inner_y_full_no_hacen_coincidir_claves_vacias(self):
        principal = pd.DataFrame({"SKU": ["A", "B", None], "Stock": [2, 0, 5]})
        secundaria = pd.DataFrame({"Código": ["A", "C", None], "Marca": ["Acme", "Norte", "Nula"]})
        fuente = {"nombre": "Marcas.xlsx", "df": secundaria, "conectores": [("SKU", "Código")], "columnas": ["Marca"]}

        izquierda = integrar_archivos(principal, [fuente], "left")
        interna = integrar_archivos(principal, [fuente], "inner")
        completa = integrar_archivos(principal, [fuente], "outer")

        self.assertEqual(len(izquierda), 3)
        self.assertTrue(pd.isna(izquierda.loc[2, "Marca"]))
        self.assertEqual(len(interna), 1)
        self.assertEqual(len(completa), 5)
        self.assertEqual(completa["Marca"].dropna().tolist(), ["Acme", "Norte", "Nula"])

    def test_tratamientos_de_duplicados_y_revision_manual(self):
        principal = pd.DataFrame({"SKU": ["A"]})
        secundaria = pd.DataFrame({"Código": ["A", "A"], "Costo": [10, 20]})
        base = {"nombre": "Costos.xlsx", "df": secundaria, "conectores": [("SKU", "Código")], "columnas": ["Costo"]}

        first = integrar_archivos(principal, [{**base, "duplicados": "first"}])
        last = integrar_archivos(principal, [{**base, "duplicados": "last"}])
        all_rows = integrar_archivos(principal, [{**base, "duplicados": "all"}])
        manual = integrar_archivos(principal, [{**base, "duplicados": "manual", "filas_manuales": {1}}])

        self.assertEqual(first["Costo"].tolist(), [10])
        self.assertEqual(last["Costo"].tolist(), [20])
        self.assertEqual(all_rows["Costo"].tolist(), [10, 20])
        self.assertEqual(manual["Costo"].tolist(), [20])

    def test_conectores_compuestos_y_normalizacion_sin_alterar_fuentes(self):
        principal = pd.DataFrame({"Código": [" A ", "A"], "País": ["MX", "US"]})
        secundaria = pd.DataFrame({"SKU": ["a", "A"], "Origen": ["mx", "us"], "Marca": ["Uno", "Dos"]})
        fuente = {"nombre": "Marcas.csv", "df": secundaria, "conectores": [("Código", "SKU"), ("País", "Origen")], "columnas": ["Marca"]}

        sin_normalizar = integrar_archivos(principal, [fuente], normalizar=False)
        normalizado = integrar_archivos(principal, [fuente], normalizar=True)

        self.assertTrue(sin_normalizar["Marca"].isna().all())
        self.assertEqual(normalizado["Marca"].tolist(), ["Uno", "Dos"])
        self.assertEqual(principal["Código"].tolist(), [" A ", "A"])
        self.assertEqual(secundaria["SKU"].tolist(), ["a", "A"])

    def test_nombres_duplicados_reciben_identificacion_de_fuente(self):
        principal = pd.DataFrame({"SKU": ["A"], "Marca": ["Original"]})
        secundaria = pd.DataFrame({"Código": ["A"], "Marca": ["Alterna"]})

        resultado = integrar_archivos(principal, [{
            "nombre": "Marcas.xlsx", "df": secundaria,
            "conectores": [("SKU", "Código")], "columnas": ["Marca"],
        }])

        self.assertEqual(resultado.loc[0, "Marca"], "Original")
        self.assertEqual(resultado.loc[0, "Marca · Marcas"], "Alterna")

    def test_full_outer_encadenado_conserva_clave_para_la_siguiente_fuente(self):
        principal = pd.DataFrame({"SKU": ["A"], "Stock": [4]})
        fuentes = [
            {
                "nombre": "Costos.xlsx", "df": pd.DataFrame({"Código": ["B"], "Costo": [8]}),
                "conectores": [("SKU", "Código")], "columnas": ["Costo"],
            },
            {
                "nombre": "Proveedores.xlsx", "df": pd.DataFrame({"Item": ["B"], "Proveedor": ["Norte"]}),
                "conectores": [("SKU", "Item")], "columnas": ["Proveedor"],
            },
        ]

        resultado = integrar_archivos(principal, fuentes, metodo="outer")

        fila_b = resultado.loc[resultado["SKU"] == "B"].iloc[0]
        self.assertEqual(len(resultado), 2)
        self.assertEqual(fila_b["Costo"], 8)
        self.assertEqual(fila_b["Proveedor"], "Norte")

    def test_diagnostico_mide_coincidencias_duplicados_y_celdas_vacias(self):
        principal = pd.DataFrame({"SKU": ["A", "B", None]})
        secundaria = pd.DataFrame({"Código": ["A", "A", "", "C"], "Valor": [1, 2, 3, 4]})

        datos = analizar_conectores(principal, secundaria, [("SKU", "Código")], metodo="outer")

        self.assertEqual(datos["coincidencias_principal"], 1)
        self.assertEqual(datos["sin_coincidencia_principal"], 2)
        self.assertEqual(datos["grupos_duplicados"], 1)
        self.assertEqual(datos["filas_en_grupos_duplicados"], 2)
        self.assertEqual(datos["celdas_conector_vacias"], 2)
        self.assertEqual(datos["filas_estimadas"], 6)

    def test_diagnostico_advierte_tipos_incompatibles(self):
        datos = analizar_conectores(
            pd.DataFrame({"ID": [1, 2]}),
            pd.DataFrame({"SKU": ["1", "2"]}),
            [("ID", "SKU")],
        )

        self.assertEqual(len(datos["tipos_incompatibles"]), 1)
        self.assertEqual(datos["filas_estimadas"], 2)

    def test_mascara_de_duplicados_no_trata_claves_vacias_como_duplicadas(self):
        df = pd.DataFrame({"Código": ["A", "A", None, None, "", ""]})

        mascara = mascara_claves_duplicadas(df, ["Código"])

        self.assertEqual(mascara.tolist(), [True, True, False, False, False, False])

    def test_exportacion_xlsx_incluye_tabla_filtros_y_panel_congelado(self):
        archivo = exportar_excel_integracion(pd.DataFrame({"SKU": ["A"], "Stock": [3]}))
        libro = load_workbook(BytesIO(archivo))
        hoja = libro["Integración"]

        self.assertEqual(hoja.freeze_panes, "A2")
        self.assertTrue(hoja.auto_filter.ref)
        self.assertIn("AREXIntegracion", hoja.tables)
        self.assertEqual(hoja["B2"].value, 3)

    def test_interfaz_muestra_estado_vacio_sin_excepciones(self):
        app = AppTest.from_string(
            "from ui.integracion_datos import render\nrender()",
        )

        app.run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Carga al menos dos archivos" in info.value for info in app.info))

    def test_datos_lineal_renderiza_subpestanas_sin_excepciones(self):
        app = AppTest.from_string(
            "from ui.datos_lineal import render\nrender()",
        )

        app.run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Integración de datos" in tab.label for tab in app.tabs))

    def test_interfaz_configura_dos_fuentes_sin_excepciones(self):
        fuentes = [
            {
                "id": "1" * 64, "nombre": "Inventario.csv", "contenido": b"", "hojas": ["CSV"],
                "hoja": "CSV", "fila_encabezado": 1, "df": pd.DataFrame({"SKU": ["A", "B"]}),
                "firma_lectura": ("CSV", 1), "error": None, "config": {},
            },
            {
                "id": "2" * 64, "nombre": "Costos.csv", "contenido": b"", "hojas": ["CSV"],
                "hoja": "CSV", "fila_encabezado": 1,
                "df": pd.DataFrame({"Código": ["A", "B"], "Costo": [4, 5]}),
                "firma_lectura": ("CSV", 1), "error": None, "config": {},
            },
        ]
        app = AppTest.from_string(
            "from ui.integracion_datos import render\nrender()",
        )
        app.session_state["integracion_archivos"] = fuentes

        app.run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        self.assertTrue(any("Archivo principal" in item.label for item in app.selectbox))
        ejecutar = next(item for item in app.button if item.label == "Ejecutar integración y mostrar vista previa")
        self.assertFalse(ejecutar.disabled)
        ejecutar.click().run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        resultado = app.session_state["integracion_resultado"]["df"]
        self.assertEqual(resultado["Costo"].tolist(), [4, 5])
        confirmar = next(item for item in app.button if item.label == "Confirmar resultado")
        confirmar.click().run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertTrue(app.session_state["integracion_confirmada"])

        ver_proyectado = next(item for item in app.button if item.label == "Ver en Proyectado")
        ver_proyectado.click().run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state["proy_origen"], "Excel / CSV independiente")
        self.assertEqual(app.session_state["proy_nombre"], "Integración · Integración de datos")
        self.assertEqual(app.session_state["proy_df"]["Costo"].tolist(), [4, 5])
        self.assertEqual(app.session_state["df"]["Costo"].tolist(), [4, 5])
        self.assertEqual(app.session_state["df_fuentes"]["Integración de datos"]["df"]["Costo"].tolist(), [4, 5])
        self.assertTrue(app.session_state["_ir_a_proyectado"])

    def test_limpiar_datos_reinicia_archivos_y_resultado_conservando_plantillas_historial(self):
        app = AppTest.from_string("from ui.integracion_datos import render\nrender()")
        app.session_state["integracion_archivos"] = [{"id": "archivo", "nombre": "datos.csv"}]
        app.session_state["integracion_resultado"] = {"df": pd.DataFrame({"SKU": ["A"]})}
        app.session_state["integracion_confirmada"] = True
        app.session_state["integracion_plantillas"] = [{"nombre": "Plantilla guardada"}]
        app.session_state["integracion_historial"] = [{"nombre": "Integración previa"}]
        app.run(timeout=20)

        limpiar = next(item for item in app.button if item.label == "Limpiar Datos")
        limpiar.click().run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state["integracion_archivos"], [])
        self.assertIsNone(app.session_state["integracion_resultado"])
        self.assertFalse(app.session_state["integracion_confirmada"])
        self.assertEqual(app.session_state["integracion_cargador_version"], 1)
        self.assertEqual(app.session_state["integracion_plantillas"], [{"nombre": "Plantilla guardada"}])
        self.assertEqual(app.session_state["integracion_historial"], [{"nombre": "Integración previa"}])

    def test_app_navega_a_proyectado_tras_solicitud_de_integracion(self):
        archivo_app = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        app = AppTest.from_file(str(archivo_app))
        app.session_state["_ir_a_proyectado"] = True

        with patch.object(auth_session, "render_gate", return_value=True):
            app.run(timeout=20)

        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state["pestanas_principales"], "📈 Proyectado")

    def test_interfaz_guarda_y_reaplica_plantilla_de_conectores(self):
        fuentes = [
            {
                "id": "3" * 64, "nombre": "Inventario.csv", "contenido": b"", "hojas": ["CSV"],
                "hoja": "CSV", "fila_encabezado": 1, "df": pd.DataFrame({"SKU": ["A"]}),
                "firma_lectura": ("CSV", 1), "error": None, "config": {},
            },
            {
                "id": "4" * 64, "nombre": "Costos.csv", "contenido": b"", "hojas": ["CSV"],
                "hoja": "CSV", "fila_encabezado": 1,
                "df": pd.DataFrame({"Código": ["A"], "Costo": [4]}),
                "firma_lectura": ("CSV", 1), "error": None, "config": {},
            },
        ]
        app = AppTest.from_string("from ui.integracion_datos import render\nrender()")
        app.session_state["integracion_archivos"] = fuentes
        app.run(timeout=20)
        app.session_state["integracion_nombre_nueva_plantilla"] = "Plantilla prueba"
        app.run(timeout=20)

        guardar = next(item for item in app.button if item.label == "Guardar plantilla")
        guardar.click().run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        plantillas = app.session_state["integracion_plantillas"]
        self.assertEqual(plantillas[0]["fuentes"][1]["conectores"], [("SKU", "Código")])
        self.assertEqual(plantillas[0]["fuentes"][1]["columnas"], ["Costo"])

        aplicar = next(item for item in app.button if item.label == "Aplicar plantilla")
        aplicar.click().run(timeout=20)
        self.assertEqual(len(app.exception), 0)
        self.assertEqual(app.session_state["integracion_principal"], fuentes[0]["id"])


if __name__ == "__main__":
    unittest.main()