import unittest

import pandas as pd

from core.edicion_datos import (
    aplicar_resultado,
    concatenar_columnas,
    convertir_tipo,
    deshacer_ultima,
    eliminar_columnas,
    eliminar_columnas_vacias,
    eliminar_duplicados,
    eliminar_filas_vacias,
    gestionar_nulos,
    iniciar_edicion,
    limpiar_espacios,
    obtener_fuente_publicada,
    publicar_para_proyectado,
    reiniciar_edicion,
    reemplazar_valores,
    renombrar_columna,
    separar_por_delimitador,
)


class EdicionDatosTests(unittest.TestCase):
    def setUp(self):
        self.original = pd.DataFrame({
            "Código": ["ABC-123-FILTRO", "XYZ-7", None],
            "Costo": ["1.234,50", "20,00", "inválido"],
            "Descripción": ["  Filtro   aire ", "Filtro aceite", None],
        })

    def test_separacion_por_delimitador_conserva_original_y_permite_eliminar_origen(self):
        resultado = separar_por_delimitador(
            self.original, "Código", "-", nombres=["Marca", "Número", "Tipo"],
        )
        self.assertEqual(resultado.df.loc[0, ["Marca", "Número", "Tipo"]].tolist(),
                         ["ABC", "123", "FILTRO"])
        self.assertEqual(resultado.df.columns[:4].tolist(), ["Código", "Marca", "Número", "Tipo"])
        self.assertEqual(self.original.loc[0, "Código"], "ABC-123-FILTRO")
        sin_origen = separar_por_delimitador(
            self.original, "Código", "-", nombres=["Parte A", "Parte B", "Parte C"],
            conservar_original=False,
        )
        self.assertNotIn("Código", sin_origen.df.columns)
        self.assertIn("Costo", sin_origen.df.columns)
        self.assertIn("Descripción", sin_origen.df.columns)
        with self.assertRaises(ValueError):
            separar_por_delimitador(self.original, "Código", "-", nombres=["Costo", "N", "T"])

    def test_conversiones_texto_entero_decimal_fecha_y_automatico(self):
        texto = convertir_tipo(self.original, "Costo", "Texto")
        self.assertEqual(str(texto.df["Costo"].dtype), "string")
        enteros = convertir_tipo(pd.DataFrame({"n": ["1", "2.0", "3.4", "x", None]}), "n", "entero")
        self.assertEqual(enteros.df["n"].iloc[:2].tolist(), [1, 2])
        self.assertEqual(enteros.valores_invalidos, 2)
        decimales = convertir_tipo(
            self.original, "Costo", "decimal", separador_decimal=",", separador_miles=".",
        )
        self.assertAlmostEqual(float(decimales.df.loc[0, "Costo"]), 1234.5)
        self.assertAlmostEqual(float(decimales.df.loc[1, "Costo"]), 20.0)
        self.assertEqual(decimales.valores_invalidos, 1)
        fechas = convertir_tipo(
            pd.DataFrame({"f": ["31/01/2025", "sin fecha"]}), "f", "fecha", "%d/%m/%Y",
        )
        self.assertTrue(pd.api.types.is_datetime64_any_dtype(fechas.df["f"].dtype))
        self.assertEqual(fechas.valores_invalidos, 1)
        automatico = convertir_tipo(pd.DataFrame({"v": ["10", "20", "30"]}), "v", "automático")
        self.assertEqual(automatico.detalles["tipo_detectado"], "decimal")

    def test_separadores_invalidos_no_se_aceptan(self):
        with self.assertRaises(ValueError):
            convertir_tipo(self.original, "Costo", "decimal", separador_decimal=".", separador_miles=".")
        with self.assertRaises(ValueError):
            convertir_tipo(self.original, "Costo", "otro")

    def test_concatenar_con_y_sin_separadores_y_tratamiento_de_nulos(self):
        datos = pd.DataFrame({"Código": ["167", None, None], "Descripción": ["FILTRO", "ACEITE", None]})
        espacios = concatenar_columnas(datos, ["Código", "Descripción"], "Combinado")
        self.assertEqual(espacios.df["Combinado"].iloc[0], "167 FILTRO")
        self.assertEqual(espacios.df["Combinado"].iloc[1], "ACEITE")
        self.assertTrue(pd.isna(espacios.df["Combinado"].iloc[2]))
        junto = concatenar_columnas(datos, ["Código", "Descripción"], "Combinado", separador="")
        self.assertEqual(junto.df["Combinado"].iloc[0], "167FILTRO")
        conservar_vacios = concatenar_columnas(
            datos, ["Código", "Descripción"], "Combinado", separador="|", omitir_vacios=False,
        )
        self.assertEqual(conservar_vacios.df["Combinado"].iloc[1], "|ACEITE")
        with self.assertRaises(ValueError):
            concatenar_columnas(datos, ["Código", "Descripción"], "Código")

    def test_eliminar_duplicados_por_todas_o_columnas_y_confirmar_cantidad(self):
        datos = pd.DataFrame({"id": [1, 1, 2, 3], "v": ["a", "a", "b", "c"]})
        primero = eliminar_duplicados(datos, ["id"], "first")
        ultimo = eliminar_duplicados(datos, ["id"], "last")
        todos = eliminar_duplicados(datos, ["id"], False)
        self.assertEqual(len(primero.df), 3)
        self.assertEqual(primero.filas_afectadas, 1)
        self.assertEqual(ultimo.df.iloc[0]["v"], "a")
        self.assertEqual(len(todos.df), 2)
        self.assertEqual(todos.filas_afectadas, 2)

    def test_limpieza_espacios_preserva_no_textos_en_columnas_mixtas(self):
        datos = pd.DataFrame({"x": ["  A   B ", 3, None], "y": ["sin cambio", "otro", ""]})
        resultado = limpiar_espacios(datos)
        self.assertEqual(resultado.df.loc[0, "x"], "A B")
        self.assertEqual(resultado.df.loc[1, "x"], 3)
        self.assertEqual(resultado.df.loc[0, "y"], "sin cambio")
        self.assertEqual(resultado.filas_afectadas, 1)

    def test_reemplazo_filas_y_columnas_vacias(self):
        datos = pd.DataFrame({"x": ["a", "b", None, "  "], "vacía": [None, "", None, "   "]})
        reemplazado = reemplazar_valores(datos, ["x"], "a", "nuevo")
        self.assertEqual(reemplazado.df.loc[0, "x"], "nuevo")
        self.assertEqual(reemplazado.filas_afectadas, 1)
        filas = eliminar_filas_vacias(datos)
        self.assertEqual(len(filas.df), 2)
        columnas = eliminar_columnas_vacias(datos)
        self.assertEqual(columnas.df.columns.tolist(), ["x"])

    def test_eliminar_renombrar_columnas_y_gestionar_nulos(self):
        datos = pd.DataFrame({"a": [1, None, 3], "b": ["x", "y", "z"], "c": [1, 2, 3]})
        relleno = gestionar_nulos(datos, ["a"], "rellenar", {"a": 0})
        self.assertEqual(relleno.df["a"].tolist(), [1.0, 0.0, 3.0])
        avance = gestionar_nulos(datos, ["a"], "adelante")
        self.assertEqual(avance.df["a"].tolist(), [1.0, 1.0, 3.0])
        eliminados = gestionar_nulos(datos, ["a"], "eliminar_filas")
        self.assertEqual(len(eliminados.df), 2)
        renombrado = renombrar_columna(datos, "b", "descripción")
        self.assertIn("descripción", renombrado.df.columns)
        reemplazado = reemplazar_valores(datos, ["a"], {"a": 1}, {"a": 9})
        self.assertEqual(reemplazado.df.loc[0, "a"], 9.0)
        quitado = eliminar_columnas(datos, ["b"])
        self.assertNotIn("b", quitado.df.columns)

    def test_historial_deshacer_reiniciar_y_proteger_fuente_original(self):
        estado = {}
        iniciar_edicion(estado, "Excel / CSV", "inventario.csv", self.original)
        trabajo_inicial = estado["edicion_df_trabajo"]
        self.assertIs(estado["edicion_df_original"], self.original)
        self.assertIsNot(trabajo_inicial, self.original)
        resultado = renombrar_columna(trabajo_inicial, "Código", "SKU")
        aplicar_resultado(estado, resultado)
        self.assertEqual(estado["edicion_historial"][0]["operacion"], "Renombrar columna")
        self.assertTrue(estado["edicion_cambios_pendientes"])
        self.assertEqual(self.original.columns.tolist(), ["Código", "Costo", "Descripción"])
        self.assertTrue(deshacer_ultima(estado))
        self.assertEqual(estado["edicion_df_trabajo"].columns.tolist(), self.original.columns.tolist())
        self.assertFalse(estado["edicion_cambios_pendientes"])
        aplicar_resultado(estado, renombrar_columna(estado["edicion_df_trabajo"], "Código", "SKU"))
        reiniciar_edicion(estado)
        self.assertEqual(estado["edicion_df_trabajo"].columns.tolist(), self.original.columns.tolist())
        self.assertEqual(estado["edicion_historial"], [])
        self.assertFalse(estado["edicion_cambios_pendientes"])

    def test_cambiar_fuente_reinicia_trabajo_y_no_copia_si_es_la_misma(self):
        estado = {}
        iniciar_edicion(estado, "A", "a.csv", self.original)
        self.assertFalse(iniciar_edicion(estado, "A", "a.csv", self.original))
        otro = pd.DataFrame({"id": [1]})
        self.assertTrue(iniciar_edicion(estado, "B", "b.xlsx", otro))
        self.assertEqual(estado["edicion_df_trabajo"].columns.tolist(), ["id"])
        self.assertEqual(estado["edicion_historial"], [])

    def test_publicacion_a_proyectado_aislada_y_protegida_por_propietario(self):
        df_general = pd.DataFrame({"general": [1]})
        estado = {
            "df": df_general,
            "df_fuentes": {"Excel / CSV": {"df": self.original}},
            "edicion_df_trabajo": self.original.copy(),
            "edicion_nombre_fuente": "ventas.xlsx · Hoja1",
            "edicion_version": 3,
            "_auth_usuario_id": "usuario-a",
            "_auth_empresa_id": "empresa-a",
        }
        info = publicar_para_proyectado(estado)
        self.assertIs(estado["df"], df_general)
        self.assertIs(estado["df_fuentes"]["Excel / CSV"]["df"], self.original)
        self.assertEqual(estado["proy_origen"], "Datos editados")
        self.assertEqual(estado["pestanas_principales"], "📈 Proyectado")
        self.assertIs(obtener_fuente_publicada(estado, "usuario-a", "empresa-a"), info["df"])
        self.assertIsNone(obtener_fuente_publicada(estado, "usuario-b", "empresa-a"))
        self.assertIsNone(obtener_fuente_publicada(estado, "usuario-a", "empresa-b"))


if __name__ == "__main__":
    unittest.main()