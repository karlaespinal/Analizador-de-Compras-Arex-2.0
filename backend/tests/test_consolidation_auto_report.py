"""Pruebas del borrador automático, local y efímero de Consolidación."""

from decimal import Decimal

import pandas as pd

from backend.services.consolidation.analytics.catalog import empty_catalog
from backend.services.consolidation.analytics.automatic_report import generate_automatic_report


def _report(frames, sources):
    return generate_automatic_report(
        catalog=empty_catalog(),
        sources=sources,
        relationships=[],
        source_loader=frames.__getitem__,
        owner_id="auto-report-owner",
        company_id="auto-report-company",
        project_id="auto-report-project",
        revision=4,
    )


def test_auto_report_executes_verified_sales_cost_profit_and_grouped_results():
    source_id = "sales-source"
    frame = pd.DataFrame({
        "Venta_Neta": ["100.00", "200.00", "50.00"],
        "Costo_de_Ventas": ["60.00", "100.00", "20.00"],
        "Familia": ["Filtros", "Bombas", "Filtros"],
        "Vendedor_ID": [1, 2, 1],
        "Moneda": ["DOP", "DOP", "DOP"],
    })
    sources = [{"source_id": source_id, "logical_name": "Ventas", "columns": list(frame.columns), "rows": len(frame)}]

    report = _report({source_id: frame}, sources)

    assert report["status"] == "ready"
    assert report["revision"] == 4
    kpi = next(widget for widget in report["widgets"] if widget["kind"] == "kpi")
    assert kpi["result"]["totals"]["Total de ventas netas · Ventas"] == "350.00"
    assert kpi["result"]["totals"]["Beneficio bruto preliminar · Ventas"] == "170.00"
    margin = Decimal(kpi["result"]["totals"]["Margen bruto preliminar · Ventas"])
    assert margin.quantize(Decimal("0.000001")) == Decimal("0.485714")
    assert kpi["status"] == "calculated_not_certified"
    assert {widget["dimension_name"] for widget in report["widgets"] if widget["kind"] == "chart"} == {
        "Familia", "Vendedor_ID",
    }
    family_chart = next(widget for widget in report["widgets"] if widget.get("dimension_name") == "Familia")
    grouped = {row["Familia"]: row for row in family_chart["result"]["records"]}
    assert grouped["Filtros"]["Total de ventas netas · Ventas"] == "150.00"
    assert grouped["Filtros"]["Beneficio bruto preliminar · Ventas"] == "70.00"
    assert grouped["Bombas"]["Total de ventas netas · Ventas"] == "200.00"
    family_pattern = next(item for item in report["patterns"] if item["dimension_name"] == "Familia")
    assert family_pattern["category"] == "Bombas"
    assert Decimal(family_pattern["value"]) == Decimal("200.00")
    assert report["catalog"]["measures"]
    assert all(item.get("temporary") for item in report["catalog"]["measures"])


def test_auto_report_compiles_available_indicator_template_from_unique_same_fact_measures():
    source_id = "sales-source"
    frame = pd.DataFrame({
        "Venta_Neta": [100, 200], "Venta_Actual": [100, 200], "Venta_Comparable": [80, 160],
        "Moneda": ["DOP", "DOP"],
    })
    sources = [{"source_id": source_id, "logical_name": "Ventas", "columns": list(frame.columns), "rows": len(frame)}]
    catalog = empty_catalog()
    catalog["measures"] = [
        {"measure_id": "current-sales", "name": "Ventas actuales", "expression": 'SUM(COL("Venta_Actual"))',
         "source_id": source_id, "active": True, "result_type": "number", "aggregation_type": "additive",
         "unit": "DOP", "currency": "DOP", "format": "currency", "decimals": 2, "null_policy": "ignore"},
        {"measure_id": "prior-sales", "name": "Ventas comparables", "expression": 'SUM(COL("Venta_Comparable"))',
         "source_id": source_id, "active": True, "result_type": "number", "aggregation_type": "additive",
         "unit": "DOP", "currency": "DOP", "format": "currency", "decimals": 2, "null_policy": "ignore"},
    ]

    report = generate_automatic_report(
        catalog=catalog, sources=sources, relationships=[], source_loader={source_id: frame}.__getitem__,
        owner_id="auto-report-owner", company_id="auto-report-company",
        project_id="auto-report-project", revision=7,
    )

    kpi = next(widget for widget in report["widgets"] if widget["kind"] == "kpi")
    growth = next(item for item in report["catalog"]["measures"] if item.get("system_template_id") == "sales.growth")
    assert growth["temporary"] is True
    assert growth["certification_status"] == "not_certified"
    assert Decimal(str(kpi["result"]["totals"][growth["name"]])) == Decimal("0.25")
    assert report["indicator_summary"]["generated"] == 1
    assert report["indicator_summary"]["template_count"] >= 57


def test_auto_report_does_not_compile_indicator_template_across_unrelated_fact_sources():
    sales_id, comparison_id = "sales-source", "comparison-source"
    sales = pd.DataFrame({"Venta_Neta": [100, 200], "Moneda": ["DOP", "DOP"]})
    comparison = pd.DataFrame({"Ventas_Comparables": [80, 160], "Moneda": ["DOP", "DOP"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": comparison_id, "logical_name": "Histórico", "columns": list(comparison.columns), "rows": len(comparison)},
    ]
    catalog = empty_catalog()
    catalog["measures"] = [
        {"measure_id": "current-sales", "name": "Ventas actuales", "expression": 'SUM(COL("Venta_Neta"))',
         "source_id": sales_id, "active": True, "result_type": "number", "aggregation_type": "additive",
         "unit": "DOP", "currency": "DOP", "format": "currency", "decimals": 2, "null_policy": "ignore"},
        {"measure_id": "prior-sales", "name": "Ventas comparables", "expression": 'SUM(COL("Ventas_Comparables"))',
         "source_id": comparison_id, "active": True, "result_type": "number", "aggregation_type": "additive",
         "unit": "DOP", "currency": "DOP", "format": "currency", "decimals": 2, "null_policy": "ignore"},
    ]

    report = generate_automatic_report(
        catalog=catalog, sources=sources, relationships=[], source_loader={sales_id: sales, comparison_id: comparison}.__getitem__,
        owner_id="auto-report-owner", company_id="auto-report-company",
        project_id="auto-report-project", revision=8,
    )

    assert not any(item.get("system_template_id") == "sales.growth" for item in report["catalog"]["measures"])
    assert report["indicator_summary"]["generated"] == 0


def test_auto_report_recognizes_cost_purchase_order_and_valued_inventory_headers():
    frames = {
        "sales": pd.DataFrame({"Venta_Neta_RD": [100, 200], "Costo_Venta_RD": [40, 80], "Moneda": ["DOP", "DOP"]}),
        "purchases": pd.DataFrame({"Valor_Orden_RD": [500, 300], "Moneda": ["DOP", "DOP"]}),
        "inventory": pd.DataFrame({
            "Valor_Stock_Fisico_RD": [1_000, 1_500],
            "Fecha_Corte": ["2026-02-01", "2026-02-01"],
        }),
    }
    sources = [
        {"source_id": source_id, "logical_name": name, "columns": list(frame.columns), "rows": len(frame)}
        for source_id, name, frame in (
            ("sales", "01_Ventas", frames["sales"]),
            ("purchases", "06_Compras", frames["purchases"]),
            ("inventory", "03_Inventario", frames["inventory"]),
        )
    ]

    report = generate_automatic_report(
        catalog=empty_catalog(), sources=sources, relationships=[], source_loader=frames.__getitem__,
        owner_id="auto-report-owner", company_id="auto-report-company",
        project_id="auto-report-project", revision=9,
    )

    kpis = {widget["source_id"]: widget for widget in report["widgets"] if widget["kind"] == "kpi"}
    assert "finance.cogs" in kpis["sales"]["indicator_ids"]
    assert "finance.gross_margin" in kpis["sales"]["indicator_ids"]
    assert "purchases.total" in kpis["purchases"]["indicator_ids"]
    assert "inventory.valued" in kpis["inventory"]["indicator_ids"]
    assert Decimal(str(kpis["sales"]["result"]["totals"]["Beneficio bruto preliminar · 01_Ventas"])) == Decimal("180")
    assert Decimal(str(kpis["purchases"]["result"]["totals"]["Total de compras · 06_Compras"])) == Decimal("800")
    assert Decimal(str(kpis["inventory"]["result"]["totals"]["Valor del inventario · 03_Inventario"])) == Decimal("2500")
    inventory_measure = next(item for item in report["catalog"]["measures"] if item["source_id"] == "inventory")
    assert inventory_measure["currency"] == ""


def test_auto_report_excludes_inventory_balance_when_source_has_multiple_cuts():
    source_id = "inventory"
    frame = pd.DataFrame({
        "Valor_Stock_Fisico_RD": [100, 125, 110, 130],
        "Fecha_Corte": ["2026-01-01", "2026-01-01", "2026-02-01", "2026-02-01"],
        "Producto_ID": ["A", "B", "A", "B"],
    })
    sources = [{"source_id": source_id, "logical_name": "Inventario", "columns": list(frame.columns), "rows": len(frame)}]

    report = _report({source_id: frame}, sources)

    assert not any("inventory.valued" in widget.get("indicator_ids", []) for widget in report["widgets"])
    assert any(item.get("indicator_id") == "inventory.valued" and "múltiples snapshots" in item["reason"]
               for item in report["excluded"])


def test_auto_report_does_not_infer_margin_without_explicit_homogeneous_currency():
    source_id = "sales-source"
    frame = pd.DataFrame({
        "Venta_Neta": [100, 200],
        "Costo_de_Ventas": [60, 100],
        "Familia": ["Filtros", "Bombas"],
    })
    sources = [{"source_id": source_id, "logical_name": "Ventas", "columns": list(frame.columns), "rows": len(frame)}]

    report = _report({source_id: frame}, sources)

    names = {measure["name"] for measure in report["catalog"]["measures"]}
    assert "Total de ventas netas · Ventas" in names
    assert "Total de costo de ventas · Ventas" in names
    assert "Beneficio bruto preliminar · Ventas" not in names
    assert "Margen bruto preliminar · Ventas" not in names
    assert any(item["indicator_id"] == "finance.gross_margin_pct" for item in report["excluded"])


def test_auto_report_excludes_ambiguous_revenue_and_never_joins_another_source():
    sales_id = "sales-source"
    item_id = "items-source"
    sales = pd.DataFrame({"Ingresos_por_Ventas": [100, 200], "Item_ID": [1, 2]})
    items = pd.DataFrame({"Item_ID": [1, 2], "Familia": ["Filtros", "Bombas"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": item_id, "logical_name": "Artículos", "columns": list(items.columns), "rows": len(items)},
    ]

    report = _report({sales_id: sales, item_id: items}, sources)

    assert report["status"] == "no_safe_kpis"
    assert report["widgets"] == []
    assert any(item["source_name"] == "Ventas" and item["column"] == "Ingresos_por_Ventas" for item in report["excluded"])
    assert all(widget["source_id"] == sales_id for widget in report["widgets"])


def test_auto_report_does_not_group_sales_by_a_dimension_from_an_unrelated_source():
    sales_id = "sales-source"
    item_id = "items-source"
    sales = pd.DataFrame({"Venta_Neta": [100, 200], "Item_ID": [1, 2], "Moneda": ["DOP", "DOP"]})
    items = pd.DataFrame({"Item_ID": [1, 2], "Familia": ["Filtros", "Bombas"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": item_id, "logical_name": "Artículos", "columns": list(items.columns), "rows": len(items)},
    ]

    report = _report({sales_id: sales, item_id: items}, sources)

    assert report["status"] == "ready"
    chart_widgets = [widget for widget in report["widgets"] if widget["kind"] == "chart"]
    assert all(widget["source_id"] == sales_id for widget in report["widgets"])
    assert all(widget["dimension_name"] != "Familia" for widget in chart_widgets)


def test_auto_report_groups_fact_measures_by_dimension_over_a_confirmed_complete_relationship():
    sales_id = "sales-source"
    item_id = "items-source"
    sales = pd.DataFrame({
        "Venta_Neta": [100, 200, 50], "Item_ID": [1, 2, 1], "Moneda": ["DOP"] * 3,
    })
    items = pd.DataFrame({"Item_ID": [1, 2], "Familia": ["Filtros", "Bombas"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": item_id, "logical_name": "Artículos", "columns": list(items.columns), "rows": len(items)},
    ]
    relationship = {
        "relationship_id": "sales-items", "source_id": sales_id, "source_columns": ["Item_ID"],
        "target_id": item_id, "target_columns": ["Item_ID"], "cardinality": "N:1",
        "filter_direction": "single", "status": "confirmed", "validation_state": "full",
        "risk_of_multiplication": False,
    }
    report = generate_automatic_report(
        catalog=empty_catalog(), sources=sources, relationships=[relationship],
        source_loader={sales_id: sales, item_id: items}.__getitem__,
        owner_id="auto-report-owner", company_id="auto-report-company",
        project_id="auto-report-project", revision=5,
    )

    family_chart = next(widget for widget in report["widgets"] if widget.get("dimension_name") == "Familia")
    grouped = {row["Familia"]: row for row in family_chart["result"]["records"]}
    assert grouped["Filtros"]["Total de ventas netas · Ventas"] == 150
    assert grouped["Bombas"]["Total de ventas netas · Ventas"] == 200
    assert sum(row["Total de ventas netas · Ventas"] for row in grouped.values()) == 350
    assert family_chart["dimension_source_id"] == item_id
    assert family_chart["relationships_used"] == ["sales-items"]


def test_auto_report_excludes_many_to_many_relationships_from_cross_source_groupings():
    sales_id = "sales-source"
    item_id = "items-source"
    sales = pd.DataFrame({"Venta_Neta": [100, 200], "Item_ID": [1, 1], "Moneda": ["DOP"] * 2})
    items = pd.DataFrame({"Item_ID": [1, 1], "Familia": ["Filtros", "Bombas"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": item_id, "logical_name": "Artículos", "columns": list(items.columns), "rows": len(items)},
    ]
    relationship = {
        "relationship_id": "sales-items-many-many", "source_id": sales_id, "source_columns": ["Item_ID"],
        "target_id": item_id, "target_columns": ["Item_ID"], "cardinality": "N:N",
        "filter_direction": "both", "status": "confirmed", "validation_state": "full",
        "risk_of_multiplication": True,
    }
    report = generate_automatic_report(
        catalog=empty_catalog(), sources=sources, relationships=[relationship],
        source_loader={sales_id: sales, item_id: items}.__getitem__,
        owner_id="auto-report-owner", company_id="auto-report-company",
        project_id="auto-report-project", revision=6,
    )

    assert not any(widget.get("dimension_name") == "Familia" for widget in report["widgets"])
    assert report["relationships_validated"] == []
    assert any(item["relationship_id"] == "sales-items-many-many" for item in report["excluded"])


def test_auto_report_blocks_derived_profit_for_missing_or_negative_cost_values():
    source_id = "sales-source"
    sources = []
    frames = {}
    for suffix, costs in (("missing", [60, None]), ("negative", [-60, 100])):
        frame = pd.DataFrame({
            "Venta_Neta": [100, 200], "Costo_de_Ventas": costs,
            "Familia": ["Filtros", "Bombas"], "Moneda": ["DOP", "DOP"],
        })
        current_id = f"{source_id}-{suffix}"
        frames[current_id] = frame
        sources.append({
            "source_id": current_id, "logical_name": suffix, "columns": list(frame.columns), "rows": len(frame),
        })

    report = _report(frames, sources)

    assert report["status"] == "ready"
    assert all("Beneficio bruto preliminar" not in measure["name"] for measure in report["catalog"]["measures"])
    reasons = " ".join(item["reason"] for item in report["excluded"])
    assert "valores ausentes" in reasons
    assert "importes negativos" in reasons