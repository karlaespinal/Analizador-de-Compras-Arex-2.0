"""Aceptación F3 en memoria, sin claves de proveedores ni proyectos reales."""
from decimal import Decimal
from uuid import uuid4

import pandas as pd
import pytest

from backend.api.routes import arex
from backend.services.arex_agent import policy, sales_analysis
from backend.services.consolidation import projects
from backend.services.consolidation.storage import semantic_fingerprint
from backend.tests.test_arex_project_preview import project_browser, qa, read, sample, send, setup_project
from backend.tests.test_arex_working_copy import approve, composite, preview

GOAL = "Indicadores de ventas"


def transactions():
    # Un registro posterior al corte, dos comparativos y cuatro artículos en marzo.
    sales = pd.DataFrame({
        "Venta_ID": list(range(8)), "Articulo_ID": ["001", "002", "003", "004", "001", "001", "002", "001"],
        "Venta_Neta": [20, 30, 50, 100, 40, 50, 25, 400],
        "Costo_Venta": [10, 15, 25, 10, 40, 40, 20, 300],
        "Moneda": ["USD"] * 8,
        "Fecha": ["2025-03-10"] * 4 + ["2025-02-10", "2024-03-10", "2025-02-11", "2025-03-12"],
        "Cliente": ["DATO_PRIVADO"] * 8,
    })
    master = pd.DataFrame({"Articulo_ID": ["001", "002", "003", "004"], "Familia": ["A", "A", "B", "C"]})
    return sales, master


def result(client, ref, **options):
    payload = read(send(client, ref, GOAL, **options))
    assert payload["status"] == "ready", payload["summary"]
    return payload["analysis"]


def test_reconcile_filtered_totals_three_bases_and_comparisons(qa, monkeypatch):
    user, client = qa
    data = transactions()
    before = [semantic_fingerprint(f) for f in data]
    ref = setup_project(user["id"], None, *data)
    args = ref["project_id"], user["id"], None
    snapshot = projects.get_model_registry_project_snapshot(*args)
    monkeypatch.setattr(projects, "_persist_mutation", lambda *_: pytest.fail("Escritura inesperada"))
    options = dict(as_of="2025-03-10", articles=["001", "002", "003"])
    report = result(client, ref, sales_options=options)
    spoken = read(send(client, ref, "AREX, analiza ventas y rentabilidad por familia",
                       channel="voz", sales_options=options))
    assert spoken["analysis"] == report
    assert report["total"] == dict(lines=3, sales="100.00", cost="50.00", profit="50.00", margin_pct="50.000000")
    assert (report["general_total"], report["general_lines"]) == ("200.00", 4)
    assert [(r["family"], r["sales"]) for r in report["families"]] == [("A", "50.00"), ("B", "50.00")]
    first = report["articles"][0]
    assert first["article"] == "001" and first["parent_total"] == "50.00"
    assert [first[s + "_pct"] for s in sales_analysis.SCOPES] == ["10.000000", "20.000000", "40.000000"]
    assert [(c["previous"], c["change"], c["growth_pct"]) for c in report["comparisons"]] == [
        ("40.00", "60.00", "150.000000"), ("50.00", "50.00", "100.000000")]
    assert set(report["templates"]) == {"finance.gross_margin_pct", "finance.gross_margin"}
    assert report["trace"]["matched"] == 8 and not report["trace"]["confirmed"]
    assert projects.get_model_registry_project_snapshot(*args) == snapshot
    for sid, expected in zip(ref["source_ids"], before):
        with projects.access_source(args[0], sid, args[1], None) as (_, frame):
            assert semantic_fingerprint(frame) == expected


def test_working_copy_compound_and_catalog_preserved(qa):
    user, client = qa
    sales, master = composite()
    sales["Moneda"] = "USD"
    sales["Costo_Venta"] = [2, -1, 10, 5]
    original = setup_project(user["id"], None, sales, master)
    plan = preview(client, original)["draft"]
    pid = approve(client, plan).json()["project_id"]
    snapshot = projects.get_model_registry_project_snapshot(pid, user["id"], None)
    ref = dict(project_id=pid, storage_mode="temporary", revision=snapshot["revision"],
               source_ids=[s["source_id"] for s in snapshot["sources"]])
    response = result(client, ref)
    assert response["trace"]["confirmed"] and response["trace"]["right"] == ["SKU", "Bodega"]
    assert response["total"] == dict(lines=4, sales="43.00", cost="16.00", profit="27.00", margin_pct="62.790698")
    assert [r["sales"] for r in response["families"]] == ["8.25", "19.75", "15.00"]
    assert snapshot == projects.get_model_registry_project_snapshot(pid, user["id"], None)
    assert sales.iloc[0]["Articulo_ID"] == " 0001 "


def test_missing_cost_dates_and_returns(qa):
    user, client = qa
    sales, master = sample()
    sales["Costo_Unitario_RD"] = 1
    sales["Costo_Venta_RD"] = [None] + [2] * 287
    sales["Fecha"] = "01/02/2024"
    ref = setup_project(user["id"], None, sales, master)
    report = result(client, ref)
    assert report["total"]["sales"] == "8227200.00"
    assert report["total"]["margin_pct"] is None and report["total"]["profit"] is None
    assert not report["templates"] and not report["comparisons"] and len(report["warnings"]) == 2
    assert report["articles"][0]["parent_pct"] == "111.111111"
    assert report["articles"][1]["parent_pct"] == "-11.111111"
    assert read(send(client, ref, GOAL, sales_options={"as_of": "2024-02-01"}))["status"] == "blocked"


def test_zero_sales_is_not_a_missing_value(qa):
    user, client = qa
    sales, master = transactions()
    sales.loc[0, "Venta_Neta"] = -30
    sales.loc[4, "Venta_Neta"] = 0
    ref = setup_project(user["id"], None, sales, master)
    report = result(client, ref, sales_options=dict(family="A", as_of="2025-03-10"))
    assert report["total"]["sales"] == "0.00" and report["total"]["margin_pct"] is None
    assert all(r["filtered_pct"] is None and r["parent_pct"] is None for r in report["articles"])
    month, year = report["comparisons"]
    assert month["growth_pct"] is None and month["reason"] and month["previous"] == "0.00"
    assert year["growth_pct"] == "-100.000000"


def test_leap_day_and_empty_period(qa):
    user, client = qa
    sales, master = transactions()
    sales["Fecha"] = ["2024-02-29"] * 7 + ["2023-02-28"]
    ref = setup_project(user["id"], None, sales, master)
    month, year = result(client, ref)["comparisons"]
    assert month["previous"] is None and month["growth_pct"] is None and month["reason"]
    assert year["window"]["end"] == "2023-02-28" and year["change"] is None and year["reason"]
    for options in [{"as_of": "2024-03-01"}, {"as_of": "2024-01-01"}, {"articles": ["1"]}]:
        assert read(send(client, ref, GOAL, sales_options=options))["status"] == "clarification"


@pytest.mark.parametrize("problem", ["orphan", "duplicate", "currency", "line", "precision"])
def test_invalid_inputs_are_blocked(qa, problem):
    user, client = qa
    sales, master = transactions()
    if problem == "duplicate":
        master.loc[1, "Articulo_ID"] = "001"
    elif problem == "orphan":
        sales.loc[0, "Articulo_ID"] = "999"
    elif problem == "currency":
        sales.loc[0, "Moneda"] = "DOP"
    elif problem == "line":
        sales.loc[0, "Venta_ID"] = 1
    else:
        sales["Venta_Neta"] = Decimal("10.001")
    data = read(send(client, setup_project(user["id"], None, sales, master), GOAL))
    assert data["status"] == "blocked" and data["analysis"] is None


@pytest.mark.parametrize("fault", ["profit", "count", "share", "comparison", "page", "margin"])
def test_independent_control_withholds_discrepancies(qa, monkeypatch, fault):
    user, client = qa
    ref = setup_project(user["id"], None, *transactions())
    original = sales_analysis.engine.run_query

    def corrupt(**kwargs):
        data = original(**kwargs)
        if fault == "comparison" and data.get("comparison"):
            data["comparison"]["percent_change"]["sales"] = 999
        if data.get("share", {}).get("scope") == "parent":
            row = data["records"][0]
            if fault == "profit":
                row["profit"] += 1
            if fault == "count":
                row["lines"] += 1
            if fault == "margin":
                row["margin"] = 1
            if fault == "share":
                row[data["share"]["column"]] = "0.000001"
            if fault == "page":
                data["records"].pop()
        return data

    monkeypatch.setattr(sales_analysis.engine, "run_query", corrupt)
    output = read(send(client, ref, GOAL))
    assert output["status"] == "blocked" and output["analysis"] is None and "no coinciden" in output["summary"]


def test_filters_tenant_and_revocation(qa, monkeypatch):
    user, client = qa
    company = str(uuid4())
    monkeypatch.setattr(arex, "verify_projected_company", lambda *_: None)
    ref = setup_project(user["id"], company, *transactions())
    assert send(client, ref, GOAL, str(uuid4())).status_code == 404
    for bad in [dict(as_of="2025-02-29"), dict(articles=["001", "001"]), dict(articles=[1]), dict(expression="SUM(x)")]:
        assert send(client, ref, GOAL, company, sales_options=bad).status_code == 422
    assert read(send(client, ref, "Fuentes", company, sales_options={"family": "A"}))["intent"] == "clarify"
    publication = read(send(client, ref, "Indicadores de ventas y publica", company))
    assert publication["intent"] == "publication_request" and publication["status"] == "blocked"
    monkeypatch.setattr(policy, "settings", lambda *_: policy.Capabilities(filters=False))
    assert send(client, ref, GOAL, company, sales_options={"family": "A"}).status_code == 403
    rights = iter([True, False])
    monkeypatch.setattr(policy, "settings", lambda *_: policy.Capabilities(query=next(rights)))
    assert send(client, ref, GOAL, company).status_code == 403


def test_browser_report_filters_reset_and_chat(qa):
    user, _ = qa
    setup_project(user["id"], None, *transactions())
    with project_browser(qa) as (page, requests):
        page.get_by_role("button", name="Analizar con AREX").click()
        page.locator("main").get_by_role("button", name=GOAL).click()
        page.locator('input[name="sales-as_of"]').fill("2025-03-10")
        page.locator('input[name="sales-articles"]').fill("001, 002, 003")
        submit = page.get_by_role("button", name="Ver plan y resultado")
        submit.click()
        page.locator("main .arex-sales tfoot").wait_for()
        assert "100,00" in page.locator("main .arex-sales tfoot").inner_text()
        page.get_by_text("Participación por artículo · 3").click()
        detail = page.locator("main .arex-sales details table").inner_text()
        assert all(value in detail for value in ("001", "10,000000 %", "20,000000 %", "40,000000 %"))
        assert requests[-1]["sales_options"]["articles"] == ["001", "002", "003"]
        page.locator('input[name="sales-family"]').fill("A")
        assert not page.locator("main .arex-sales").count()
        page.locator('input[name="sales-articles"]').fill("")
        submit.click()
        page.locator("main .arex-sales tfoot").wait_for()
        assert requests[-1]["sales_options"]["family"] == "A"
        page.locator(".arex-native-launcher").click()
        page.get_by_label("Mensaje para Arex").fill(GOAL)
        page.locator(".arex-native-send").click()
        page.locator("aside .arex-sales tfoot").wait_for()
        assert "sales_options" not in requests[-1]
        assert "Todo el período" in page.locator("aside .arex-sales").inner_text()


def test_incomplete_comparison_still_checks_each_displayed_value(qa, monkeypatch):
    user, client = qa
    sales, master = transactions()
    sales["Fecha"] = "2025-01-01"
    ref = setup_project(user["id"], None, sales, master)
    original = sales_analysis.engine.run_query

    def corrupt(**kwargs):
        response = original(**kwargs)
        if kwargs["request"].get("time_context"):
            response["totals"]["sales"] += 1
        return response

    monkeypatch.setattr(sales_analysis.engine, "run_query", corrupt)
    response = read(send(client, ref, GOAL))
    assert response["status"] == "blocked" and response["analysis"] is None


def test_date_and_cost_ambiguity_and_invalid_operators(qa, monkeypatch):
    user, client = qa
    sales, master = transactions()
    sales["COGS"] = 12
    sales["Date"] = "2025-02-01"
    ref = setup_project(user["id"], None, sales, master)
    data = result(client, ref)
    assert data["total"]["profit"] is None and not data["comparisons"]
    assert not data["templates"] and not data["trace"]["date"]
    monkeypatch.setenv("AREX_F6_LOCAL", "1")
    open_query = send(client, ref, "Margen bruto por familia solo en febrero")
    assert open_query.status_code == 409 and "empresa activa" in open_query.json()["detail"]
    assert send(client, None, GOAL, sales_options={"family": "B"}, section="dashboard").status_code == 422
