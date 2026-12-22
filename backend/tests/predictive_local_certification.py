"""Certificación sintética con infraestructura dedicada y preflight de la fase 7.2."""
import os
import subprocess
import sys
from time import perf_counter

from backend.tests.procurement_local_certification import ProcurementLab, lab

API = "/api/v1/dashboard/forecast/predictive"


class PredictiveLab(ProcurementLab):
    def _additional_setup(self):
        migration = lab.ROOT / "supabase/migrations/20261221000400_predictive_runs.sql"
        self._psql(migration.read_text(encoding="utf8"))

    def _extend_fixture(self, datasets):
        super()._extend_fixture(datasets)
        datasets["Historico"] = lab._csv_bytes(["SKU", "Unit", "Brand", *[f"M{i}" for i in range(12,0,-1)]],
            [["00-A", "pieza", "Grupo", *(["31"]*12)], ["00-B", "pieza", "Grupo", *(["10"]*12)]])

    def multi(self, source, digest):
        self.sales = source["Historico"]
        cfg = dict(model_id=self.model_id, version=1, source_id=self.sales, snapshot=digest, unit="pieza",
                   cutoff="2026-01-31", layout="wide", mapping=dict(codigo="SKU", unidad="Unit", marca="Brand"))
        linked = dict(cfg, source_id=source["Ventas"], layout="transactions", level="familia",
                      dimension_id=source["Artículos"], dimension_column="Family", cutoff="2026-02-28",
                      mapping=dict(codigo="SKU",fecha="SaleDate",cantidad="Qty",id="SaleID"))
        families = self._api("POST", API+"/preview", json=linked).json()["series"]
        assert len(families) == 2
        self._api("POST", API+"/runs", json=cfg, expected=(422,))
        preview = self._api("POST", API+"/preview", json=cfg).json()
        assert preview["series"][0]["labels"][0] == "2025-02"
        group = self._api("POST", API+"/runs", json=dict(cfg, confirmed=True, level="marca")).json()
        assert group["series"][0]["values"] == [41]*12
        run = self._api("POST", API+"/runs", json=dict(cfg, confirmed=True)).json()
        assert run["status"] == "ready" and run["series"][0]["method"] == "naive"
        assert abs(run["series"][0]["total"] - (62+31/30)) < 1e-8
        print("PASS ejecución", run["preparation_ms"], run["persistence_ms"], run["series"][0]["timings_ms"])
        self.saved = run
        self._api("GET", API+"/runs/"+run["run_id"], company_id=lab.OTHER_COMPANY_ID, expected=(403,404))
        self._api("GET", API+"/runs/"+run["run_id"], company_id=None, expected=(404,))
        plan = dict(source_type="published_model", model_id=self.model_id, model_version=1,
                    expected_snapshot_sha256=digest, source_id=source["Plan"], company_id=lab.MAIN_COMPANY_ID,
                    mapping=dict(codigo="SKU", stock="Stock", venta_prom="Demand", costo="Cost",
                                 min_pedido_proveedor="MOQ", multiplo_proveedor="Pack"),
                    confirmar_diagnostico=True,
                    config=dict(forecast_id=run["run_id"], fecha_corte="2026-01-31", unidad="pieza", moneda="USD"))
        path = "/api/v1/projected"
        self._api("POST", path+"/calculate", json=plan, expected=(422,))
        plan["confirmar_pronostico"] = True
        for mismatch in (dict(unidad="kg"),dict(leadtime=31),dict(fecha_corte="2026-02-28"),
                         dict(forecast_id=group["run_id"])):
            self._api("POST", path+"/calculate", json=dict(plan,config={**plan["config"],**mismatch}), expected=(422,))
        second = self._api("GET", path+f"/published-models/{self.model_id}/versions/2").json()
        self._api("POST", path+"/calculate", json=dict(plan,model_version=2,
                  expected_snapshot_sha256=second["model"]["snapshot_sha256"]), expected=(422,))
        for factor in (1, 1.5):
            plan["config"]["factor_demanda"] = factor
            result = self._api("POST", path+"/calculate", json=plan).json()
            url = path+"/results/"+result["result_id"]
            row = self._api("POST", url+"/query", json={}).json()["records"][0]
            assert row["Stock actual"] == 5 and row["Demanda base antes del pronóstico"] == 30
            assert abs(row["Venta promedio mensual"]-factor*(62+31/30)/2) < 1e-7
            assert row["Sugerido de compra"] == (42 if factor == 1 else 60)
        print("PASS escenarios e incompatibilidades")
        return super().multi(source,digest)

    def _after_restart(self):
        start = perf_counter()
        restored = self._api("GET",API+"/runs/"+self.saved["run_id"]).json()
        assert restored["series"] == self.saved["series"] and not restored["latest"]
        print("PASS recuperación ms",round((perf_counter()-start)*1000,2))
        assert len(self._api("GET", API+f"/runs?model_id={self.model_id}&version=1").json()) == 2

        # Solo después de probar el rechazo, habilitar el segundo ámbito de prueba.
        self._psql(f"""insert into public.empresa_usuarios(empresa_id,usuario_id,rol_id,activo)
            select '{lab.OTHER_COMPANY_ID}'::uuid,'{self.owner_id}'::uuid,id,true
            from public.roles where codigo='analista'""")
        self._api("GET", API+"/runs/"+self.saved["run_id"], company_id=lab.OTHER_COMPANY_ID, expected=(404,))
        lab.validate_local_test_targets(auth_url=lab.SUPABASE_URL, database_url=self.dsn, app_url=lab.APP_URL)
        env = dict(os.environ, AREX_CONSOLIDATION_INTEGRATION_TESTS="1",
                   AREX_CONSOLIDATION_TEST_DATABASE_URL=self.dsn,
                   AREX_CONSOLIDATION_TEST_OWNER_ID=self.owner_id,
                   AREX_CONSOLIDATION_TEST_COMPANY_ID=lab.MAIN_COMPANY_ID,
                   AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID=lab.OTHER_COMPANY_ID)
        subprocess.run([sys.executable, "-m", "pytest", "-q", "--tb=short",
                        "backend/tests/test_consolidation_postgres_integration.py"],
                       cwd=lab.ROOT, env=env, timeout=180, check=True)

    def _predictive_browser(self, page):
        page.evaluate("""async ([token,company]) => {
            sessionStorage.setItem('arex-active-company',company)
            const mod = await import('/js/modules/dashboard.js')
            mod.renderDashboard(document.querySelector('main'),token)
        }""", [self.access_token,lab.MAIN_COMPANY_ID])
        page.locator('[name="dashboard-source-mode"]').select_option("predictive")
        for field,value in (("model",self.model_id),("version","1"),("source",self.sales),
                            ("layout","wide"),("codigo","SKU"),("unidad","Unit")):
            page.locator(f'[name="predict-{field}"]').select_option(value)
        page.locator('[name="predict-cutoff"]').fill("2026-01-31")
        page.locator('[name="predict-unit"]').fill("pieza")
        page.get_by_text("Previsualizar series",exact=True).click()
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_text("Confirmar y guardar pronóstico",exact=True).click()
        page.get_by_text("Pronóstico guardado · ready",exact=True).wait_for()
        page.locator('[name="predict-series"]').select_option("1")
        page.evaluate("async () => (await import('/js/modules/dashboard.js')).disposeDashboard()")
        print("PASS Dashboard predictivo en Chromium")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Se requieren aserciones activas.")
    PredictiveLab().run()
