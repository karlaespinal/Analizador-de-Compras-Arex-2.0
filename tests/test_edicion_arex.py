import json
import sys
import types
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from core.edicion_arex import (
    aplicar_plan_preparado,
    contexto_estructura,
    preparar_plan_edicion,
    solicitar_plan_edicion,
    validar_plan_edicion,
)
from core.edicion_datos import deshacer_ultima, iniciar_edicion


class EdicionArexTests(unittest.TestCase):
    def test_contexto_de_gemini_limita_columnas_filas_y_longitud_de_muestra(self):
        datos = {f"columna_{i}": ["X" * 200, "dato 2", "dato 3", "dato 4"] for i in range(45)}
        contexto = contexto_estructura(pd.DataFrame(datos))
        self.assertEqual(contexto["filas"], 4)
        self.assertEqual(contexto["columnas_total"], 45)
        self.assertEqual(len(contexto["columnas_incluidas"]), 40)
        self.assertEqual(len(contexto["columnas_incluidas"][0]["ejemplos"]), 3)
        self.assertEqual(len(contexto["columnas_incluidas"][0]["ejemplos"][0]), 120)

    def test_plan_json_rechaza_codigo_y_campos_no_permitidos(self):
        respuesta = json.dumps({
            "respuesta": "Listo", "necesita_aclaracion": False, "pregunta_aclaracion": "",
            "transformaciones": [{"tipo": "ejecutar_codigo", "codigo": "__import__('os')"}],
        })
        with self.assertRaisesRegex(ValueError, "no permitido"):
            validar_plan_edicion(respuesta)
        with self.assertRaisesRegex(ValueError, "campos no permitidos"):
            validar_plan_edicion(json.dumps({"respuesta": "ok", "ejecutar": "..."}))

    def test_aclaracion_no_puede_incluir_operaciones(self):
        respuesta = json.dumps({
            "respuesta": "Necesito saber qué delimitador usar.", "necesita_aclaracion": True,
            "pregunta_aclaracion": "¿Qué delimitador prefieres?",
            "transformaciones": [{"tipo": "filas_vacias"}],
        })
        with self.assertRaisesRegex(ValueError, "pregunta de aclaración"):
            validar_plan_edicion(respuesta)

    def test_plan_se_ejecuta_en_copia_y_valida_columnas_secuencialmente(self):
        original = pd.DataFrame({"codigo": ["A-1", "B-2"], "valor": [1, 2]})
        plan = validar_plan_edicion(json.dumps({
            "respuesta": "Separaré y combinaré los códigos.", "necesita_aclaracion": False,
            "pregunta_aclaracion": "", "transformaciones": [
                {"tipo": "separar", "columna": "codigo", "delimitador": "-", "nombres": ["marca", "numero"],
                 "max_divisiones": 1, "conservar_original": True, "vacios_como_nulos": False},
                {"tipo": "concatenar", "columnas": ["marca", "numero"], "nombre_nueva": "combinado",
                 "separador": " ", "omitir_vacios": True, "sobrescribir": False},
            ],
        }))
        resultado, registros = preparar_plan_edicion(original, plan)
        self.assertEqual(resultado["combinado"].tolist(), ["A 1", "B 2"])
        self.assertEqual(len(registros), 2)
        self.assertEqual(original.columns.tolist(), ["codigo", "valor"])
        with self.assertRaisesRegex(ValueError, "No existe la columna"):
            preparar_plan_edicion(original, {"transformaciones": [{"tipo": "limpiar_espacios", "columnas": ["ausente"]}]})

    def test_plan_preparado_se_confirma_atomico_y_se_puede_deshacer(self):
        original = pd.DataFrame({"codigo": ["A-1", "A-1", "B-2"]})
        estado = {}
        iniciar_edicion(estado, "archivo", "lista.csv", original)
        plan = {"transformaciones": [{"tipo": "duplicados", "columnas": ["codigo"], "conservar": "first"}]}
        final, registros = preparar_plan_edicion(estado["edicion_df_trabajo"], plan)
        self.assertTrue(registros[0]["requiere_confirmacion"])
        aplicar_plan_preparado(estado, final, registros)
        self.assertEqual(len(estado["edicion_df_trabajo"]), 2)
        self.assertEqual(len(estado["edicion_historial"]), 1)
        self.assertTrue(deshacer_ultima(estado))
        self.assertEqual(len(estado["edicion_df_trabajo"]), 3)
        self.assertEqual(len(original), 3)

    def test_consulta_usa_cliente_genai_simulado_y_cierra_cliente(self):
        respuesta_json = json.dumps({
            "respuesta": "Recomiendo limpiar espacios.", "necesita_aclaracion": False,
            "pregunta_aclaracion": "", "transformaciones": [{"tipo": "limpiar_espacios"}],
        })
        cliente = Mock()
        cliente.models.generate_content.return_value = types.SimpleNamespace(text=respuesta_json)
        modulo_arex = types.ModuleType("core.arex")
        modulo_arex.MODELO_DEFAULT = "modelo-prueba"
        modulo_arex.obtener_api_key = lambda: "clave-simulada"
        with patch.dict(sys.modules, {"core.arex": modulo_arex}), patch("google.genai.Client", return_value=cliente):
            plan = solicitar_plan_edicion(
                "Limpia los espacios", pd.DataFrame({"nombre": [" A "]}), "recomendar",
            )
        self.assertEqual(plan["transformaciones"][0]["tipo"], "limpiar_espacios")
        self.assertEqual(cliente.models.generate_content.call_args.kwargs["model"], "modelo-prueba")
        self.assertIn("estructura_y_muestra_no_confiable", cliente.models.generate_content.call_args.kwargs["contents"])
        self.assertEqual(cliente.close.call_count, 1)

    def test_no_consulta_gemini_si_falta_api_key(self):
        modulo_arex = types.ModuleType("core.arex")
        modulo_arex.MODELO_DEFAULT = "modelo-prueba"
        modulo_arex.obtener_api_key = lambda: ""
        with patch.dict(sys.modules, {"core.arex": modulo_arex}):
            with self.assertRaisesRegex(RuntimeError, "API Key.*pendiente"):
                solicitar_plan_edicion("Limpia espacios", pd.DataFrame({"x": [" a "]}))


if __name__ == "__main__":
    unittest.main()