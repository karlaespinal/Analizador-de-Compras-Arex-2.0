from __future__ import annotations

import unittest
from unittest.mock import patch

from ui import en_vivo


class PruebasSondeoEnVivo(unittest.TestCase):
    def test_sondeo_solo_con_pestana_abierta_y_fuente_sql_completa(self):
        engine = object()
        estado = {
            "_app_tab_en_vivo_abierta": True,
            "live_tipo_fuente": "Base de datos",
            "live_motor": "principal",
            "live_tabla": "ventas",
            "bd_engines": {"principal": engine},
        }
        with patch.object(en_vivo.st, "session_state", estado):
            self.assertTrue(en_vivo._sondeo_sql_activo())
            estado["_app_tab_en_vivo_abierta"] = False
            self.assertFalse(en_vivo._sondeo_sql_activo())
            estado["_app_tab_en_vivo_abierta"] = True
            estado["live_tipo_fuente"] = "Excel / CSV"
            self.assertFalse(en_vivo._sondeo_sql_activo())
            estado["live_tipo_fuente"] = "Base de datos"
            estado["bd_engines"] = {}
            self.assertFalse(en_vivo._sondeo_sql_activo())


if __name__ == "__main__":
    unittest.main()