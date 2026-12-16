from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import altair as alt
import pandas as pd
from streamlit.testing.v1 import AppTest

from auth import session as auth_session
from core import arex, reporte_ejecutivo, reporte_pdf
from ui import alertas, arex as arex_ui


def _colector_prueba() -> dict:
    datos = pd.DataFrame({"Mes": ["M.12", "M.1"], "Unidades": [10, 15]})
    grafico = alt.Chart(datos).mark_line().encode(x="Mes:N", y="Unidades:Q")
    tabla = pd.DataFrame({"Código": [f"SKU-{i}" for i in range(30)], "Stock": range(30)})
    return {
        "secciones": {
            "Ventas": {
                "graficos": [
                    {"titulo": "Ventas mensuales", "subtitulo": "Histórico real", "chart": grafico,
                     "datos": datos, "orientacion": "landscape"},
                    {"titulo": "Ventas secundarias", "subtitulo": "Otro análisis", "chart": grafico,
                     "datos": datos, "orientacion": "portrait"},
                ],
                "tablas": [{"titulo": "Detalle de artículos", "datos": tabla, "filas_total": len(tabla)}],
            },
            "Inventario": {
                "graficos": [{"titulo": "Sin datos", "subtitulo": "", "chart": grafico,
                              "datos": pd.DataFrame(columns=["Grupo", "Valor"])}],
                "tablas": [],
            },
        }
    }


def _respuesta_narrativa(reporte: dict) -> dict:
    capitulos = []
    metricas = {metrica["id"] for metrica in reporte.get("catalogo_metricas", [])}
    for capitulo in reporte.get("plan_capitulos", []):
        referencias = [item for item in capitulo["metricas_disponibles"] if item in metricas][:1]
        interpretaciones = []
        if referencias:
            titulo = capitulo["titulo"].casefold()
            interpretaciones.append({
                "metricas_referenciadas": referencias,
                "evidencia": f"Para {titulo}, la métrica se calculó sobre los registros válidos de la fuente.",
                "interpretacion": f"En {titulo}, el resultado resume el comportamiento observado en el alcance disponible.",
                "implicacion": f"La lectura de {titulo} orienta la evaluación del proceso relacionado con esta fuente.",
                "perspectiva": f"Para profundizar en {titulo}, conviene contrastar la medida con el contexto operativo.",
                "limitacion": f"Los datos de {titulo} no permiten inferir por sí solos causas externas.",
            })
        capitulos.append({
            "id": capitulo["id"], "titulo": capitulo["titulo"],
            "introduccion": f"Este apartado contextualiza {capitulo['titulo'].casefold()} con las fuentes disponibles.",
            "desarrollo": [
                f"La evidencia de {capitulo['titulo'].casefold()} permite ordenar la lectura del negocio sin presuponer causas ni resultados futuros."
            ],
            "interpretaciones": interpretaciones,
            "visualizaciones": [
                {"id": capitulo["recursos_visualizacion"][0], "lectura": f"La figura de {capitulo['titulo'].casefold()} muestra los datos de la fuente en su alcance."}
            ] if capitulo["recursos_visualizacion"] else [],
            "recomendaciones": [],
        })
    return {
        "resumen": "El informe presenta una lectura narrativa de la evidencia disponible.",
        "contexto": "Las fuentes corresponden a los datos capturados durante el análisis solicitado.",
        "introduccion": "El estudio organiza los resultados para facilitar una lectura coherente del negocio.",
        "metodologia": "Estadística descriptiva sobre todos los registros válidos recibidos.",
        "capitulos": capitulos,
        "hallazgos_principales": [], "tendencias": [], "riesgos": [], "oportunidades": [],
        "recomendaciones": [], "conclusiones": [], "limitaciones": [],
    }


class PruebasPreparacionInforme(unittest.TestCase):
    def test_niveles_filtran_detalles_y_excluyen_analisis_vacios(self):
        colector = _colector_prueba()
        descripciones = {"Ventas": "Historial comercial", "Inventario": "Existencias"}
        kpis = {"skus": 30, "valor_inventario": None}

        ejecutiva = reporte_ejecutivo.preparar_reporte(colector, kpis, descripciones, "Ejecutiva")
        analitica = reporte_ejecutivo.preparar_reporte(colector, kpis, descripciones, "Analítica")
        detallada = reporte_ejecutivo.preparar_reporte(colector, kpis, descripciones, "Detallada")

        self.assertEqual(ejecutiva["dashboards_incluidos"], 1)
        self.assertEqual(ejecutiva["dashboards_excluidos"], 1)
        self.assertEqual(len(ejecutiva["secciones"][0]["graficos"]), 1)
        self.assertFalse(ejecutiva["secciones"][0]["tablas"])
        self.assertEqual(len(analitica["secciones"][0]["graficos"]), 2)
        self.assertEqual(len(analitica["secciones"][0]["tablas"][0]["filas_incluidas"]), 10)
        self.assertEqual(len(detallada["secciones"][0]["tablas"][0]["filas_incluidas"]), 25)
        self.assertEqual(analitica["kpis"], [{"nombre": "Artículos analizados", "valor": 30}])

    def test_sin_analisis_valido_no_incluye_secciones_vacias(self):
        datos_vacios = pd.DataFrame({"Valor": [None, None]})
        grafico_vacio = alt.Chart(datos_vacios).mark_bar().encode(x="Valor:Q")
        colector = {"secciones": {"Ventas": {
            "graficos": [{"titulo": "Gráfico sin valores", "chart": grafico_vacio,
                          "datos": datos_vacios, "orientacion": "portrait"}],
            "tablas": [{"titulo": "Tabla sin valores", "datos": datos_vacios}],
        }}}
        reporte = reporte_ejecutivo.preparar_reporte(
            colector, {"skus": float("nan")},
            {"Ventas": "Ventas"}, "Analítica",
        )
        self.assertEqual(reporte["secciones"], [])
        self.assertEqual(reporte["dashboards_excluidos"], 1)
        self.assertEqual(reporte["kpis"], [])

    def test_cache_key_depende_del_tenant_objetivo_y_datos_exportables(self):
        colector = _colector_prueba()
        reporte = reporte_ejecutivo.preparar_reporte(
            colector, {"skus": 30}, {"Ventas": "Historial"}, "Analítica",
        )
        clave = reporte_ejecutivo.clave_reporte(reporte, "Empresa", "Proyecto", "Objetivo", "E1", "U1", "")
        self.assertEqual(
            clave,
            reporte_ejecutivo.clave_reporte(reporte, "Empresa", "Proyecto", "Objetivo", "E1", "U1", ""),
        )
        self.assertNotEqual(
            clave,
            reporte_ejecutivo.clave_reporte(reporte, "Empresa", "Proyecto", "Otro", "E1", "U1", ""),
        )
        self.assertNotEqual(
            clave,
            reporte_ejecutivo.clave_reporte(reporte, "Empresa", "Proyecto", "Objetivo", "E2", "U1", ""),
        )
        self.assertNotEqual(
            clave,
            reporte_ejecutivo.clave_reporte(reporte, "Empresa", "Proyecto", "Objetivo", "E1", "U1", "Grupo: otro"),
        )

    def test_metricas_usan_todas_las_filas_y_comparan_periodos(self):
        datos = pd.DataFrame({
            "Periodo": ["M.12", "M.2", "M.1"],
            "Proveedor": ["A", "B", "A"],
            "Valor compras": [10.0, 20.0, 30.0],
        })
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Compras": {
                "graficos": [],
                "tablas": [{"titulo": "Compras", "datos": datos, "filas_total": len(datos)}],
            }}}, {}, {"Compras": "Compras por período"}, "Analítica",
        )

        estadistica = reporte["estadisticas"][0]
        valor = next(m for m in estadistica["indicadores"] if m["nombre"] == "Valor compras")
        self.assertEqual(estadistica["filas_validas"], 3)
        self.assertEqual(valor["total"], 60.0)
        self.assertEqual(valor["promedio"], 20.0)
        self.assertEqual(valor["mediana"], 20.0)
        self.assertEqual(valor["variacion_periodo_pct"], 50.0)
        self.assertEqual(valor["concentracion_top5_pct"], 100.0)
        self.assertEqual(valor["grupos_principales"][0]["grupo"], "A")
        self.assertEqual(len(reporte["secciones"][0]["tablas"][0]["filas_incluidas"]), 3)

    def test_calidad_de_datos_y_columnas_vacias_no_inventan_metricas(self):
        datos = pd.DataFrame({"Cantidad": [2, None, 6], "Sin datos": [None, None, None]})
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Inventario": {
                "graficos": [],
                "tablas": [{"titulo": "Existencias", "datos": datos, "filas_total": len(datos)}],
            }}}, {}, {"Inventario": "Existencias"}, "Detallada",
        )

        estadistica = reporte["estadisticas"][0]
        self.assertEqual(estadistica["celdas_nulas"], 4)
        self.assertEqual(estadistica["disponibilidad_pct"], 33.33)
        self.assertEqual([m["nombre"] for m in estadistica["indicadores"]], ["Cantidad"])
        self.assertEqual(estadistica["indicadores"][0]["minimo"], 2.0)
        self.assertEqual(estadistica["indicadores"][0]["maximo"], 6.0)
        self.assertIsNone(estadistica["indicadores"][0]["variacion_periodo_pct"])
        self.assertTrue(any("Rotación: no disponible" in texto for texto in estadistica["metricas_no_disponibles"]))

    def test_comparacion_acepta_periodos_numericos_y_ordenados_fuera_de_secuencia(self):
        datos = pd.DataFrame({"Año": [2024, 2022, 2023], "Unidades": [30, 10, 20]})
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Compras": {
                "graficos": [],
                "tablas": [{"titulo": "Compras anuales", "datos": datos, "filas_total": 3}],
            }}}, {}, {"Compras": "Compras"}, "Detallada",
        )
        indicador = next(
            item for item in reporte["estadisticas"][0]["indicadores"]
            if item["nombre"] == "Unidades"
        )
        self.assertEqual(indicador["variacion_periodo_pct"], 50.0)

    def test_clasificacion_abc_se_calcula_solo_con_articulo_y_medida_validos(self):
        datos = pd.DataFrame({"SKU": ["A", "B", "C"], "Valor compra": [70, 20, 10]})
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Compras": {
                "graficos": [],
                "tablas": [{"titulo": "Valor por SKU", "datos": datos, "filas_total": 3}],
            }}}, {}, {"Compras": "Compras"}, "Detallada",
        )
        estadistica = reporte["estadisticas"][0]
        abc = next(item for item in estadistica["distribuciones"] if item["nombre"] == "Clasificación ABC calculada")
        self.assertEqual(
            {fila["categoria"]: fila["participacion_pct"] for fila in abc["valores"]},
            {"A": 70.0, "B": 20.0, "C": 10.0},
        )
        self.assertEqual(abc["articulos_clasificados"], 3)

    def test_asociaciones_numericas_se_limitaron_a_pares_validos_y_no_implican_causalidad(self):
        datos = pd.DataFrame({"Unidades": [1, 2, 3, 4], "Importe": [2, 4, 6, 8]})
        estadistica = reporte_ejecutivo._estadisticas_dataframe(datos, "Compras", "Volumen", "Tabla")

        self.assertEqual(len(estadistica["relaciones"]), 1)
        self.assertEqual(estadistica["relaciones"][0]["correlacion_pearson"], 1.0)
        self.assertEqual(estadistica["relaciones"][0]["pares_validos"], 4)
        self.assertIn("no implica causalidad", estadistica["relaciones"][0]["nota"])

    def test_muestras_representativas_son_compactas_y_metricas_usan_todas_las_filas(self):
        datos = pd.DataFrame({"Periodo": range(100), "Cantidad": range(1, 101)})
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Compras": {
                "graficos": [], "tablas": [{"titulo": "Compras", "datos": datos, "filas_total": 100}],
            }}}, {}, {"Compras": "Compras por período"}, "Detallada",
        )
        prompt = json.loads(reporte_ejecutivo._prompt_analitico(reporte, "Objetivo", "Empresa", "Proyecto"))

        self.assertEqual(reporte["estadisticas"][0]["filas_validas"], 100)
        self.assertEqual(reporte["estadisticas"][0]["indicadores"][0]["total"], 5050.0)
        self.assertLessEqual(len(prompt["recursos_visualizacion_disponibles"][0]["muestra_representativa"]), 10)
        self.assertIn("se calcularon sobre todos", prompt["regla_de_muestreo"])

    def test_plantillas_cambian_publico_orden_y_ambito_segun_evidencia(self):
        compras = pd.DataFrame({
            "Periodo": ["M.1", "M.2", "M.3"], "Proveedor": ["A", "B", "A"],
            "Valor compra": [10, 20, 30], "Cantidad": [2, 4, 6],
        })
        inventario = pd.DataFrame({
            "SKU": ["A", "B", "C"], "Stock": [4, 8, 12],
            "Rotación": [1.0, 2.0, 3.0], "Cobertura": [10, 20, 30],
        })
        colector = {"secciones": {
            "Compras": {"graficos": [], "tablas": [{"titulo": "Compras", "datos": compras}]},
            "Inventario": {"graficos": [], "tablas": [{"titulo": "Stock", "datos": inventario}]},
        }}
        descripciones = {"Compras": "Compras y proveedores", "Inventario": "Existencias y cobertura"}
        plantillas = {
            identificador: reporte_ejecutivo.preparar_reporte(
                colector, {}, descripciones, "Detallada", {"plantilla_id": identificador},
            )
            for identificador in (
                "executive_board", "bi_study", "procurement_strategy",
                "inventory_intelligence", "strategic_research",
            )
        }

        self.assertEqual(plantillas["procurement_strategy"]["plan_capitulos"][0]["categorias"], ["Compras"])
        self.assertEqual(plantillas["inventory_intelligence"]["plan_capitulos"][0]["categorias"], ["Inventario"])
        self.assertIn("rotacion", {item["id"] for item in plantillas["inventory_intelligence"]["plan_capitulos"]})
        self.assertNotEqual(
            [item["id"] for item in plantillas["executive_board"]["plan_capitulos"]],
            [item["id"] for item in plantillas["bi_study"]["plan_capitulos"]],
        )
        self.assertNotEqual(
            plantillas["strategic_research"]["plantilla"]["nombre"],
            plantillas["executive_board"]["plantilla"]["nombre"],
        )


class PruebasIntegracionArex(unittest.TestCase):
    def test_arex_agrupa_todos_los_analisis_en_una_sola_llamada_sin_herramientas(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        respuesta = _respuesta_narrativa(reporte)
        cliente = Mock()
        cliente.models.generate_content.return_value = SimpleNamespace(text=json.dumps(respuesta))

        with patch.object(arex, "obtener_api_key", return_value="clave-simulada"), patch(
            "google.genai.Client", return_value=cliente,
        ) as cliente_genai:
            interpretaciones, error = reporte_ejecutivo.generar_interpretaciones(
                reporte, "Revisar ventas", "Empresa", "Proyecto",
            )

        self.assertIsNone(error)
        self.assertEqual(len(interpretaciones["capitulos"]), len(reporte["plan_capitulos"]))
        self.assertEqual(interpretaciones["origen_interpretacion"], "Gemini")
        self.assertEqual(cliente_genai.call_count, 1)
        self.assertEqual(cliente.models.generate_content.call_count, 1)
        self.assertFalse(cliente.models.generate_content.call_args.kwargs["config"].get("tools"))
        instrucciones = cliente.models.generate_content.call_args.kwargs["config"]["system_instruction"]
        self.assertIn("no demuestran causalidad", instrucciones)
        self.assertIn("párrafos completos", instrucciones)
        cliente.close.assert_called_once()

    def test_json_invalido_se_reintenta_y_se_valida_el_esquema_completo(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        respuesta = _respuesta_narrativa(reporte)
        cliente = Mock()
        cliente.models.generate_content.side_effect = [
            SimpleNamespace(text="{json roto"), SimpleNamespace(text=json.dumps(respuesta)),
        ]

        with patch.object(arex, "obtener_api_key", return_value="clave-simulada"), patch(
            "google.genai.Client", return_value=cliente,
        ):
            interpretaciones, error = reporte_ejecutivo.generar_interpretaciones(
                reporte, "Revisar ventas", "Empresa", "Proyecto",
            )

        self.assertIsNone(error)
        self.assertIn("fuentes corresponden", interpretaciones["contexto"])
        self.assertEqual(len(interpretaciones["capitulos"]), len(reporte["plan_capitulos"]))
        self.assertEqual(cliente.models.generate_content.call_count, 2)
        cliente.close.assert_called_once()

    def test_respuesta_con_esquema_incompleto_activa_contingencia(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        cliente = Mock()
        cliente.models.generate_content.return_value = SimpleNamespace(text='{"resumen":"incompleto"}')

        with patch.object(arex, "obtener_api_key", return_value="clave-simulada"), patch(
            "google.genai.Client", return_value=cliente,
        ):
            interpretaciones, error = reporte_ejecutivo.generar_interpretaciones(
                reporte, "Objetivo", "Empresa", "Proyecto",
            )

        self.assertIsNone(interpretaciones)
        self.assertIn("estructura", error.lower())
        self.assertEqual(cliente.models.generate_content.call_count, 2)

    def test_respuesta_con_cifra_no_suministrada_se_rechaza_y_activa_contingencia(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        respuesta = _respuesta_narrativa(reporte)
        respuesta["capitulos"][0]["desarrollo"][0] += " Se estiman 9999 unidades adicionales."

        with self.assertRaisesRegex(ValueError, "cifra"):
            reporte_ejecutivo._validar_respuesta_gemini(respuesta, reporte)

    def test_prompt_y_contingencia_declaran_el_origen_y_evitan_recomendaciones_inventadas(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        fallback = reporte_ejecutivo.interpretacion_contingencia(reporte, "API no disponible")
        self.assertEqual(fallback["origen_interpretacion"], "Narrativa descriptiva local (reglas)")
        self.assertFalse(fallback["ia_disponible"])
        self.assertEqual(fallback["recomendaciones"], [])
        self.assertTrue(fallback["capitulos"])

    def test_ausencia_de_gemini_activa_contingencia_sin_red(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas"}, "Ejecutiva",
        )
        with patch.object(arex, "obtener_api_key", return_value=""):
            interpretaciones, error = reporte_ejecutivo.generar_interpretaciones(
                reporte, "Objetivo", "Empresa", "Proyecto",
            )
        self.assertIsNone(interpretaciones)
        fallback = reporte_ejecutivo.interpretacion_contingencia(reporte, error)
        self.assertFalse(fallback["ia_disponible"])
        self.assertFalse(fallback["recomendaciones_generales"])
        self.assertIn("Unidades", fallback["resumen"])
        self.assertIn("variación entre períodos 50.0%", fallback["resumen"])


class PruebasDocumentoPdf(unittest.TestCase):
    def test_render_de_figura_y_pdf_valido_en_memoria(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {"skus": 30}, {"Ventas": "Historial comercial"}, "Ejecutiva",
        )
        imagenes, errores = reporte_pdf.renderizar_graficos(reporte)
        self.assertEqual(errores, 0)
        self.assertIn("0:0", imagenes)
        interpretaciones = reporte_ejecutivo.interpretacion_contingencia(reporte, "Gemini no configurado")
        archivo = reporte_pdf.crear_pdf(
            reporte,
            {"compania": "Empresa de prueba", "proyecto": "Revisión", "objetivo": "Analizar ventas",
             "fecha_generacion": "28/11/2026 07:00", "usuario": "analista", "filtros": "Sin filtros"},
            interpretaciones, imagenes, errores,
        )
        self.assertTrue(archivo.startswith(b"%PDF-"))
        self.assertGreater(len(archivo), 1000)
        self.assertEqual(reporte["dashboards_incluidos"], 1)

    def test_pdf_incluye_metodologia_fuentes_indice_y_opciones_de_documento(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {"skus": 30}, {"Ventas": "Historial comercial"}, "Analítica",
            {"incluir_anexos": True},
        )
        self.assertEqual(len(reporte["secciones"][0]["tablas"][0]["filas_anexo"]), 30)
        imagenes, errores = reporte_pdf.renderizar_graficos(reporte)
        interpretaciones = reporte_ejecutivo.interpretacion_contingencia(reporte, "Sin API")
        archivo = reporte_pdf.crear_pdf(
            reporte,
            {"compania": "Empresa", "proyecto": "Revisión", "objetivo": "Analizar ventas",
             "fecha_generacion": "01/12/2026", "responsable": "Analista", "fuentes": "ERP AREX",
             "periodo_analizado": "M.12–M.1", "incluir_indice": True,
             "incluir_metodologia": True, "incluir_anexos": True,
             "incluir_encabezado_pie": True, "incluir_numeracion": True,
             "orientacion": "auto", "tamano_papel": "A4"},
            interpretaciones, imagenes, errores,
        )
        self.assertTrue(archivo.startswith(b"%PDF-"))
        self.assertIn(b"AREX", archivo)
        self.assertGreater(len(archivo), 1500)

    def test_tabla_extensa_con_texto_largo_y_horizontal_genera_multiples_paginas(self):
        datos = pd.DataFrame({
            "Código": [f"SKU-{i}" for i in range(180)],
            "Descripción": [f"Descripción multilínea del producto {i} con contexto y observaciones operativas." for i in range(180)],
            "Cantidad": range(180), "Valor": [i * 12.5 for i in range(180)],
            "Proveedor": [f"Proveedor {i % 9}" for i in range(180)],
            "Estado": ["Disponible" if i % 2 else "Pendiente" for i in range(180)],
            "Familia": [f"Familia {i % 12}" for i in range(180)],
            "Clasificación ABC": ["A" if i % 3 == 0 else "B" for i in range(180)],
        })
        reporte = reporte_ejecutivo.preparar_reporte(
            {"secciones": {"Detalle": {
                "graficos": [],
                "tablas": [{"titulo": "Detalle de inventario", "datos": datos, "filas_total": len(datos)}],
            }}}, {}, {"Detalle": "Detalle amplio"}, "Detallada",
        )
        pdf = reporte_pdf.crear_pdf(
            reporte, {"compania": "Empresa", "proyecto": "Inventario", "objetivo": "Revisar"},
            reporte_ejecutivo.interpretacion_contingencia(reporte, "Sin Gemini"), {}, 0,
        )

        self.assertTrue(pdf.startswith(b"%PDF-"))
        cantidad_paginas = re.search(rb"/Count\s+(\d+)", pdf)
        self.assertIsNotNone(cantidad_paginas)
        self.assertGreater(int(cantidad_paginas.group(1)), 4)
        self.assertIn("Clasificación ABC", str(reporte["estadisticas"]))

    def test_graficos_repetidos_se_renderizan_una_sola_vez(self):
        reporte = reporte_ejecutivo.preparar_reporte(
            _colector_prueba(), {}, {"Ventas": "Ventas", "Inventario": "Inventario"}, "Analítica",
        )
        render = Mock(return_value=b"png-de-prueba")
        with patch.dict("sys.modules", {"vl_convert": SimpleNamespace(vegalite_to_png=render)}):
            imagenes, errores = reporte_pdf.renderizar_graficos(reporte)

        self.assertEqual(errores, 0)
        self.assertEqual(len(imagenes), 2)
        self.assertEqual(render.call_count, 1)

    def test_informe_con_varias_categorias_y_graficos_se_construye_completo(self):
        datos = pd.DataFrame({"Grupo": [f"G{i}" for i in range(12)], "Valor": range(12)})
        chart = alt.Chart(datos).mark_bar().encode(x="Grupo:N", y="Valor:Q")
        colector = {"secciones": {}}
        for indice in range(4):
            colector["secciones"][f"Categoría {indice}"] = {
                "graficos": [
                    {"titulo": f"Indicador {j}", "subtitulo": "Resumen medido", "chart": chart,
                     "datos": datos, "orientacion": "landscape" if j % 2 else "portrait"}
                    for j in range(2)
                ],
                "tablas": [],
            }
        categorias = {f"Categoría {indice}": "Análisis con datos" for indice in range(4)}
        reporte = reporte_ejecutivo.preparar_reporte(colector, {"skus": 12}, categorias, "Analítica")
        imagenes, errores = reporte_pdf.renderizar_graficos(reporte)
        interpretaciones = reporte_ejecutivo.interpretacion_contingencia(reporte, "IA no configurada")
        archivo = reporte_pdf.crear_pdf(
            reporte,
            {"compania": "Empresa", "proyecto": "Revisión extensa", "objetivo": "Revisar datos",
             "fecha_generacion": "28/11/2026 07:00"},
            interpretaciones, imagenes, errores,
        )
        self.assertTrue(archivo.startswith(b"%PDF-"))
        self.assertEqual(len(reporte["secciones"]), 4)
        self.assertGreater(len(archivo), 10_000)


class PruebasInterfazExportacion(unittest.TestCase):
    def test_boton_abre_configuracion_obligatoria_sin_perder_filtros(self):
        df = pd.DataFrame({
            "SKU": ["A", "B"], "Stock": [0, 8], "Mínimo": [4, 2], "Máximo": [20, 10],
            "Costo": [12.5, 8.0], "Proveedor": ["Proveedor 1", "Proveedor 2"],
            "Lead time": [7, 14], "Procedencia": ["Local", "Importado"],
            "Grupo": ["Grupo A", "Grupo A"], "M.12": [4, 2], "M.1": [7, 3],
        })
        app_path = Path(__file__).resolve().parents[1] / "streamlit_app.py"
        app = AppTest.from_file(str(app_path))
        app.session_state["df"] = df
        app.session_state["map_codigo"] = "SKU"
        app.session_state["map_stock"] = "Stock"
        app.session_state["map_minimo"] = "Mínimo"
        app.session_state["map_maximo"] = "Máximo"
        app.session_state["map_costo"] = "Costo"
        app.session_state["map_proveedor"] = "Proveedor"
        app.session_state["map_leadtime"] = "Lead time"
        app.session_state["map_procedencia"] = "Procedencia"
        app.session_state["map_grupo"] = "Grupo"
        app.session_state["map_ventas_ultimo"] = "M.12"
        app.session_state["map_ventas_actual"] = "M.1"
        app.session_state["categorias_dashboard"] = "Presentación"
        app.session_state["f_proc"] = ["Local"]

        with (
            patch.object(auth_session, "render_gate", return_value=True),
            patch.object(alertas, "render"),
            patch.object(arex_ui, "render"),
            patch.object(reporte_ejecutivo, "generar_interpretaciones", return_value=(None, "IA no configurada")),
            patch.object(reporte_pdf, "renderizar_graficos", return_value=({}, 0)) as renderizar,
            patch.object(reporte_pdf, "crear_pdf", return_value=b"%PDF-TEST") as crear_pdf,
        ):
            app.run(timeout=30)
            self.assertFalse(app.exception)
            colector = app.session_state["_arex_reporte_pdf_colector"]
            self.assertTrue(any(datos["graficos"] for datos in colector["secciones"].values()))
            app.button(key="arex_exportar_presentacion_pdf").click()
            app.run(timeout=30)
            self.assertFalse(app.exception)
            next(boton for boton in app.button if boton.label == "Cancelar").click()
            app.run(timeout=30)
            self.assertFalse(app.exception)
            self.assertFalse(app.session_state.get("_arex_reporte_pdf_dialogo", False))
            self.assertEqual(list(app.session_state["f_proc"]), ["Local"])
            app.button(key="arex_exportar_presentacion_pdf").click()
            app.run(timeout=30)
            app.text_input(key="arex_pdf_compania").set_value("Empresa de prueba")
            app.text_input(key="arex_pdf_proyecto").set_value("Proyecto de prueba")
            app.text_area(key="arex_pdf_objetivo").set_value("Revisar ventas e inventario")
            next(boton for boton in app.button if boton.label == "Generar PDF").click()
            app.run(timeout=30)
            self.assertFalse(app.exception)
            self.assertEqual(app.session_state["_arex_reporte_pdf_cache"]["pdf"], b"%PDF-TEST")
            metadatos = crear_pdf.call_args.args[1]
            self.assertEqual(metadatos["tamano_papel"], "A4")
            self.assertEqual(metadatos["orientacion"], "auto")
            self.assertTrue(metadatos["incluir_indice"])
            self.assertTrue(metadatos["incluir_fuentes_periodo"])
            next(boton for boton in app.button if boton.label == "Generar PDF").click()
            app.run(timeout=30)
            self.assertFalse(app.exception)
            self.assertEqual(renderizar.call_count, 1)
            self.assertEqual(crear_pdf.call_count, 1)

        self.assertFalse(app.exception)
        self.assertIn("Nombre de la compañía *", [item.label for item in app.text_input])
        self.assertIn("Nombre del proyecto *", [item.label for item in app.text_input])
        self.assertIn("Objetivo estratégico de la presentación *", [item.label for item in app.text_area])
        self.assertIn("Plantilla editorial", [item.label for item in app.selectbox])
        self.assertIn("Capítulos a incluir", [item.label for item in app.multiselect])
        self.assertIn("Público objetivo", [item.label for item in app.selectbox])
        self.assertIn("Enfoque analítico", [item.label for item in app.selectbox])
        self.assertIn("Orientación", [item.label for item in app.selectbox])
        self.assertIn("Incluir fuentes y período analizado", [item.label for item in app.checkbox])
        self.assertEqual(list(app.session_state["f_proc"]), ["Local"])


if __name__ == "__main__":
    unittest.main()