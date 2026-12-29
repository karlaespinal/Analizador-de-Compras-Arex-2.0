"""Pruebas de disponibilidad explicable y ejecución efímera de KPIs."""

from decimal import Decimal

import pandas as pd
import pytest

from backend.services.consolidation.analytics.catalog import empty_catalog
from backend.services.consolidation.analytics.indicator_availability import (
    execute_project_indicator,
    prepare_project_indicators,
    validate_indicator_draft_items,
)
from backend.services.consolidation.projects import ConsolidationError


def _prepared(frame: pd.DataFrame):
    source_id = "sales-source"
    sources = [{
        "source_id": source_id,
        "logical_name": "Ventas",
        "columns": list(frame.columns),
        "rows": len(frame),
    }]
    return prepare_project_indicators(
        catalog=empty_catalog(), sources=sources, relationships=[],
        source_loader={source_id: frame}.__getitem__, project_id="project-a",
        owner_id="owner-a", company_id="company-a", revision=7,
    )


def test_project_evaluation_discovers_available_sales_and_seller_kpis_without_persistence():
    frame = pd.DataFrame({
        "Venta_Neta": ["100.00", "200.00", "50.00"],
        "Costo_Venta": ["60.00", "100.00", "20.00"],
        "Vendedor_ID": [1, 2, 1],
        "Familia": ["Filtros", "Bombas", "Filtros"],
        "Moneda": ["DOP", "DOP", "DOP"],
    })

    prepared = _prepared(frame)
    templates = {item["id"]: item for item in prepared.payload["templates"]}
    sales = templates["sales.net"]
    seller_sales = templates["seller.sales"]
    gross_profit = templates["finance.gross_margin"]

    assert len(templates) == 57
    assert sales["status"] == "available", (
        sales["availability_reasons"],
        [(item["name"], item.get("source_id")) for item in prepared.catalog["measures"]],
    )
    assert seller_sales["status"] == "available"
    assert gross_profit["status"] == "available"
    assert len(seller_sales["candidates"]) == 1
    assert "Vendedor_ID" in {
        item["name"] for item in seller_sales["candidates"][0]["eligible_dimensions"]
    }
    candidate = seller_sales["candidates"][0]
    assert candidate["measure"]["temporary"] is True
    result = execute_project_indicator(
        prepared=prepared, candidate_id=candidate["candidate_id"], expected_revision=7,
        current_revision=7, dimension_id=None, visualization="table",
        source_loader={"sales-source": frame}.__getitem__, owner_id="owner-a",
        company_id="company-a", project_id="project-a",
    )

    grouped = {str(row["Vendedor_ID"]): row for row in result["result"]["records"]}
    measure_name = result["measure"]["name"]
    assert Decimal(str(grouped["1"][measure_name])) == Decimal("150.00")
    assert Decimal(str(grouped["2"][measure_name])) == Decimal("200.00")
    assert result["reconciliation"]["status"] == "matched"
    assert Decimal(result["reconciliation"]["group_total"]) == Decimal("350")
    assert Decimal(result["reconciliation"]["grand_total"]) == Decimal("350")
    assert result["status"] == "calculated_not_certified"
    assert result["revision"] == 7


def test_project_evaluation_blocks_ambiguous_net_sales_and_unverified_currency():
    frame = pd.DataFrame({
        "Venta_Neta": [100, 200],
        "Ventas_Netas": [100, 200],
        "Vendedor_ID": [1, 2],
    })

    prepared = _prepared(frame)
    sales = next(item for item in prepared.payload["templates"] if item["id"] == "sales.net")

    assert sales["status"] == "ambiguous"
    assert not sales["candidates"]
    assert any("varias columnas candidatas" in reason for reason in sales["availability_reasons"])

    unverified = _prepared(pd.DataFrame({"Venta_Neta": [100, 200], "Vendedor_ID": [1, 2]}))
    unverified_sales = next(item for item in unverified.payload["templates"] if item["id"] == "sales.net")
    assert unverified_sales["status"] == "requires_configuration"
    assert not unverified_sales["candidates"]
    assert any("moneda" in reason for reason in unverified_sales["availability_reasons"])


def test_seller_kpi_does_not_use_unvalidated_many_to_many_relationship():
    sales_id, sellers_id = "sales-source", "sellers-source"
    sales = pd.DataFrame({"Venta_Neta": [100, 200], "Moneda": ["DOP", "DOP"]})
    sellers = pd.DataFrame({"Vendedor_ID": [1, 1], "Vendedor": ["A", "B"]})
    sources = [
        {"source_id": sales_id, "logical_name": "Ventas", "columns": list(sales.columns), "rows": len(sales)},
        {"source_id": sellers_id, "logical_name": "Vendedores", "columns": list(sellers.columns), "rows": len(sellers)},
    ]
    relation = {
        "relationship_id": "unsafe-seller-link", "source_id": sales_id, "target_id": sellers_id,
        "source_columns": ["Vendedor_ID"], "target_columns": ["Vendedor_ID"],
        "status": "confirmed", "validation_state": "full", "cardinality": "N:N",
        "filter_direction": "both",
    }

    prepared = prepare_project_indicators(
        catalog=empty_catalog(), sources=sources, relationships=[relation],
        source_loader={sales_id: sales, sellers_id: sellers}.__getitem__,
        project_id="project-a", owner_id="owner-a", company_id="company-a", revision=3,
    )
    seller_sales = next(item for item in prepared.payload["templates"] if item["id"] == "seller.sales")

    assert seller_sales["status"] == "requires_configuration"
    assert not seller_sales["candidates"]
    assert prepared.payload["evaluation"]["relationships_revalidated"] == 0
    assert any("ruta confirmada y validada" in reason for reason in seller_sales["availability_reasons"])


def test_purchase_total_is_available_and_reconciles_without_inventing_weighted_cost():
    frame = pd.DataFrame({
        "Valor_Orden_RD": [100, 250, 50],
        "Cantidad_Comprada": [2, 5, 1],
        "Proveedor_ID": ["P1", "P2", "P1"],
        "Moneda": ["DOP", "DOP", "DOP"],
    })
    prepared = _prepared(frame)
    templates = {item["id"]: item for item in prepared.payload["templates"]}

    purchase_total = templates["purchases.total"]
    weighted_cost = templates["purchases.weighted_cost"]
    assert purchase_total["status"] == "available", purchase_total["availability_reasons"]
    assert weighted_cost["status"] != "available"
    assert not weighted_cost["candidates"]
    candidate = purchase_total["candidates"][0]
    supplier = next(item for item in candidate["eligible_dimensions"] if item["name"] == "Proveedor_ID")
    result = execute_project_indicator(
        prepared=prepared, candidate_id=candidate["candidate_id"], expected_revision=7,
        current_revision=7, dimension_id=supplier["dimension_id"], visualization="table",
        source_loader={"sales-source": frame}.__getitem__, owner_id="owner-a",
        company_id="company-a", project_id="project-a",
    )

    assert result["reconciliation"]["status"] == "matched"
    assert Decimal(result["reconciliation"]["grand_total"]) == Decimal("400")
    assert Decimal(result["reconciliation"]["group_total"]) == Decimal("400")

    without_currency = _prepared(frame.drop(columns=["Moneda"]))
    unverified_purchase = next(
        item for item in without_currency.payload["templates"] if item["id"] == "purchases.total"
    )
    assert unverified_purchase["status"] == "requires_configuration"
    assert not unverified_purchase["candidates"]
    assert any("moneda" in reason.casefold() for reason in unverified_purchase["availability_reasons"])


def test_inventory_value_is_not_summed_across_multiple_snapshot_dates():
    frame = pd.DataFrame({
        "Valor_Stock_Fisico_RD": [100, 125, 110, 130],
        "Fecha_Corte": ["2026-01-01", "2026-01-01", "2026-02-01", "2026-02-01"],
        "Producto_ID": ["A", "B", "A", "B"],
        "Almacen_ID": [1, 1, 1, 1],
        "Moneda": ["DOP", "DOP", "DOP", "DOP"],
    })

    prepared = _prepared(frame)
    inventory = next(item for item in prepared.payload["templates"] if item["id"] == "inventory.valued")

    assert inventory["status"] == "requires_configuration"
    assert not inventory["candidates"]
    assert any("snapshot" in reason.casefold() or "fecha" in reason.casefold()
               for reason in inventory["availability_reasons"])


def test_inventory_value_is_available_for_one_complete_snapshot_date():
    frame = pd.DataFrame({
        "Valor_Stock_Fisico_RD": [100, 125],
        "Fecha_Corte": ["2026-02-01", "2026-02-01"],
        "Producto_ID": ["A", "B"],
        "Almacen_ID": [1, 1],
        "Moneda": ["DOP", "DOP"],
    })

    prepared = _prepared(frame)
    inventory = next(item for item in prepared.payload["templates"] if item["id"] == "inventory.valued")
    assert inventory["status"] == "available", inventory["availability_reasons"]
    candidate = inventory["candidates"][0]
    result = execute_project_indicator(
        prepared=prepared, candidate_id=candidate["candidate_id"], expected_revision=7,
        current_revision=7, dimension_id=None, visualization="kpi",
        source_loader={"sales-source": frame}.__getitem__, owner_id="owner-a",
        company_id="company-a", project_id="project-a",
    )

    measure_name = result["measure"]["name"]
    assert Decimal(str(result["result"]["totals"][measure_name])) == Decimal("225")
    assert result["template"]["currency"] == "DOP"


def test_inventory_value_requires_an_explicit_snapshot_date():
    frame = pd.DataFrame({
        "Valor_Stock_Fisico_RD": [100, 125],
        "Producto_ID": ["A", "B"],
        "Moneda": ["DOP", "DOP"],
    })

    prepared = _prepared(frame)
    inventory = next(item for item in prepared.payload["templates"] if item["id"] == "inventory.valued")

    assert inventory["status"] == "requires_configuration"
    assert not inventory["candidates"]
    assert any("fecha de corte" in reason.casefold() for reason in inventory["availability_reasons"])


def test_indicator_draft_items_are_revalidated_against_current_temporary_catalog():
    frame = pd.DataFrame({
        "Venta_Neta": [100, 200], "Moneda": ["DOP", "DOP"], "Familia": ["A", "B"],
    })
    prepared = _prepared(frame)
    candidate = next(item for item in prepared.payload["templates"] if item["id"] == "sales.net")["candidates"][0]

    normalized = validate_indicator_draft_items(prepared, [{
        "candidate_id": candidate["candidate_id"], "dimension_id": None, "visualization": "table",
    }])

    assert normalized == [{
        "candidate_id": candidate["candidate_id"], "dimension_id": candidate["default_dimension_id"],
        "visualization": "table",
    }]

    with pytest.raises(ConsolidationError, match="ya no está disponible"):
        validate_indicator_draft_items(prepared, [{
            "candidate_id": "candidate-from-another-revision", "dimension_id": None, "visualization": "table",
        }])
    with pytest.raises(ConsolidationError, match="no es compatible"):
        validate_indicator_draft_items(prepared, [{
            "candidate_id": candidate["candidate_id"], "dimension_id": "unknown-dimension",
            "visualization": "table",
        }])