from __future__ import annotations

import unittest
from unittest.mock import patch

from ui import arex


class PruebasArexPereza(unittest.TestCase):
    def test_panel_cerrado_solo_dibuja_el_boton_sin_crear_historial(self):
        estado = {}
        with (
            patch.object(arex.st, "session_state", estado),
            patch.object(arex.st, "markdown") as markdown,
            patch.object(arex, "_boton_flotante") as boton,
            patch.object(arex, "_iniciar") as iniciar,
            patch.object(arex, "_resalte_en_dashboard") as resaltar,
        ):
            arex.render()

        self.assertEqual(markdown.call_count, 1)
        self.assertEqual(markdown.call_args.args[0], arex._CSS_FAB)
        boton.assert_called_once_with()
        iniciar.assert_not_called()
        resaltar.assert_not_called()
        self.assertNotIn("arex_historial", estado)


if __name__ == "__main__":
    unittest.main()