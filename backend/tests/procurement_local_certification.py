"""Ejecutar como módulo independiente. Sólo crea empresas de prueba nuevas."""
import os
import subprocess
import time
from uuid import uuid4

from playwright.sync_api import sync_playwright

from backend.tests import model_registry_local_certification as lab


class ProcurementLab(lab.ModelRegistryCertification):
    def _api(self, method, path, *, company_id="fixture", **kwargs):
        if path.endswith("/sources") and len(kwargs.get("files", [])) > 10:
            import json
            files = kwargs.pop("files")
            selections = json.loads(kwargs.pop("data")["selections"])
            sources = {}
            for start in range(0, len(files), 10):
                batch = [dict(item, file_index=i) for i, item in enumerate(selections[start:start+10])]
                response = self._api(method, path, files=files[start:start+10],
                                     data={"selections": json.dumps(batch)}, **kwargs)
                sources.update({item["source_id"]: item for item in response.json()["sources"]})
            return lab.httpx.Response(201, json={"sources": list(sources.values())})
        return super()._api(method, path, company_id=lab.MAIN_COMPANY_ID if company_id == "fixture" else company_id,
                            **kwargs)

    def _extend_fixture(self, datasets):
        datasets["Plan"] = lab._csv_bytes(
            ["SKU", "Stock", "Demand", "MOQ", "Pack", "Cost", "Supplier"],
            [["00-A", "5", "30", "40", "6", "2", "P1"], ["00-B", "80", "10", "5", "1", "4", "P2"]])

        datasets["Cortes"] = lab._csv_bytes(["SKU", "Warehouse", "Stock", "Snapshot"],
            [["00-A", "A", "2", "2026-03-31"], ["00-A", "B", "3", "2026-03-31"], ["00-A", "A", "99", "2026-02-28"]])
        datasets["Consumo"] = lab._csv_bytes(["SKU", "Date", "Qty"],
            [["00-A", "2026-01-15", "30"], ["00-A", "2026-02-15", "30"], ["00-A", "2026-03-15", "30"]])
        datasets["Ordenes"] = lab._csv_bytes(["SKU", "PO", "Line", "Ordered", "Received", "Status"],
            [["00-A", "P1", "L1", "11", "4", "partial"], ["00-A", "P2", "L2", "80", "0", "cancelled"]])
        datasets["Envios"] = lab._csv_bytes(["SKU", "PO", "Line", "Qty"], [["00-A", "P1", "L1", "5"]])

    def multi(self, source, digest):
        def feed(name, **fields):
            return {"source_id": source[name], "fields": fields}
        feeds = dict(
            articulos=feed("Plan", codigo="SKU", proveedor="Supplier", costo="Cost",
                           min_pedido_proveedor="MOQ", multiplo_proveedor="Pack"),
            proveedores=feed("Proveedores", proveedor="SupplierID", nombre="SupplierName"),
            ventas=feed("Consumo", codigo="SKU", fecha="Date", cantidad="Qty"),
            ordenes=feed("Ordenes", codigo="SKU", orden="PO", linea="Line", ordenada="Ordered",
                         recibida="Received", estado="Status"),
            envios=feed("Envios", codigo="SKU", orden="PO", linea="Line", transito="Qty"))
        payload = dict(source_type="published_model", model_id=self.model_id, model_version=1,
                       source_id=source["Cortes"], expected_snapshot_sha256=digest, company_id=lab.MAIN_COMPANY_ID,
                       mapping=dict(codigo="SKU", almacen="Warehouse", stock="Stock", fecha_snapshot="Snapshot"),
                       config=dict(unidad="ud", moneda="USD", hist=3, leadtime=10, feeds=feeds,
                                   confirmar_granularidad_aditiva=True, politica_snapshot="exact_cutoff", fecha_corte="2026-03-31"))
        base = "/api/v1/projected"
        self._api("POST", base + "/calculate", json=payload, expected=(422,))
        start = time.perf_counter()
        result = self._api("POST", base + "/calculate", json=dict(payload, confirmar_diagnostico=True)).json()
        print("PASS seis fuentes", round((time.perf_counter()-start)*1000), "ms")
        url = base + "/results/" + result["result_id"]
        row = self._api("POST", url + "/query", json={}).json()["records"][0]
        assert row["Disponibilidad proyectada"] == 12 and row["Necesidad antes de múltiplos"] == 30
        change = dict(code="00-A", quantity=43, revision=0, reason="Revisión local", confirmed=True)
        assert self._api("POST", url + "/adjust", json=change).json()["adjusted"] == 48
        self._api("POST", url + "/adjust", json=change, expected=(409,))
        return self._api("POST", url + "/plans?revision=1").json()["plan_id"]

    def _predictive_browser(self, page):
        pass

    def browser(self, sid):
        lab.validate_local_test_targets(auth_url=lab.SUPABASE_URL, database_url=self.dsn, app_url=lab.APP_URL)
        blocked = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(service_workers="block")
            page = context.new_page()

            def route_request(route):
                url = route.request.url
                if not url.startswith(lab.APP_URL + "/") or not lab.browser_request_allowed(
                    url, route.request.all_headers(), app_url=lab.APP_URL, auth_url=lab.SUPABASE_URL
                ):
                    blocked.append(lab.sanitize_destination(url))
                    return route.abort()
                if url == lab.APP_URL + "/":
                    return route.fulfill(content_type="text/html", body="<main></main>")
                if url == lab.APP_URL + "/config.js":
                    return route.abort()
                route.continue_()

            context.route("**/*", route_request)
            page.set_default_timeout(12000)
            page.goto(lab.APP_URL + "/")
            self._predictive_browser(page)
            page.evaluate("""async ([token,company]) => {
                sessionStorage.setItem('arex-active-company',company)
                const mod = await import('/js/modules/projected.js')
                mod.renderProjected(document.querySelector('main'), token)
            }""", [self.access_token, lab.MAIN_COMPANY_ID])
            page.get_by_text("Modelo publicado", exact=True).first.click()
            page.locator('[name="published-model"]').select_option(self.model_id)
            page.locator('[name="published-model-version"]').select_option("1")
            page.locator('[name="published-model-source"]').select_option(sid)
            for key, col in (("codigo", "SKU"), ("stock", "Stock"), ("venta_prom", "Demand"),
                             ("min_pedido_proveedor", "MOQ"), ("multiplo_proveedor", "Pack")):
                page.locator(f'[name="{key}"]').first.select_option(col)
            page.on("dialog", lambda dialog: dialog.accept())
            page.get_by_text("Calcular sugeridos", exact=True).click()
            page.get_by_text("Guardar revisión", exact=True).wait_for()
            page.locator("tbody").get_by_text("00-A", exact=True).first.wait_for()
            page.get_by_text("Explicar o ajustar un artículo de esta página", exact=True).click()
            page.locator('[name="review-quantity"]').fill("43")
            page.locator('[name="review-reason"]').fill("Ajuste verificado")
            with page.expect_response(lambda r: r.url.endswith("/adjust")) as change:
                page.get_by_text("Confirmar ajuste", exact=True).click()
            assert change.value.json()["adjusted"] == 48
            page.locator("tbody").get_by_text("Ajuste verificado", exact=True).first.wait_for()
            page.get_by_text("Guardar revisión", exact=True).click()
            page.get_by_text("Revisión guardada", exact=False).first.wait_for()
            assert not blocked, blocked
            browser.close()
        print("PASS Chromium con módulo nativo autenticado, solo loopback")

    def _additional_setup(self):
        pass

    def _after_restart(self):
        pass

    def run(self):
        self._preflight()
        if os.environ.get("DOCKER_HOST") or not subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True
        ).strip().startswith("npipe://"):
            raise RuntimeError("Docker debe usar el pipe local de Windows.")
        os.environ.update(PYTHON_DOTENV_DISABLED="1", NO_PROXY="127.0.0.1,localhost")
        self._verify_local_stack(infrastructure_only=True)
        lab.MAIN_COMPANY_ID, lab.OTHER_COMPANY_ID = str(uuid4()), str(uuid4())
        self._psql((lab.ROOT / "supabase/migrations/20261221000300_procurement_plans.sql").read_text(encoding="utf8"))
        self._additional_setup()
        ids = (lab.MAIN_COMPANY_ID, lab.OTHER_COMPANY_ID)
        self._psql("insert into public.empresas(id,nombre,pais) values " +
                   ",".join(f"('{uid}','AREX-73-{uid}','Prueba')" for uid in ids))
        try:
            self._create_identity_and_login()
            self._start_server()
            self._login()
            source = self._create_project_and_sources()
            self._configure_relationships(source)
            self._run_pipeline(source)
            self._configure_catalog_and_model(source)
            self._save_and_publish()
            base = "/api/v1/projected"
            path = base + f"/published-models/{self.model_id}/versions/"
            before = self._api("GET", path + "1").json()["model"]["snapshot_sha256"]
            revised = self.multi(source, before)
            for version in (1, 2):
                digest = self._api("GET", path + str(version)).json()["model"]["snapshot_sha256"]
                payload = dict(source_type="published_model", model_id=self.model_id, model_version=version,
                               source_id=source["Plan"], company_id=ids[0], expected_snapshot_sha256=digest,
                               mapping=dict(codigo="SKU", stock="Stock", venta_prom="Demand", costo="Cost",
                                            proveedor="Supplier", min_pedido_proveedor="MOQ", multiplo_proveedor="Pack"),
                               config=dict(unidad="pieza", moneda="USD", fecha_corte="2026-01-31"))
                assert self._api("POST", base + "/validate", json=payload).json()["valid"]
                start = time.perf_counter()
                result = self._api("POST", base + "/calculate", json=dict(payload, confirmar_diagnostico=True)).json()
                assert result["summary"]["suggested_units"] == 42, result["summary"]
                print("PASS cálculo v", version, round((time.perf_counter()-start)*1000), "ms")
                url = base + "/results/" + result["result_id"] + "/plans?revision="
                self._api("POST", url + "1", expected=(409,))
                if version == 1:
                    plan = self._api("POST", url + "0").json()["plan_id"]
            saved = base + "/plans/" + plan
            comparison = self._api("GET", saved + "?compare=" + result["result_id"]).json()
            assert comparison["changes"][0]["Sugerido de compra"] == 0
            self._api("GET", saved, company_id=ids[1], expected=(403, 404))
            self._api("GET", saved, company_id=None, expected=(404,))
            assert self._api("GET", path + "1").json()["model"]["snapshot_sha256"] == before
            self.client.close()
            self._stop_server()
            self._start_server()
            self._login()
            record = self._api("GET", saved).json()
            assert record["metadata"]["snapshot_sha256"] == before
            assert record["records"][0]["Sugerido original"] == 42
            adjusted = self._api("GET", base + "/plans/" + revised).json()["records"][0]
            assert [adjusted[key] for key in ("Sugerido original", "Cantidad manual", "Cantidad ajustada")] == [42, 43, 48]
            assert self._api("GET", base + "/plans?model_id=" + self.model_id).json()[0]["version"] == 1
            print("PASS PostgreSQL, aislamiento, versiones y reinicio")
            self._after_restart()
            self.browser(source["Plan"])
        finally:
            try:
                self.cleanup()
            finally:
                for uid in ids:
                    assert self._psql(f"delete from public.empresas where id='{uid}' and nombre='AREX-73-{uid}' returning id") == uid
                print("PASS limpieza de las dos empresas temporales")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Se requieren aserciones activas.")
    ProcurementLab().run()
