import ast
import json
from pathlib import Path
import subprocess
import unittest
from urllib.parse import quote


AREX_MODULE = Path(__file__).parents[1] / "ui" / "arex.py"
BROWSERS = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
)
BROWSER = next((ruta for ruta in BROWSERS if ruta.is_file()), None)


def _constante_cadena(nombre: str) -> str:
    modulo = ast.parse(AREX_MODULE.read_text(encoding="utf-8"))
    for nodo in modulo.body:
        if isinstance(nodo, ast.Assign) and any(
            isinstance(destino, ast.Name) and destino.id == nombre
            for destino in nodo.targets
        ):
            return ast.literal_eval(nodo.value)
    raise AssertionError(f"No se encontró la constante {nombre}")


class TestArexFlotante(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.css = _constante_cadena("CSS")
        cls.script = _constante_cadena("_SCROLL_JS")

    def test_oculta_el_boton_inferior_solo_con_el_panel_abierto(self) -> None:
        self.assertIn(".stApp:has(.st-key-arex_panel) .st-key-arex_fab", self.css)
        self.assertIn("display: none !important", self.css)

    def test_arrastre_usa_pointer_events_solo_desde_la_cabecera(self) -> None:
        for evento in ("pointerdown", "pointermove", "pointerup", "pointercancel"):
            self.assertIn(f"'{evento}'", self.script)
        self.assertIn("event.target.closest('.arex-head')", self.script)
        self.assertIn("event.preventDefault()", self.script)

    def test_arrastre_no_intercepta_controles_interactivos(self) -> None:
        self.assertIn(
            "button, a, input, textarea, select, [role=\"button\"], "
            "[contenteditable=\"true\"], [tabindex]:not([tabindex=\"-1\"])",
            self.script,
        )

    def test_posicion_se_limita_y_se_persiste_entre_reruns(self) -> None:
        for fragmento in (
            "sessionStorage",
            "arex-panel-position-v1",
            "viewport.left + viewport.width - width - margin",
            "viewport.top + viewport.height - height - margin",
            "win.visualViewport",
            "win.visualViewport.addEventListener('resize'",
            "panel.style.left",
            "panel.style.top",
            "panel.style.right = 'auto'",
            "panel.style.bottom = 'auto'",
            "win.addEventListener('resize'",
            "doc.__arexDragHandlersRegistered",
        ):
            self.assertIn(fragmento, self.script)

    @unittest.skipUnless(BROWSER, "No hay Chrome ni Edge instalado para la prueba de navegador")
    def test_arrastre_en_viewports_de_escritorio_y_movil(self) -> None:
        codigo = self.script.strip().removeprefix("<script>").removesuffix("</script>").strip()
        codigo_json = json.dumps(codigo)
        pagina = f"""<!doctype html>
<meta charset="utf-8">
<style>
html, body {{ margin: 0; width: 100%; height: 100%; }}
.st-key-arex_panel {{ position: fixed; right: 24px; bottom: 24px; width: 210px; height: 180px; }}
.arex-head {{ height: 50px; }}
#close {{ position: absolute; top: 0; right: 0; }}
</style>
<div class="stApp">
  <div class="st-key-arex_panel" id="panel">
    <div class="arex-head" id="header">Arex</div>
    <button id="close">Cerrar</button>
  </div>
  <div class="st-key-arex_msgs"></div>
</div>
<script>
var arexSessionData = {{}};
Object.defineProperty(window, 'sessionStorage', {{ configurable: true, value: {{
  getItem: function (key) {{ return arexSessionData[key] || null; }},
  setItem: function (key, value) {{ arexSessionData[key] = String(value); }}
}} }});
</script>
<script>{codigo}</script>
<script>
(function () {{
  try {{
    var panel = document.getElementById('panel');
    var boton = document.getElementById('close');
    var cabecera = document.getElementById('header');
    var rect = panel.getBoundingClientRect();
    boton.dispatchEvent(new PointerEvent('pointerdown', {{ bubbles: true, button: 0, pointerId: 7, clientX: rect.left + 5, clientY: rect.top + 5 }}));
    document.dispatchEvent(new PointerEvent('pointermove', {{ bubbles: true, pointerId: 7, clientX: rect.left + 45, clientY: rect.top + 45 }}));
    if (panel.style.left || panel.style.top) throw new Error('El botón de cierre inició el arrastre');
    cabecera.dispatchEvent(new PointerEvent('pointerdown', {{ bubbles: true, button: 0, pointerId: 8, clientX: rect.left + 20, clientY: rect.top + 20 }}));
    document.dispatchEvent(new PointerEvent('pointermove', {{ bubbles: true, pointerId: 8, clientX: rect.left - 20, clientY: rect.top - 20 }}));
    document.dispatchEvent(new PointerEvent('pointerup', {{ bubbles: true, pointerId: 8 }}));
    var left = parseFloat(panel.style.left);
    var top = parseFloat(panel.style.top);
    if (!Number.isFinite(left) || !Number.isFinite(top)) throw new Error('No se aplicó la posición arrastrada');
    if (panel.style.right !== 'auto' || panel.style.bottom !== 'auto') throw new Error('No se desactivaron los anclajes originales');
    if (left < 12 || top < 12 || left + panel.offsetWidth > innerWidth - 11 || top + panel.offsetHeight > innerHeight - 11) throw new Error('El panel salió del viewport');
    var guardado = JSON.parse(sessionStorage.getItem('arex-panel-position-v1'));
    if (!guardado || guardado.left !== left || guardado.top !== top) throw new Error('No se guardó la posición al soltar');
    var nuevoPanel = document.createElement('div');
    nuevoPanel.id = 'panel';
    nuevoPanel.className = 'st-key-arex_panel';
    nuevoPanel.innerHTML = '<div class="arex-head" id="header">Arex</div><button id="close">Cerrar</button>';
    panel.parentNode.replaceChild(nuevoPanel, panel);
    window.eval({codigo_json});
    panel = document.getElementById('panel');
    if (parseFloat(panel.style.left) !== left || parseFloat(panel.style.top) !== top) throw new Error('No se restauró la posición tras el rerun');
    document.documentElement.dataset.testResult = 'passed';
  }} catch (error) {{
    document.documentElement.dataset.testResult = 'failed';
    document.body.textContent = String(error);
  }}
}})();
</script>"""

        for ancho, alto in ((1280, 900), (390, 844)):
            with self.subTest(viewport=(ancho, alto)):
                url = "data:text/html;charset=utf-8," + quote(pagina)
                resultado = subprocess.run(
                    [
                        str(BROWSER), "--headless", "--disable-gpu", "--no-sandbox",
                        "--no-first-run", f"--window-size={ancho},{alto}",
                        "--virtual-time-budget=1000", "--dump-dom", url,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(resultado.returncode, 0, resultado.stderr)
                self.assertIn('data-test-result="passed"', resultado.stdout, resultado.stdout)


if __name__ == "__main__":
    unittest.main()