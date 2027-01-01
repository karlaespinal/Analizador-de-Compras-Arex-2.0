"""Browser smoke test for the native modules. All Google and API calls stay synthetic."""
from pathlib import Path
import re
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2] / "frontend/native"
ORIGIN = "https://local.test"
PICKER = """
window.google = {}
window.gapi = {load(_, opts){opts.callback()}}
class Builder {
  setIncludeFolders(){return this} setSelectFolderEnabled(){return this} setMimeTypes(){return this}
  setAppId(){return this} setDeveloperKey(){return this} setOAuthToken(){return this}
  setOrigin(){return this} setLocale(){return this} addView(){return this}
  setCallback(cb){this.cb=cb;return this} build(){return this}
  setVisible(){this.cb({action:'picked',docs:[{id:'file'}]})}
}
window.google.picker = {ViewId:{DOCS:'docs'}, Action:{PICKED:'picked'}, PickerBuilder:Builder, DocsView:Builder}
"""


def test_native_drive():
    playwright = pytest.importorskip("playwright.sync_api")
    styles = re.findall(r'<link rel="stylesheet" href="./css/[^"]+">', (ROOT/"index.html").read_text("utf-8"))
    html = '<html><head>' + ''.join(styles) + '</head><body><main></main></body></html>'
    config = dict(origin=ORIGIN, connected=False, sources=[], client_id="client", project="123", picker_key="public")
    consent = []
    source = dict(id="link", name="Libro", sheet="Ventas", version="1", selection="A1:C2", header_row=1,
                  refresh_minutes=5, checked_at="2026-01-01")
    data = dict(dataset_id="data", filename="Libro", columns=["Fecha","SKU","Cantidad"], rows=1, version=0,
                sheets=[], header_row=1, selected_sheet="Ventas", mapping={"codigo":"SKU"},
                preview=[dict(Fecha="2026-01-01", SKU="X10", Cantidad=5)], provenance={"drive":source})
    errors, writes = [], []

    def serve(route):
        request = route.request
        url = urlparse(request.url)
        if url.hostname == "accounts.google.com":
            return route.fulfill(content_type="text/html",body="<script>location.replace('https://local.test/return')</script>")
        if url.hostname == "apis.google.com":
            return route.fulfill(content_type="text/javascript", body=PICKER)
        if url.hostname != "local.test":
            return route.abort()
        if url.path == "/return":
            return route.fulfill(content_type="text/html",body="""<script>
                new BroadcastChannel('arex-google-return').postMessage('finish')
                window.close()</script>""")
        if url.path == "/":
            return route.fulfill(content_type="text/html", body=html)
        file = ROOT/url.path[1:]
        if file.is_file() and file.suffix in (".js", ".css"):
            return route.fulfill(path=file, content_type="text/javascript" if file.suffix==".js" else "text/css")
        path = url.path.removeprefix("/api/v1/")
        if path == "companies/context":
            return route.fulfill(json={"companies":[{"id":"lab","role_code":"analista"}]})
        if path == "related-tables/connections":
            return route.fulfill(json=[])
        if path == "space":
            return route.fulfill(json=dict(summary=dict(quota=10**9,used=0,reserved=0,warning=80,critical=95,
                                 trash_days=7),can_write=True,storage_configured=True,sources=[]))
        if path.startswith("drive"):
            assert request.headers["x-arex-company"] == "lab"
            assert request.headers["x-requested-with"] == "XMLHttpRequest"
        if path == "drive":
            return route.fulfill(json=config)
        if path == "integrations/google/status":
            if config.get("restricted"):
                return route.fulfill(json={"enabled":False,"status":"disabled"})
            return route.fulfill(json=dict(enabled=True,origin=ORIGIN,status="connected" if config["connected"] else "available"))
        if path == "integrations/google/connect":
            consent.append(request.headers.get("x-arex-google-consent"))
            return route.fulfill(json=dict(authorization_url="https://accounts.google.com/lab"))
        if path == "integrations/google/finish":
            config["connected"]=True
            return route.fulfill(json={"connected":True})
        if path == "integrations/google/picker-token":
            return route.fulfill(json={"access_token":"short-token"})
        if path == "drive/inspect":
            return route.fulfill(json=dict(name="Libro", version="1", native=True, sheets=["Ventas"]))
        if path == "drive/preview":
            assert request.post_data_json["selection"] == "A1:C2"
            return route.fulfill(json=data)
        if path == "drive/open":
            assert request.post_data_json["link"]
            config["sources"].append(source)
            return route.fulfill(json=data)
        if path == "drive/sources/link":
            writes.append(request.post_data_json)
            return route.fulfill(status=204)
        if path == "drive/sources/link/open" and request.post_data_json.get("current"):
            return route.fulfill(status=409,json={"detail":"Cambio de esquema"})
        if path in ("drive/sources/link/open","data/metadata/data"):
            return route.fulfill(json=data)
        if path == "dashboard/analysis":
            return route.fulfill(json={"categories":{},"warnings":[]})
        if path == "data/sources":
            return route.fulfill(json={"sources":[]})
        return route.fulfill(json={})

    with playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium for Playwright")
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(4500)
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.context.route("**/*",serve)
        page.goto(ORIGIN)
        page.evaluate("""async () => {
          const {loadCompanyContext}=await import('/js/services/company-context.js')
          await loadCompanyContext('demo','demo')
          const ds=await import('/js/services/active-dataset.js')
          ds.setDatasetOwner('demo')
          window.show=async (module,name)=>{
            window.disposePrevious?.()
            const mod=await import('/js/modules/'+module+'.js')
            window.disposePrevious=mod['dispose'+name]
            // As in renderAppShell, late renders must only affect the detached previous page.
            const main=document.createElement('main')
            document.querySelector('main').replaceWith(main)
            mod['render'+name](main,'demo')
          }
          window.AREX_CONFIG={googleConnector:false,googleOwnerPilot:true,legalDocuments:true}
          const {googleIntegration}=await import('/js/modules/google-drive.js')
          googleIntegration(document.querySelector('main'),'demo')
        }""")

        def click(label):
            page.get_by_role("button",name=label,exact=True).click()

        def expand():
            page.locator(".drive-panel summary").click()
            page.locator(".drive-panel[open]").wait_for()

        click("Conectar cuenta")
        page.get_by_role("dialog").wait_for()
        click("Cancelar")
        assert not consent and not config["connected"] and len(page.context.pages) == 1
        click("Conectar cuenta")
        click("Continuar con Google")
        try:
            page.get_by_role("button",name="Reconectar").wait_for()
        except playwright.TimeoutError:
            pytest.fail(str((errors,page.locator("main").inner_text(),[p.url for p in page.context.pages])))
        page.evaluate("window.show('data-lineal','DataLineal')")
        expand()
        click("Elegir archivos de Drive")
        page.locator('[name=drive-range]').fill("a1:c2")
        click("Vista previa")
        page.locator(".drive-panel").get_by_text("X10").wait_for()
        click("Vincular y abrir")
        page.get_by_text("Las ediciones locales",exact=False).wait_for()
        expand()
        click("Guardar asignación de columnas")
        page.get_by_text("Configuración guardada.").wait_for()
        click("Actualizar datos")
        page.get_by_text("La tabla anterior se conserva.",exact=False).wait_for()
        assert writes[0]["mapping"]["codigo"] == "SKU"
        for module, name, destination in (("workspace","Space","Datos Lineal"),("projected","Projected","Proyectado"),
                                          ("live","Live","En vivo"),("dashboard","Dashboard","Dashboard")):
            if module == "live":
                with page.expect_response("**/related-tables/connections") as connections:
                    page.evaluate("args=>window.show(...args)",[module,name])
                connections.value.finished()
            else:
                page.evaluate("args=>window.show(...args)",[module,name])
            if module == "dashboard":
                page.locator('[name=dashboard-source-mode]').select_option("drive")
            if module == "workspace":
                page.locator(".drive-panel--library[open]").wait_for()
            else:
                expand()
            label = "Abrir en " + destination
            page.get_by_role("button",name=label,exact=True).wait_for()
            if module != "workspace":
                click(label)
                page.get_by_text("Google Drive · Libro",exact=False).first.wait_for()
        page.locator("#dashboard-tab-resumen").wait_for()
        expand()
        click("Guardar vista del Dashboard")
        page.get_by_text("Configuración guardada.").wait_for()
        page.locator(".drive-panel[open]").wait_for()
        assert writes[-1]["dashboard"]["tab"] == "resumen"
        click("Actualizar datos")
        page.get_by_text("Se conservan los últimos indicadores válidos.",exact=False).wait_for()
        assert consent == ["drive-read-v1"]
        assert "short-token" not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
        config["restricted"]=True
        with page.expect_response(lambda r: r.url.endswith("/google/status")):
            page.evaluate("""async () => {
              const mod=await import('/js/modules/google-drive.js')
              const main=document.createElement('main')
              document.querySelector('main').replaceWith(main)
              mod.googleIntegration(main,'other')
              mod.drivePanel(main,'other','Datos Lineal',()=>{})
            }""")
        assert not page.locator(".drive-settings").is_visible()
        assert not page.locator(".drive-panel").is_visible()
        assert not errors
        browser.close()
