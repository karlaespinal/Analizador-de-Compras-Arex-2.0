import unittest

import pandas as pd

from core.carga import columnas_pronostico
from core.forecasting import (
    MEDIA_MOVIL_PONDERADA,
    MEDIA_MOVIL_SIMPLE,
    NAIVE,
    PROMEDIO_HISTORICO,
    SEASONAL_NAIVE,
    SUAVIZAMIENTO_EXPONENCIAL,
    CROSTON,
    HOLT,
    HOLT_WINTERS,
    SBA,
    TSB,
    construir_serie_agrupada,
    construir_serie_producto,
    calcular_pronostico,
    comparar_modelos,
    comparar_metodos,
    evaluar_metodo,
    resumir_estadisticas,
    resumir_tendencia,
)


class PruebasForecasting(unittest.TestCase):
    def test_no_comprime_historico_si_falta_una_columna(self):
        with self.assertRaisesRegex(ValueError, r"M\.7"):
            columnas_pronostico([f"M.{i}" for i in range(1, 13) if i != 7])

    def test_ponderada_respeta_ventana_y_orden_cronologico(self):
        for ventana in (3, 6, 12):
            resultado = calcular_pronostico(range(1, 13), MEDIA_MOVIL_PONDERADA, ventana=ventana)
            self.assertEqual(resultado["periodos_ponderados"], ventana)
            esperado = sum(i * (12 - ventana + i) for i in range(1, ventana + 1)) / sum(range(1, ventana + 1))
            self.assertAlmostEqual(resultado["predicciones"][0], esperado)

    def test_media_movil_simple_pronostica_el_promedio_de_la_ventana_reciente(self):
        resultado = calcular_pronostico(
            pd.Series(range(1, 13)), MEDIA_MOVIL_SIMPLE, horizonte=3, ventana=3,
        )

        self.assertEqual(resultado["predicciones"], [11.0, 11.0, 11.0])
        self.assertEqual(resultado["ventana_efectiva"], 3)

    def test_ventana_se_ajusta_a_la_cantidad_de_periodos_disponibles(self):
        resultado = calcular_pronostico(
            pd.Series([2.0, 4.0]), MEDIA_MOVIL_SIMPLE, horizonte=1, ventana=12,
        )

        self.assertEqual(resultado["predicciones"], [3.0])
        self.assertEqual(resultado["ventana_efectiva"], 2)

    def test_media_movil_ponderada_asigna_mayor_peso_al_periodo_mas_reciente(self):
        resultado = calcular_pronostico(
            pd.Series([10.0, 20.0, 30.0]), MEDIA_MOVIL_PONDERADA, horizonte=2,
        )

        self.assertEqual(resultado["predicciones"], [70.0 / 3.0, 70.0 / 3.0])
        self.assertEqual(resultado["ponderaciones"], [1 / 6, 2 / 6, 3 / 6])

    def test_modelos_de_referencia_y_estacionalidad_con_dos_ciclos(self):
        serie = pd.Series([1, 2, 3, 4])
        promedio = calcular_pronostico(serie, PROMEDIO_HISTORICO, horizonte=3)
        naive = calcular_pronostico(serie, NAIVE, horizonte=3)

        self.assertEqual(promedio["predicciones"], [2.5, 2.5, 2.5])
        self.assertEqual(naive["predicciones"], [4.0, 4.0, 4.0])
        with self.assertRaisesRegex(ValueError, "24 periodos"):
            calcular_pronostico(pd.Series(range(12)), SEASONAL_NAIVE)
        seasonal = calcular_pronostico(pd.Series(range(1, 25)), SEASONAL_NAIVE, horizonte=3)
        self.assertEqual(seasonal["predicciones"], [13.0, 14.0, 15.0])

    def test_backtesting_temporal_calcula_error_sin_adelantar_informacion(self):
        resultado = evaluar_metodo(pd.Series([10.0] * 6), MEDIA_MOVIL_SIMPLE, ventana=3)

        self.assertEqual(resultado["validaciones"], 3)
        self.assertEqual(resultado["mae"], 0.0)
        self.assertEqual(resultado["wape"], 0.0)
        self.assertEqual(resultado["bias"], 0.0)

    def test_backtesting_usa_solo_los_periodos_anteriores_a_cada_pronostico(self):
        resultado = evaluar_metodo(pd.Series([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
                                   MEDIA_MOVIL_SIMPLE, ventana=3)

        self.assertEqual(resultado["validaciones"], 3)
        self.assertEqual(resultado["mae"], 2.0)
        self.assertEqual(resultado["wape"], 40.0)
        self.assertEqual(resultado["bias"], -40.0)
        self.assertAlmostEqual(resultado["rmse"], 2.0)
        self.assertAlmostEqual(resultado["mase"], 2.0)

    def test_backtesting_limita_el_costo_a_los_doce_origenes_mas_recientes(self):
        resultado = evaluar_metodo(pd.Series(range(1, 101)), MEDIA_MOVIL_SIMPLE, ventana=3)

        self.assertEqual(resultado["validaciones"], 12)

    def test_no_muestra_metricas_si_el_historico_no_permite_backtesting_suficiente(self):
        resultado = evaluar_metodo(pd.Series([1.0, 2.0, 3.0, 4.0, 5.0]), MEDIA_MOVIL_SIMPLE)

        self.assertFalse(resultado["disponible"])
        self.assertIsNone(resultado["mae"])
        self.assertIsNone(resultado["wape"])
        self.assertIsNone(resultado["bias"])

    def test_agrega_las_filas_del_mismo_codigo_en_orden_historico(self):
        df = pd.DataFrame({
            "SKU": ["A", "A", "B"],
            "M.12": [1, 3, 5],
            "M.11": [2, 4, 6],
        })

        serie = construir_serie_producto(df, "SKU", "A", ["M.12", "M.11"])

        self.assertEqual(serie.index.tolist(), ["M.12", "M.11"])
        self.assertEqual(serie.tolist(), [4.0, 6.0])

    def test_no_imputa_periodos_mensuales_ausentes(self):
        df = pd.DataFrame({"SKU": ["A"], "M.12": [3], "M.11": [None]})

        with self.assertRaisesRegex(ValueError, "M.11"):
            construir_serie_producto(df, "SKU", "A", ["M.12", "M.11"])

    def test_consolida_ventas_historicas_por_familia_y_marca_sin_mutar_datos(self):
        df = pd.DataFrame({
            "SKU": ["A", "B", "C"],
            "Familia": ["F1", "F1", "F2"],
            "Marca": ["X", "X", "X"],
            "M.12": [1, 3, 5],
            "M.11": [2, 4, 6],
        })
        original = df.copy(deep=True)

        familia = construir_serie_agrupada(df, "Familia", "F1", ["M.12", "M.11"])
        marca = construir_serie_agrupada(df, "Marca", "X", ["M.12", "M.11"])

        self.assertEqual(familia.tolist(), [4.0, 6.0])
        self.assertEqual(marca.tolist(), [9.0, 12.0])
        pd.testing.assert_frame_equal(df, original)

    def test_agrupacion_rechaza_periodos_con_datos_incompletos(self):
        df = pd.DataFrame({"Familia": ["F1", "F1"], "M.12": [2, None]})

        with self.assertRaisesRegex(ValueError, "M.12"):
            construir_serie_agrupada(df, "Familia", "F1", ["M.12"])

    def test_resumen_tendencia_mide_variacion_reciente_y_direccion_general(self):
        tendencia = resumir_tendencia(pd.Series([10.0, 5.0, 15.0, 20.0]))

        self.assertAlmostEqual(tendencia["variacion_ultimo_periodo"], 100.0 / 3.0)
        self.assertEqual(tendencia["variacion_total"], 100.0)
        self.assertEqual(tendencia["direccion"], "Crecimiento")

    def test_tendencia_con_base_cero_no_muestra_variacion_indefinida(self):
        tendencia = resumir_tendencia(pd.Series([0.0, 4.0]))

        self.assertIsNone(tendencia["variacion_ultimo_periodo"])
        self.assertIsNone(tendencia["variacion_total"])
        self.assertEqual(tendencia["direccion"], "Crecimiento")

    def test_suavizamiento_exponencial_no_requiere_dependencias_opcionales(self):
        resultado = calcular_pronostico(
            pd.Series([8.0, 9.0, 11.0, 12.0, 10.0, 13.0]),
            SUAVIZAMIENTO_EXPONENCIAL,
            horizonte=3,
        )

        self.assertEqual(len(resultado["predicciones"]), 3)
        self.assertGreaterEqual(resultado["alpha"], 0.0)
        self.assertLessEqual(resultado["alpha"], 1.0)

    def test_holt_amortiguado_retorna_horizonte_y_tendencia_positiva(self):
        resultado = calcular_pronostico(pd.Series([2, 4, 6, 8, 10, 12]), HOLT, horizonte=3)

        self.assertEqual(len(resultado["predicciones"]), 3)
        self.assertGreater(resultado["predicciones"][0], 12)
        self.assertLessEqual(resultado["phi"], 1.0)

    def test_holt_winters_exige_dos_ciclos_y_proyecta_tres_periodos(self):
        with self.assertRaisesRegex(ValueError, "24 periodos"):
            calcular_pronostico(pd.Series(range(12)), HOLT_WINTERS)

        resultado = calcular_pronostico(
            pd.Series([10, 12, 14, 12, 10, 8, 6, 8, 10, 12, 14, 12] * 2),
            HOLT_WINTERS, horizonte=3,
        )

        self.assertEqual(len(resultado["predicciones"]), 3)
        self.assertEqual(resultado["temporada"], 12)

    def test_croston_y_sba_separan_demanda_e_intervalo(self):
        serie = pd.Series([0, 0, 10, 0, 0, 10])

        croston = calcular_pronostico(serie, CROSTON, horizonte=3)
        sba = calcular_pronostico(serie, SBA, horizonte=1)

        self.assertEqual(croston["predicciones"], [10 / 3] * 3)
        self.assertAlmostEqual(sba["predicciones"][0], 10 / 3 * 0.95)
        self.assertEqual(croston["intervalo"], 3)

    def test_compara_solo_modelos_con_evidencia_y_clasifica_demanda(self):
        serie = pd.Series([1, 2, 3, 4, 5, 6, 7, 8])

        comparacion = comparar_modelos(serie)
        resumen = resumir_estadisticas(serie)

        self.assertIsNotNone(comparacion["mejor_metodo"])
        self.assertGreaterEqual(sum(modelo["disponible"] for modelo in comparacion["resultados"]), 2)
        self.assertEqual(resumen["comportamiento"], "Demanda creciente")

    def test_comparacion_automatica_valida_tres_horizontes_temporales(self):
        comparacion = comparar_modelos(pd.Series([2, 3, 4, 5, 6, 8, 9, 10, 13, 16, 20, 26]))
        evaluados = [modelo for modelo in comparacion["resultados"] if modelo["disponible"]]

        self.assertGreaterEqual(len(evaluados), 2)
        for modelo in evaluados:
            self.assertEqual(set(modelo["horizon_metrics"]), {"1", "2", "3"})
            self.assertTrue(all(item["validaciones"] >= 3 for item in modelo["horizon_metrics"].values()))
            self.assertIsNotNone(modelo["rmse"])
            self.assertIsNotNone(modelo["mase"])

    def test_demanda_intermitente_se_identifica_por_periodos_sin_venta(self):
        serie = pd.Series([0, 0, 5, 0, 0, 0, 8, 0])
        resumen = resumir_estadisticas(serie)

        self.assertEqual(resumen["comportamiento"], "Demanda intermitente")
        resultado_tsb = calcular_pronostico(serie, TSB, horizonte=3)
        self.assertEqual(len(resultado_tsb["predicciones"]), 3)
        self.assertGreater(resultado_tsb["predicciones"][0], 0)
        self.assertEqual(len(set(resultado_tsb["predicciones"])), 1)

    def test_resumen_detecta_pico_atipico_y_resume_ventanas_recientes(self):
        resumen = resumir_estadisticas(pd.Series([10, 11, 10, 11, 10, 11, 10, 11, 10, 11, 10, 49]))

        self.assertEqual(resumen["indices_atipicos"], [11])
        self.assertEqual(resumen["meses_sin_ventas"], 0)
        self.assertAlmostEqual(resumen["mediana_mensual"], 10.5)
        self.assertAlmostEqual(resumen["promedio_ultimos_3"], 70 / 3)

    def test_no_declara_ganador_cuando_varios_modelos_empatan_con_ventas_cero(self):
        comparacion = comparar_modelos(pd.Series([0.0] * 12))

        self.assertIsNone(comparacion["mejor_metodo"])
        self.assertIn("Empate", comparacion["motivo"])

    def test_no_pronostica_ventas_negativas(self):
        with self.assertRaisesRegex(ValueError, "negativas"):
            calcular_pronostico(pd.Series([3, -1, 4]), MEDIA_MOVIL_SIMPLE)


if __name__ == "__main__":
    unittest.main()
