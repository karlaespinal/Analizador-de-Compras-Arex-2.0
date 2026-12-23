from __future__ import annotations

from decimal import Decimal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import app
from backend.services.consolidation.analytics import cache
from backend.services.consolidation.analytics.catalog import AnalyticsCatalogError, validate_catalog
from backend.services.consolidation.analytics.engine import AnalyticsQueryError, build_query_plan, run_drillthrough, run_query
from backend.services.consolidation.analytics.indicators import compile_indicator, list_indicators
from backend.services.consolidation.analytics.expressions import (
    AnalyticsExpressionError,
    validate_expression,
)
from backend.services.consolidation.analytics.temporal import (
    TemporalConfigurationError,
    calendar_attributes,
    comparison_window,
    period_window,
)
from backend.services.consolidation import projects as project_service


def _sources() -> list[dict]:
    return [
        {"source_id": "fact", "logical_name": "Ventas", "columns": ["ProductID", "Family", "Sales", "Cost", "SaleDate"], "rows": 4},
        {"source_id": "product", "logical_name": "Productos", "columns": ["ProductID", "Family"], "rows": 3},
        {"source_id": "other-fact", "logical_name": "Compras", "columns": ["ProductID", "Amount"], "rows": 2},
    ]


def _catalog() -> dict:
    return {
        "tables": [
            {"source_id": "fact", "name": "Ventas", "classification": "fact", "grain": "Una fila por línea"},
            {"source_id": "product", "name": "Productos", "classification": "dimension", "grain": "Una fila por producto"},
            {"source_id": "other-fact", "name": "Compras", "classification": "fact", "grain": "Una fila por orden"},
        ],
        "dimensions": [
            {"dimension_id": "family", "name": "Familia", "source_id": "product", "column": "Family", "data_type": "string"},
            {"dimension_id": "date", "name": "Fecha", "source_id": "fact", "column": "SaleDate", "data_type": "date"},
            {"dimension_id": "sales-value", "name": "Monto de venta", "source_id": "fact", "column": "Sales", "data_type": "number"},
        ],
        "hierarchies": [],
        "measures": [
            {"measure_id": "sales", "name": "Ventas", "source_id": "fact", "expression": "SUM(Sales)", "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore"},
            {"measure_id": "cost", "name": "Costo", "source_id": "fact", "expression": "SUM(Cost)", "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore"},
            {"measure_id": "profit", "name": "Margen bruto", "source_id": "fact", "expression": "SUM(Sales) - SUM(Cost)", "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore"},
            {"measure_id": "margin", "name": "Margen porcentual", "source_id": "fact", "expression": 'DIVIDE(MEASURE("profit"), MEASURE("sales"))', "aggregation_type": "non_additive", "unit": "%", "currency": "", "active": True, "dependencies": ["profit", "sales"], "null_policy": "ignore"},
        ],
        "calendar": {"source_id": "fact", "column": "SaleDate", "fiscal_start_month": 1},
        "saved_queries": [],
    }


def _relationship() -> dict:
    return {
        "relationship_id": "product-fact",
        "source_id": "fact",
        "source_columns": ["ProductID"],
        "target_id": "product",
        "target_columns": ["ProductID"],
        "cardinality": "N:1",
        "filter_direction": "single",
        "status": "confirmed",
    }


def _frames() -> dict[str, pd.DataFrame]:
    return {
        "fact": pd.DataFrame({
            "ProductID": ["A", "B", "B", None],
            "Family": ["ignored", "ignored", "ignored", "ignored"],
            "Sales": [100.0, 400.0, 500.0, 0.0],
            "Cost": [60.0, 360.0, 450.0, 0.0],
            "SaleDate": pd.to_datetime(["2024-01-02", "2024-02-28", "2024-02-29", "2024-02-29"]),
        }),
        "product": pd.DataFrame({"ProductID": ["A", "B", None], "Family": ["A", "B", "Unknown"]}),
        "other-fact": pd.DataFrame({"ProductID": ["A", "B"], "Amount": [1, 2]}),
    }


def test_safe_expression_validator_rejects_python_execution_and_nested_aggregations() -> None:
    with pytest.raises(AnalyticsExpressionError, match="no permitida"):
        validate_expression('__import__("os").system("whoami")', ["Sales"])
    with pytest.raises(AnalyticsExpressionError, match="anidadas"):
        validate_expression("SUM(SUM(Sales))", ["Sales"])
    with pytest.raises(AnalyticsExpressionError, match="no existe"):
        validate_expression("SUM(MissingColumn)", ["Sales"])


def test_non_additive_margin_recalculates_correctly_for_group_and_grand_total() -> None:
    catalog = _catalog()
    sources = _sources()
    relations = [_relationship()]
    frames = _frames()
    loader = lambda source_id: frames[source_id]

    grouped = run_query(
        catalog=catalog, relationships=relations, sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales", "profit", "margin"], "filters": [], "offset": 0, "limit": 100},
        source_loader=loader, owner_id="owner-a", company_id="company-a", project_id="project-a", revision=3, use_cache=False,
    )
    by_family = {record["Familia"]: record for record in grouped["records"]}
    assert by_family["A"]["Ventas"] == 100
    assert by_family["A"]["Margen bruto"] == 40
    assert by_family["A"]["Margen porcentual"] == pytest.approx(0.4)
    assert by_family["B"]["Ventas"] == 900
    assert by_family["B"]["Margen porcentual"] == pytest.approx(0.1)

    total = run_query(
        catalog=catalog, relationships=relations, sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": [], "measure_ids": ["sales", "profit", "margin"], "filters": [], "offset": 0, "limit": 100},
        source_loader=loader, owner_id="owner-a", company_id="company-a", project_id="project-a", revision=3, use_cache=False,
    )
    assert total["records"][0]["Ventas"] == 1_000
    assert total["records"][0]["Margen bruto"] == 130
    assert total["records"][0]["Margen porcentual"] == pytest.approx(0.13)
    assert total["totals"]["Margen porcentual"] == pytest.approx(0.13)
    assert grouped["totals"]["Margen porcentual"] == pytest.approx(0.13)


def test_dimension_join_does_not_match_null_keys_and_rejects_duplicate_dimension_keys() -> None:
    sources = _sources()
    frames = _frames()
    result = run_query(
        catalog=_catalog(), relationships=[_relationship()], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales"], "filters": [], "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="project", revision=1, use_cache=False,
    )
    families = {record["Familia"]: record["Ventas"] for record in result["records"]}
    assert families["A"] == 100
    assert families["B"] == 900
    assert families[None] == 0

    frames["product"] = pd.DataFrame({"ProductID": ["A", "A", "B"], "Family": ["A", "A duplicate", "B"]})
    with pytest.raises(AnalyticsQueryError, match="no es única"):
        run_query(
            catalog=_catalog(), relationships=[_relationship()], sources=sources,
            request={"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales"], "filters": [], "offset": 0, "limit": 100},
            source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="project", revision=2, use_cache=False,
        )


def test_many_to_many_and_ambiguous_routes_are_blocked_but_facts_can_be_planned_separately() -> None:
    catalog, sources = _catalog(), _sources()
    many_to_many = {**_relationship(), "cardinality": "N:N"}
    with pytest.raises(AnalyticsQueryError, match="No existe una ruta"):
        build_query_plan(catalog, [many_to_many], sources, {"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales"]})

    second_path = {
        "relationship_id": "fact-reference-product", "source_id": "fact", "source_columns": ["ProductID"],
        "target_id": "product", "target_columns": ["ProductID"], "cardinality": "N:1", "filter_direction": "single", "status": "confirmed",
    }
    with pytest.raises(AnalyticsQueryError, match="más de una ruta"):
        build_query_plan(catalog, [_relationship(), second_path], sources, {"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales"]})

    catalog["measures"].append({
        "measure_id": "purchase", "name": "Compras", "source_id": "other-fact", "expression": "SUM(Amount)",
        "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [],
    })
    plan = build_query_plan(catalog, [], sources, {"dimension_ids": [], "measure_ids": ["sales", "purchase"]})
    assert plan["execution_strategy"] == "independent_fact_aggregations"
    with pytest.raises(AnalyticsQueryError, match="No existe una ruta"):
        build_query_plan(catalog, [], sources, {"dimension_ids": ["family"], "measure_ids": ["sales", "purchase"]})


def test_semantic_catalog_detects_circular_measure_dependencies_and_currency_mismatch() -> None:
    catalog = _catalog()
    catalog["measures"].extend([
        {"measure_id": "cycle-a", "name": "Ciclo A", "source_id": "fact", "expression": 'MEASURE("cycle-b")', "unit": "", "currency": "", "active": True},
        {"measure_id": "cycle-b", "name": "Ciclo B", "source_id": "fact", "expression": 'MEASURE("cycle-a")', "unit": "", "currency": "", "active": True},
    ])
    with pytest.raises(AnalyticsCatalogError, match="circular"):
        validate_catalog(catalog, _sources())

    catalog = _catalog()
    catalog["measures"].append({
        "measure_id": "eur", "name": "Ventas EUR", "source_id": "fact", "expression": 'SUM(Sales)',
        "unit": "USD", "currency": "EUR", "active": True,
    })
    catalog["measures"].append({
        "measure_id": "mixed", "name": "Monedas mezcladas", "source_id": "fact",
        "expression": 'MEASURE("sales") + MEASURE("eur")', "unit": "USD", "currency": "USD", "active": True,
    })
    with pytest.raises(AnalyticsCatalogError, match="monedas distintas"):
        validate_catalog(catalog, _sources())


def test_time_windows_cover_fiscal_years_and_leap_day() -> None:
    assert period_window("mtd", "2024-02-29") == {"start": "2024-02-01", "end": "2024-02-29", "operation": "mtd"}
    assert period_window("same_period_last_year", "2024-02-29")["start"] == "2023-02-28"
    fiscal = period_window("fiscal_ytd", "2026-02-03", fiscal_start_month=4)
    assert fiscal["start"] == "2025-04-01"
    assert fiscal["end"] == "2026-02-03"


def test_comparison_windows_support_equivalent_cutoff_and_complete_periods() -> None:
    current = period_window("mtd", "2024-12-15")
    equivalent = comparison_window(
        current, "same_period_last_year", operation="mtd", mode="equivalent_to_date",
    )
    complete = comparison_window(
        current, "same_period_last_year", operation="mtd", mode="full_period",
    )
    assert equivalent["start"] == "2023-12-01"
    assert equivalent["end"] == "2023-12-15"
    assert complete["start"] == "2023-12-01"
    assert complete["end"] == "2023-12-31"

    previous = comparison_window(
        current, "previous_period", operation="mtd", mode="equivalent_to_date",
    )
    assert previous["start"] == "2024-11-16"
    assert previous["end"] == "2024-11-30"


def test_comparison_window_handles_leap_day_and_fiscal_year_boundaries() -> None:
    leap_day = comparison_window(
        period_window("mtd", "2024-02-29"), "same_period_last_year", operation="mtd",
        mode="equivalent_to_date",
    )
    assert leap_day["start"] == "2023-02-01"
    assert leap_day["end"] == "2023-02-28"

    fiscal = comparison_window(
        period_window("fiscal_ytd", "2026-02-03", fiscal_start_month=4),
        "same_period_last_year", operation="fiscal_ytd", fiscal_start_month=4,
        mode="full_period",
    )
    assert fiscal["start"] == "2024-04-01"
    assert fiscal["end"] == "2025-03-31"


def test_fiscal_quarter_and_calendar_attributes_use_explicit_start_year() -> None:
    quarter = period_window("fiscal_qtd", "2026-02-03", fiscal_start_month=4)
    assert quarter["start"] == "2026-01-01"
    assert quarter["end"] == "2026-02-03"
    attributes = calendar_attributes(["2025-03-31", "2025-04-01", "2026-02-03"], fiscal_start_month=4)
    assert attributes["fiscal_year"].tolist() == [2024, 2025, 2025]
    assert attributes["fiscal_quarter"].tolist() == [4, 1, 4]
    with pytest.raises(TemporalConfigurationError, match="ventanas móviles"):
        comparison_window(
            period_window("last_n_months", "2026-02-03", count=3),
            "same_period_last_year", operation="last_n_months", mode="full_period",
        )


def test_month_and_quarter_comparisons_align_partial_periods_and_fiscal_quarters() -> None:
    month_current = period_window("mtd", "2024-12-15")
    month_equivalent = comparison_window(month_current, "previous_month", operation="mtd")
    month_full = comparison_window(month_current, "previous_month", operation="mtd", mode="full_period")
    assert (month_equivalent["start"], month_equivalent["end"]) == ("2024-11-01", "2024-11-15")
    assert (month_full["start"], month_full["end"]) == ("2024-11-01", "2024-11-30")

    quarter_current = period_window("qtd", "2024-05-15")
    quarter_previous = comparison_window(quarter_current, "previous_quarter", operation="qtd")
    assert (quarter_previous["start"], quarter_previous["end"]) == ("2024-01-01", "2024-02-15")
    fiscal_current = period_window("fiscal_qtd", "2024-05-15", fiscal_start_month=4)
    fiscal_previous = comparison_window(fiscal_current, "previous_quarter", operation="fiscal_qtd", fiscal_start_month=4)
    assert (fiscal_previous["start"], fiscal_previous["end"]) == ("2024-01-01", "2024-02-15")


def test_temporal_query_applies_date_window_and_cache_is_revision_and_tenant_scoped() -> None:
    cache.clear()
    sources, frames, catalog = _sources(), _frames(), _catalog()
    request = {
        "fact_source_id": "fact", "dimension_ids": [], "measure_ids": ["sales"], "filters": [],
        "time_context": {"dimension_id": "date", "operation": "mtd", "as_of": "2024-02-29", "count": 1},
        "offset": 0, "limit": 100,
    }
    kwargs = {
        "catalog": catalog, "relationships": [], "sources": sources, "request": request,
        "source_loader": lambda source_id: frames[source_id], "owner_id": "owner", "company_id": "tenant-a",
        "project_id": "project-a", "revision": 1,
    }
    first = run_query(**kwargs)
    assert first["records"][0]["Ventas"] == 900
    assert first["plan"]["time_window"]["start"] == "2024-02-01"
    assert run_query(**kwargs)["cache"] == "hit"
    assert run_query(**{**kwargs, "company_id": "tenant-b"})["cache"] == "miss"
    assert run_query(**{**kwargs, "revision": 2})["cache"] == "miss"


@pytest.mark.parametrize(
    ("comparison_mode", "expected_previous", "expected_change"),
    [("equivalent_to_date", 100, 50), ("full_period", 110, 40)],
)
def test_temporal_query_returns_explicit_comparison_totals_and_variances(
    comparison_mode: str, expected_previous: int, expected_change: int,
) -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    frames["fact"] = pd.DataFrame({
        "ProductID": ["A"] * 5,
        "Family": ["ignored"] * 5,
        "Sales": [40, 60, 10, 70, 80],
        "Cost": [20, 30, 5, 35, 40],
        "SaleDate": pd.to_datetime([
            "2023-12-01", "2023-12-15", "2023-12-20", "2024-12-01", "2024-12-15",
        ]),
    })
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={
            "fact_source_id": "fact", "dimension_ids": [], "measure_ids": ["sales"], "filters": [],
            "time_context": {
                "dimension_id": "date", "operation": "mtd", "as_of": "2024-12-15",
                "comparison": "same_period_last_year", "comparison_mode": comparison_mode,
            },
            "offset": 0, "limit": 100,
        },
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company",
        project_id="comparison-project", revision=1, use_cache=False,
    )
    assert result["totals"]["Ventas"] == 150
    assert result["comparison"]["totals"]["Ventas"] == expected_previous
    assert result["comparison"]["absolute_change"]["Ventas"] == expected_change
    assert result["comparison"]["percent_change"]["Ventas"] == pytest.approx(expected_change / expected_previous * 100)
    assert result["comparison"]["current_window"] == {"start": "2024-12-01", "end": "2024-12-15"}


def test_numeric_filters_coerce_string_input_to_the_semantic_column_type() -> None:
    sources, frames, catalog = _sources(), _frames(), _catalog()
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": [], "measure_ids": ["sales"],
                 "filters": [{"dimension_id": "sales-value", "operator": "gt", "value": "100"}], "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="project", revision=9, use_cache=False,
    )
    assert result["totals"]["Ventas"] == 900


def test_source_deletion_removes_stale_semantic_definitions_and_saved_queries() -> None:
    owner_id, company_id = "analytics-cleanup-owner", "analytics-cleanup-company"
    project_id = project_service.create_project(owner_id, company_id, "Analytics cleanup") ["project_id"]
    try:
        source = project_service.add_uploaded_sources(
            project_id, owner_id, company_id,
            [("sales.csv", None, "Sales", pd.DataFrame({"ProductID": ["001"], "Sales": [3]}))],
        )[0]
        context = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        catalog = context["catalog"]
        catalog["tables"] = [{"source_id": source["source_id"], "name": "Sales", "classification": "fact", "grain": "Una fila por producto"}]
        catalog["dimensions"] = [{
            "dimension_id": "product", "name": "Producto", "source_id": source["source_id"], "column": "ProductID", "data_type": "string",
        }]
        catalog["measures"] = [
            {"measure_id": "sales", "name": "Ventas", "source_id": source["source_id"], "expression": "SUM(Sales)", "unit": "USD", "currency": "USD", "active": True},
            {"measure_id": "dependent", "name": "Ventas derivadas", "source_id": source["source_id"], "expression": 'MEASURE("sales")', "unit": "USD", "currency": "USD", "active": True},
        ]
        catalog["hierarchies"] = []
        catalog["saved_queries"] = [{
            "query_id": "saved", "name": "Ventas por producto",
            "query": {"measure_ids": ["dependent"], "dimension_ids": ["product"], "filters": []},
        }]
        saved = project_service.save_semantic_catalog(project_id, owner_id, company_id, catalog, context["revision"])
        with pytest.raises(project_service.ConsolidationError) as conflict:
            project_service.save_semantic_catalog(project_id, owner_id, company_id, catalog, context["revision"])
        assert conflict.value.status_code == 409
        project_service.delete_source(project_id, source["source_id"], owner_id, company_id)
        after = project_service.get_semantic_catalog(project_id, owner_id, company_id)
        assert after["revision"] > saved["revision"]
        assert after["catalog"]["tables"] == []
        assert after["catalog"]["dimensions"] == []
        assert after["catalog"]["measures"] == []
        assert after["catalog"]["saved_queries"] == []
    finally:
        with project_service._lock:
            project_service._projects.pop(project_id, None)


def test_query_scopes_reject_foreign_project_context_and_currency_precision_is_exact() -> None:
    owner_id, company_id = "analytics-owner-isolation", "analytics-company-isolation"
    project_id = project_service.create_project(owner_id, company_id, "Analytics isolation") ["project_id"]
    try:
        with pytest.raises(project_service.ConsolidationError):
            project_service.get_semantic_catalog(project_id, "other-owner", company_id)
        frame = pd.DataFrame({
            "SKU": pd.Series(["00000001", "00000002"], dtype="string"),
            "Amount": pd.Series([Decimal("1234567890123456.7890"), Decimal("0.1000")], dtype=object),
        })
        source = [{"source_id": "financial", "logical_name": "Importes", "columns": ["SKU", "Amount"], "rows": 2}]
        catalog = {
            "tables": [{"source_id": "financial", "name": "Importes", "classification": "fact", "grain": "Una fila por documento"}],
            "dimensions": [{"dimension_id": "sku", "name": "SKU", "source_id": "financial", "column": "SKU", "data_type": "string"}],
            "hierarchies": [], "calendar": None, "saved_queries": [],
            "measures": [{"measure_id": "amount", "name": "Importe", "source_id": "financial", "expression": "SUM(Amount)", "unit": "USD", "currency": "USD", "active": True, "null_policy": "ignore", "aggregation_type": "additive", "dependencies": []}],
        }
        result = run_query(
            catalog=catalog, relationships=[], sources=source,
            request={"fact_source_id": "financial", "dimension_ids": [], "measure_ids": ["amount"], "filters": [], "offset": 0, "limit": 100},
            source_loader=lambda source_id: frame, owner_id=owner_id, company_id=company_id, project_id=project_id, revision=1, use_cache=False,
        )
        assert result["records"][0]["Importe"] == "1234567890123456.8890"
        assert frame["SKU"].tolist() == ["00000001", "00000002"]
    finally:
        with project_service._lock:
            project_service._projects.pop(project_id, None)


def test_numeric_string_measures_convert_to_decimal_without_changing_identifiers() -> None:
    source_frame = pd.DataFrame({
        "SKU": pd.Series(["00000001", "00000002"], dtype=object),
        "Amount": pd.Series(["12.3400", "0.1000"], dtype=object),
    })
    sources = [{"source_id": "csv-sales", "logical_name": "Ventas", "columns": ["SKU", "Amount"], "rows": 2}]
    catalog = {
        "tables": [{"source_id": "csv-sales", "name": "Ventas", "classification": "fact", "grain": "Una fila por venta"}],
        "dimensions": [], "hierarchies": [], "calendar": None, "saved_queries": [],
        "measures": [{
            "measure_id": "amount", "name": "Ventas", "source_id": "csv-sales", "expression": "SUM(Amount)",
            "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True,
            "null_policy": "ignore", "result_type": "decimal", "dependencies": [],
        }],
    }
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": "csv-sales", "dimension_ids": [], "measure_ids": ["amount"], "filters": [], "offset": 0, "limit": 100},
        source_loader=lambda source_id: source_frame, owner_id="owner", company_id="company", project_id="project", revision=2, use_cache=False,
    )
    assert result["totals"]["Ventas"] == "12.4400"
    assert source_frame["SKU"].tolist() == ["00000001", "00000002"]
    assert source_frame["Amount"].tolist() == ["12.3400", "0.1000"]

    catalog["measures"][0]["expression"] = "SUM(SKU)"
    with pytest.raises(AnalyticsQueryError, match="identificadores"):
        run_query(
            catalog=catalog, relationships=[], sources=sources,
            request={"fact_source_id": "csv-sales", "dimension_ids": [], "measure_ids": ["amount"], "filters": [], "offset": 0, "limit": 100},
            source_loader=lambda source_id: source_frame, owner_id="owner", company_id="company", project_id="project", revision=3, use_cache=False,
        )


def test_analytics_api_contracts_are_registered_and_authentication_is_required() -> None:
    client = TestClient(app)
    paths = client.get("/openapi.json").json()["paths"]
    expected = {
        "/api/v1/consolidation/projects/{project_id}/analytics/catalog": {"get", "put"},
        "/api/v1/consolidation/projects/{project_id}/analytics/validate": {"post"},
        "/api/v1/consolidation/projects/{project_id}/analytics/query": {"post"},
        "/api/v1/consolidation/projects/{project_id}/analytics/saved-queries": {"get", "post"},
        "/api/v1/consolidation/projects/{project_id}/analytics/saved-queries/{query_id}": {"delete"},
        "/api/v1/consolidation/projects/{project_id}/analytics/indicators": {"get", "post"},
        "/api/v1/consolidation/projects/{project_id}/analytics/indicators/preview": {"post"},
        "/api/v1/consolidation/projects/{project_id}/analytics/drill-through": {"post"},
    }
    for path, methods in expected.items():
        assert methods <= paths[path].keys()
    response = client.post(
        "/api/v1/consolidation/projects/not-authorized/analytics/query",
        json={"measure_ids": ["measure"]},
    )
    assert response.status_code == 401


def test_rolling_month_window_computes_sum_and_recalculates_non_additive_ratio() -> None:
    sources, catalog = _sources(), _catalog()
    catalog["dimensions"] = [item for item in catalog["dimensions"] if item["dimension_id"] != "sales-value"]
    frames = _frames()
    frames["fact"] = pd.DataFrame({
        "ProductID": ["A", "A", "A"], "Family": ["x"] * 3,
        "Sales": [100, 900, 200], "Cost": [60, 810, 100],
        "SaleDate": pd.to_datetime(["2024-01-31", "2024-02-29", "2024-03-31"]),
    })
    request = {
        "fact_source_id": "fact", "dimension_ids": ["date"], "measure_ids": ["sales", "margin"],
        "filters": [], "rolling_window": {
            "dimension_id": "date", "operation": "rolling_sum", "unit": "month", "window_size": 2,
            "as_of": "2024-03-31", "include_current_period": True, "allow_partial_history": True,
        }, "offset": 0, "limit": 100,
    }
    result = run_query(
        catalog=catalog, relationships=[], sources=sources, request=request,
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company",
        project_id="rolling", revision=1, use_cache=False,
    )
    by_period = {row["Fecha"]: row for row in result["records"]}
    assert by_period["2024-01"]["Ventas"] == 100
    assert by_period["2024-02"]["Ventas"] == 1000
    assert by_period["2024-03"]["Ventas"] == 1100
    assert by_period["2024-03"]["Margen porcentual"] == pytest.approx(190 / 1100)
    assert result["totals"]["Ventas"] == 1100


def test_rolling_window_errors_on_missing_calendar_period_when_requested() -> None:
    sources, catalog = _sources(), _catalog()
    catalog["dimensions"] = [item for item in catalog["dimensions"] if item["dimension_id"] != "sales-value"]
    frame = pd.DataFrame({"ProductID": ["A", "A"], "Family": ["x", "x"], "Sales": [10, 30],
                          "Cost": [5, 15], "SaleDate": pd.to_datetime(["2024-01-05", "2024-03-05"])})
    with pytest.raises(AnalyticsQueryError, match="períodos temporales ausentes"):
        run_query(
            catalog=catalog, relationships=[], sources=sources,
            request={"fact_source_id": "fact", "dimension_ids": ["date"], "measure_ids": ["sales"], "filters": [],
                     "rolling_window": {"dimension_id": "date", "operation": "rolling_sum", "unit": "month",
                                        "window_size": 3, "as_of": "2024-03-31", "missing_period_policy": "error"},
                     "offset": 0, "limit": 100},
            source_loader=lambda source_id: frame, owner_id="owner", company_id="company",
            project_id="rolling-gap", revision=1, use_cache=False,
        )


@pytest.mark.parametrize(("operation", "include_current", "expected"), [
    ("rolling_sum", True, 60), ("rolling_average", True, 30),
    ("rolling_min", True, 20), ("rolling_max", True, 40),
    ("cumulative_sum", True, 100), ("trailing_twelve_months", True, 100),
    ("rolling_sum", False, 60),
])
def test_calendar_rolling_operations_recalculate_months_and_cutoffs(operation: str, include_current: bool, expected: int) -> None:
    sources, catalog = _sources(), _catalog()
    catalog["dimensions"] = [item for item in catalog["dimensions"] if item["dimension_id"] != "sales-value"]
    frame = pd.DataFrame({
        "ProductID": ["A"] * 4, "Family": ["x"] * 4, "Sales": [10, 30, 20, 40], "Cost": [1, 3, 2, 4],
        "SaleDate": pd.to_datetime(["2024-01-01", "2024-01-31", "2024-02-29", "2024-03-31"]),
    })
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["date"], "measure_ids": ["sales"], "filters": [],
                 "rolling_window": {"dimension_id": "date", "operation": operation, "unit": "month",
                                    "window_size": 2, "as_of": "2024-03-31", "include_current_period": include_current,
                                    "allow_partial_history": True}, "offset": 0, "limit": 100},
        source_loader=lambda _: frame, owner_id="owner", company_id="company", project_id=f"rolling-{operation}-{include_current}",
        revision=1, use_cache=False,
    )
    march = next(row for row in result["records"] if row["Fecha"] == "2024-03")
    assert march["Ventas"] == expected
    assert result["totals"]["Ventas"] == expected


def test_daily_rolling_window_includes_leap_day_without_filling_missing_dates() -> None:
    sources, catalog = _sources(), _catalog()
    catalog["dimensions"] = [item for item in catalog["dimensions"] if item["dimension_id"] != "sales-value"]
    frame = pd.DataFrame({"ProductID": ["A"] * 3, "Family": ["x"] * 3, "Sales": [1, 2, 4], "Cost": [0, 1, 2],
                          "SaleDate": pd.to_datetime(["2024-02-28", "2024-02-29", "2024-03-01"])})
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["date"], "measure_ids": ["sales"], "filters": [],
                 "rolling_window": {"dimension_id": "date", "operation": "rolling_sum", "unit": "day",
                                    "window_size": 2, "as_of": "2024-03-01", "include_current_period": True,
                                    "allow_partial_history": True, "missing_period_policy": "ignore"}, "offset": 0, "limit": 100},
        source_loader=lambda _: frame, owner_id="owner", company_id="company", project_id="rolling-leap-day", revision=1, use_cache=False,
    )
    march = next(row for row in result["records"] if row["Fecha"] == "2024-03-01")
    assert march["Ventas"] == 6
    assert march["rolling_window"] == {"start": "2024-02-29", "end": "2024-03-01"}


def test_indicator_library_compiles_confirmed_measure_mappings_without_executing_code() -> None:
    catalog = _catalog()
    templates = list_indicators(catalog)
    assert {item["category"] for item in templates} == {"Ventas", "Finanzas", "Inventario", "Compras", "Vendedores", "Planificación"}
    assert len(templates) >= 35
    margin = compile_indicator(
        "finance.gross_margin_pct", {"sales": "sales", "cogs": "cost"}, catalog,
        measure_id="new-margin", name="Margen configuración de prueba",
    )
    assert margin["expression"] == 'DIVIDE((MEASURE("sales") - MEASURE("cost")), MEASURE("sales"))'
    assert margin["aggregation_type"] == "non_additive"
    assert margin["template_inputs"] == {"sales": "sales", "cogs": "cost"}
    normalized = validate_catalog({**catalog, "measures": [*catalog["measures"], margin]}, _sources())
    assert normalized["measures"][-1]["system_template_id"] == "finance.gross_margin_pct"
    tampered = {**margin, "expression": "MEASURE(\"sales\")"}
    with pytest.raises(AnalyticsCatalogError, match="no coincide con su plantilla"):
        validate_catalog({**catalog, "measures": [*catalog["measures"], tampered]}, _sources())

    catalog["measures"][1]["currency"] = "EUR"
    with pytest.raises(ValueError, match="monedas distintas"):
        compile_indicator("finance.gross_margin", {"sales": "sales", "cogs": "cost"}, catalog, measure_id="bad")
    with pytest.raises(ValueError, match="mapeos obligatorios"):
        compile_indicator("finance.ebitda", {"operating": "sales"}, catalog, measure_id="incomplete")
    with pytest.raises(ValueError, match="unidad compatible"):
        compile_indicator("sales.units", {"value": "sales"}, catalog, measure_id="wrong-unit")


def test_drillthrough_reapplies_dimension_context_and_paginates_authorized_fact_rows() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    detail = run_drillthrough(
        catalog=catalog, relationships=[_relationship()], sources=sources, measure_id="sales",
        request={"dimension_ids": ["family"], "measure_ids": ["sales"], "filters": [], "offset": 0, "limit": 100},
        dimension_keys={"family": "A"}, columns=["ProductID", "Sales"], offset=0, limit=1,
        source_loader=lambda source_id: frames[source_id],
    )
    assert detail["measure_name"] == "Ventas"
    assert detail["components"][0]["source_id"] == "fact"
    assert detail["components"][0]["total_rows"] == 1
    assert detail["components"][0]["records"] == [{"ProductID": "A", "Sales": 100.0}]


def test_multi_fact_drillthrough_returns_components_separately_and_rejects_unselected_dimensions() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    catalog["measures"].extend([
        {"measure_id": "purchases", "name": "Compras", "source_id": "other-fact", "expression": "SUM(Amount)",
         "aggregation_type": "additive", "active": True, "dependencies": [], "null_policy": "ignore"},
        {"measure_id": "combined", "name": "Comparación", "source_id": "fact",
         "expression": 'DIVIDE(MEASURE("sales"), MEASURE("purchases"))', "aggregation_type": "non_additive",
         "active": True, "dependencies": ["sales", "purchases"], "null_policy": "ignore"},
    ])
    detail = run_drillthrough(
        catalog=catalog, relationships=[], sources=sources, measure_id="combined",
        request={"dimension_ids": [], "measure_ids": ["combined"], "filters": [], "offset": 0, "limit": 100},
        dimension_keys={}, columns=[], offset=0, limit=20,
        source_loader=lambda source_id: frames[source_id],
    )
    assert {item["source_id"] for item in detail["components"]} == {"fact", "other-fact"}
    assert [item["total_rows"] for item in detail["components"]] == [4, 2]
    with pytest.raises(AnalyticsQueryError, match="dimensiones presentes"):
        run_drillthrough(
            catalog=catalog, relationships=[], sources=sources, measure_id="combined",
            request={"dimension_ids": [], "measure_ids": ["combined"], "filters": [], "offset": 0, "limit": 100},
            dimension_keys={"family": "A"}, columns=[], offset=0, limit=20,
            source_loader=lambda source_id: frames[source_id],
        )


def test_semi_additive_drillthrough_selects_only_latest_valid_snapshot_per_entity() -> None:
    frame = pd.DataFrame({
        "SKU": ["A", "A", "A", "B"],
        "SnapshotDate": pd.to_datetime(["2024-01-31", "2024-02-29", "2024-03-31", "2024-03-28"]),
        "Stock": [100, 150, 120, 80],
    })
    sources = [{"source_id": "inventory", "logical_name": "Inventario", "columns": list(frame.columns), "rows": len(frame)}]
    catalog = {
        "tables": [{"source_id": "inventory", "name": "Inventario", "classification": "fact", "grain": "SKU y fecha"}],
        "dimensions": [
            {"dimension_id": "product", "name": "Producto", "source_id": "inventory", "column": "SKU", "data_type": "string"},
            {"dimension_id": "snapshot-date", "name": "Fecha", "source_id": "inventory", "column": "SnapshotDate", "data_type": "date"},
        ],
        "measures": [{
            "measure_id": "closing-stock", "name": "Inventario al cierre", "source_id": "inventory",
            "expression": "SUM(Stock)", "aggregation_type": "semi_additive", "active": True, "dependencies": [],
            "semi_additive": {"temporal_dimension_id": "snapshot-date", "entity_dimension_ids": ["product"],
                              "policy": "closing_balance", "snapshot_scope": "until_cutoff",
                              "additive_dimension_ids": ["product"], "missing_date_policy": "exclude",
                              "missing_entity_policy": "error", "carry_forward": False},
        }],
    }
    detail = run_drillthrough(
        catalog=catalog, relationships=[], sources=sources, measure_id="closing-stock",
        request={"fact_source_id": "inventory", "dimension_ids": ["product"],
                 "measure_ids": ["closing-stock"], "filters": [],
                 "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}},
        dimension_keys={"product": "A"}, columns=["SKU", "SnapshotDate", "Stock"],
        columns_by_source={}, offset=0, limit=20,
        source_loader=lambda _: frame,
    )
    assert detail["components"][0]["records"] == [{"SKU": "A", "SnapshotDate": "2024-03-31T00:00:00", "Stock": 120}]

    duplicated = pd.concat([frame, frame.iloc[[2]]], ignore_index=True)
    with pytest.raises(AnalyticsQueryError, match="snapshots duplicados"):
        run_drillthrough(
            catalog=catalog, relationships=[], sources=sources, measure_id="closing-stock",
            request={"fact_source_id": "inventory", "dimension_ids": ["product"],
                     "measure_ids": ["closing-stock"], "filters": [],
                     "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}},
            dimension_keys={"product": "A"}, columns=["SKU", "SnapshotDate", "Stock"],
            columns_by_source={}, offset=0, limit=20,
            source_loader=lambda _: duplicated,
        )


def test_templated_measure_drillthrough_preserves_rolling_month_context() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    templated = compile_indicator(
        "sales.gross", {"value": "sales"}, catalog,
        measure_id="generated-sales", name="Ventas brutas", unit="USD", currency="USD",
    )
    catalog["measures"].append(templated)
    request = {
        "fact_source_id": None, "dimension_ids": ["date"], "measure_ids": ["generated-sales"],
        "filters": [], "sort_by": [], "rolling_window": {
            "dimension_id": "date", "operation": "rolling_sum", "unit": "month", "window_size": 2,
            "as_of": "2024-02-29", "include_current_period": True, "allow_partial_history": True,
        }, "visualization": {"type": "table", "dimension_id": None, "measure_id": "generated-sales"},
        "offset": 0, "limit": 100,
    }
    detail = run_drillthrough(
        catalog=catalog, relationships=[], sources=sources, measure_id="generated-sales", request=request,
        dimension_keys={"date": "2024-02"}, columns=["ProductID", "Sales"], offset=0, limit=20,
        source_loader=lambda source_id: frames[source_id],
    )
    assert detail["components"][0]["source_id"] == "fact"
    assert detail["components"][0]["total_rows"] == 3
    assert {row["ProductID"] for row in detail["components"][0]["records"]} == {"B", None}


def test_multiple_fact_measures_are_aggregated_independently_through_conformed_dimensions() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    catalog["measures"].append({
        "measure_id": "purchases", "name": "Compras", "source_id": "other-fact",
        "expression": "SUM(Amount)", "aggregation_type": "additive", "unit": "USD",
        "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore",
    })
    frames["fact"] = pd.DataFrame({
        "ProductID": ["A", "A", "A", "B"], "Family": ["ignored"] * 4,
        "Sales": [10, 20, 30, 40], "Cost": [6, 12, 18, 24],
        "SaleDate": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]),
    })
    frames["other-fact"] = pd.DataFrame({"ProductID": ["A", "A"], "Amount": [100, 200]})
    frames["product"] = pd.DataFrame({"ProductID": ["A", "B"], "Family": ["Herramientas", "Partes"]})
    purchase_relationship = {
        "relationship_id": "purchase-product", "source_id": "other-fact", "source_columns": ["ProductID"],
        "target_id": "product", "target_columns": ["ProductID"], "cardinality": "N:1",
        "filter_direction": "single", "status": "confirmed",
    }

    result = run_query(
        catalog=catalog, relationships=[_relationship(), purchase_relationship], sources=sources,
        request={"fact_source_id": None, "dimension_ids": ["family"], "measure_ids": ["sales", "purchases"], "filters": [], "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company",
        project_id="multi-fact", revision=1, use_cache=False,
    )

    by_family = {record["Familia"]: record for record in result["records"]}
    assert result["totals"] == {"Ventas": 100, "Compras": 300}
    assert by_family["Herramientas"]["Ventas"] == 60
    assert by_family["Herramientas"]["Compras"] == 300
    assert by_family["Partes"]["Ventas"] == 40
    assert by_family["Partes"]["Compras"] is None
    assert result["plan"]["execution_strategy"] == "independent_fact_aggregations"

    shares = run_query(
        catalog=catalog, relationships=[_relationship(), purchase_relationship], sources=sources,
        request={"dimension_ids": ["family"], "measure_ids": ["sales", "purchases"],
                 "share_scope": "general", "share_measure_id": "purchases"},
        source_loader=frames.get, owner_id="owner", company_id="company",
        project_id="multi-fact", revision=1, use_cache=False,
    )
    assert {row["Familia"]: row[shares["share"]["column"]] for row in shares["records"]} == {
        "Herramientas": "100.000000", "Partes": None,
    }


def test_composite_measure_recalculates_only_from_independently_aggregated_fact_values() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    catalog["measures"].append({
        "measure_id": "purchases", "name": "Compras", "source_id": "other-fact",
        "expression": "SUM(Amount)", "aggregation_type": "additive", "unit": "USD",
        "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore",
    })
    catalog["measures"].append({
        "measure_id": "sales-purchase-ratio", "name": "Relación ventas/compras", "source_id": "fact",
        "expression": 'DIVIDE(MEASURE("sales"), MEASURE("purchases"))', "aggregation_type": "non_additive",
        "unit": "ratio", "currency": "", "active": True, "dependencies": ["sales", "purchases"], "null_policy": "ignore",
    })
    frames["fact"] = pd.DataFrame({"ProductID": ["A", "A"], "Family": ["x", "x"], "Sales": [10, 20], "Cost": [6, 12], "SaleDate": pd.to_datetime(["2024-01-02", "2024-01-03"])})
    frames["other-fact"] = pd.DataFrame({"ProductID": ["A", "A"], "Amount": [100, 200]})
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": None, "dimension_ids": [], "measure_ids": ["sales-purchase-ratio"], "filters": [], "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="composite-facts", revision=1, use_cache=False,
    )
    assert result["totals"]["Relación ventas/compras"] == pytest.approx(0.1)
    assert result["records"][0]["Relación ventas/compras"] == pytest.approx(0.1)


def test_cross_fact_composite_cannot_mix_row_columns_with_aggregated_measure_values() -> None:
    sources, catalog = _sources(), _catalog()
    catalog["measures"].append({
        "measure_id": "purchases", "name": "Compras", "source_id": "other-fact",
        "expression": "SUM(Amount)", "aggregation_type": "additive", "active": True, "dependencies": [], "null_policy": "ignore",
    })
    catalog["measures"].append({
        "measure_id": "unsafe-composite", "name": "Combinación ambigua", "source_id": "fact",
        "expression": 'MEASURE("sales") + SUM(Cost)', "aggregation_type": "non_additive", "active": True,
        "dependencies": ["sales", "purchases"], "null_policy": "ignore",
    })
    with pytest.raises(AnalyticsQueryError, match="no columnas de fila"):
        build_query_plan(catalog, [], sources, {"fact_source_id": None, "dimension_ids": [], "measure_ids": ["unsafe-composite"]})


def test_catalog_persists_semi_additive_policy_and_rejects_ambiguous_snapshot_average() -> None:
    sources = [{"source_id": "inventory", "logical_name": "Inventario", "columns": ["Product", "Warehouse", "SnapshotDate", "Stock"], "rows": 3}]
    catalog = {
        "tables": [{"source_id": "inventory", "name": "Inventario", "classification": "fact", "grain": "Producto, almacén y fecha"}],
        "dimensions": [
            {"dimension_id": "product", "name": "Producto", "source_id": "inventory", "column": "Product", "key_column": "Product", "data_type": "string"},
            {"dimension_id": "warehouse", "name": "Almacén", "source_id": "inventory", "column": "Warehouse", "data_type": "string"},
            {"dimension_id": "snapshot-date", "name": "Fecha snapshot", "source_id": "inventory", "column": "SnapshotDate", "data_type": "date"},
        ],
        "measures": [{
            "measure_id": "stock", "name": "Inventario al cierre", "source_id": "inventory", "expression": "SUM(Stock)",
            "aggregation_type": "semi_additive", "active": True, "dependencies": [],
            "semi_additive": {"temporal_dimension_id": "snapshot-date", "entity_dimension_ids": ["product", "warehouse"],
                              "policy": "closing_balance", "snapshot_scope": "until_cutoff", "additive_dimension_ids": ["product", "warehouse"],
                              "missing_date_policy": "exclude", "missing_entity_policy": "error", "carry_forward": False},
        }],
    }
    normalized = validate_catalog(catalog, sources)
    assert normalized["dimensions"][0]["key_column"] == "Product"
    assert normalized["measures"][0]["semi_additive"]["entity_dimension_ids"] == ["product", "warehouse"]

    catalog["measures"][0]["semi_additive"].update({"policy": "snapshot_average", "carry_forward": True})
    with pytest.raises(AnalyticsCatalogError, match="no puede arrastrar"):
        validate_catalog(catalog, sources)


def test_catalog_allows_scalar_cross_fact_measure_but_rejects_row_expression() -> None:
    sources = [
        {"source_id": "sales", "logical_name": "Ventas", "columns": ["NetSales"], "rows": 2},
        {"source_id": "purchases", "logical_name": "Compras", "columns": ["Cost"], "rows": 2},
    ]
    catalog = {
        "measures": [
            {"measure_id": "sales", "name": "Ventas", "source_id": "sales", "expression": "SUM(NetSales)", "unit": "USD", "currency": "USD"},
            {"measure_id": "purchases", "name": "Compras", "source_id": "purchases", "expression": "SUM(Cost)", "unit": "USD", "currency": "USD"},
            {"measure_id": "margin", "name": "Margen", "source_id": "sales", "expression": 'MEASURE("sales") - MEASURE("purchases")',
             "aggregation_type": "additive", "unit": "USD", "currency": "USD", "dependencies": ["sales", "purchases"]},
        ],
    }
    assert set(validate_catalog(catalog, sources)["measures"][2]["dependencies"]) == {"sales", "purchases"}
    catalog["measures"][2]["expression"] = 'MEASURE("sales") - MEASURE("purchases") + SUM(NetSales)'
    with pytest.raises(AnalyticsCatalogError, match="sin columnas de fila"):
        validate_catalog(catalog, sources)


def test_semi_additive_closing_balance_uses_latest_snapshot_per_entity_until_cutoff() -> None:
    source_id = "inventory"
    source_frame = pd.DataFrame({
        "Product": ["A", "A", "A", "B"], "Warehouse": ["W1"] * 4,
        "SnapshotDate": pd.to_datetime(["2024-01-31", "2024-02-29", "2024-03-31", "2024-03-28"]),
        "Stock": [100, 150, 120, 80],
    })
    sources = [{"source_id": source_id, "logical_name": "Inventario", "columns": list(source_frame.columns), "rows": len(source_frame)}]
    catalog = {
        "tables": [{"source_id": source_id, "name": "Inventario", "classification": "fact", "grain": "Producto, almacén y fecha"}],
        "dimensions": [
            {"dimension_id": "product", "name": "Producto", "source_id": source_id, "column": "Product", "data_type": "string"},
            {"dimension_id": "warehouse", "name": "Almacén", "source_id": source_id, "column": "Warehouse", "data_type": "string"},
            {"dimension_id": "snapshot-date", "name": "Fecha", "source_id": source_id, "column": "SnapshotDate", "data_type": "date"},
        ],
        "hierarchies": [], "calendar": {"source_id": source_id, "column": "SnapshotDate", "fiscal_start_month": 1}, "saved_queries": [],
        "measures": [{
            "measure_id": "closing-stock", "name": "Inventario al cierre", "source_id": source_id,
            "expression": "SUM(Stock)", "aggregation_type": "semi_additive", "unit": "unidades",
            "active": True, "null_policy": "ignore", "dependencies": [],
            "semi_additive": {
                "temporal_dimension_id": "snapshot-date", "entity_dimension_ids": ["product", "warehouse"],
                "policy": "closing_balance", "snapshot_scope": "until_cutoff",
                "additive_dimension_ids": ["product", "warehouse"], "missing_date_policy": "exclude",
                "missing_entity_policy": "error", "carry_forward": False,
            },
        }],
    }
    result = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": source_id, "dimension_ids": ["product"], "measure_ids": ["closing-stock"], "filters": [],
                 "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
        source_loader=lambda _: source_frame, owner_id="owner", company_id="company", project_id="inventory-close", revision=1, use_cache=False,
    )
    by_product = {record["Producto"]: record["Inventario al cierre"] for record in result["records"]}
    assert by_product == {"A": 120, "B": 80}
    assert result["totals"]["Inventario al cierre"] == 200

    config = catalog["measures"][0]["semi_additive"]
    config["snapshot_scope"] = "global_common_date"
    with pytest.raises(AnalyticsQueryError, match="entidades sin snapshot en la última fecha global común"):
        run_query(
            catalog=catalog, relationships=[], sources=sources,
            request={"fact_source_id": source_id, "dimension_ids": [], "measure_ids": ["closing-stock"], "filters": [],
                     "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
            source_loader=lambda _: source_frame, owner_id="owner", company_id="company", project_id="inventory-common-date", revision=2, use_cache=False,
        )
    config["missing_entity_policy"] = "exclude"
    common_date = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": source_id, "dimension_ids": [], "measure_ids": ["closing-stock"], "filters": [],
                 "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
        source_loader=lambda _: source_frame, owner_id="owner", company_id="company", project_id="inventory-common-date", revision=2, use_cache=False,
    )
    assert common_date["totals"]["Inventario al cierre"] == 120

    config["snapshot_scope"] = "exact_date"
    config["missing_entity_policy"] = "error"
    with pytest.raises(AnalyticsQueryError, match="entidades sin snapshot en la fecha exacta de corte"):
        run_query(
            catalog=catalog, relationships=[], sources=sources,
            request={"fact_source_id": source_id, "dimension_ids": [], "measure_ids": ["closing-stock"], "filters": [],
                     "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
            source_loader=lambda _: source_frame, owner_id="owner", company_id="company", project_id="inventory-exact-date", revision=3, use_cache=False,
        )
    config["snapshot_scope"] = "within_period"
    config["carry_forward"] = True
    extended_frame = pd.concat([source_frame, pd.DataFrame({
        "Product": ["C"], "Warehouse": ["W1"], "SnapshotDate": pd.to_datetime(["2024-02-20"]), "Stock": [40],
    })], ignore_index=True)
    carried = run_query(
        catalog=catalog, relationships=[], sources=sources,
        request={"fact_source_id": source_id, "dimension_ids": ["product"], "measure_ids": ["closing-stock"], "filters": [],
                 "time_context": {"dimension_id": "snapshot-date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
        source_loader=lambda _: extended_frame, owner_id="owner", company_id="company", project_id="inventory-carry", revision=4, use_cache=False,
    )
    carried_by_product = {record["Producto"]: record["Inventario al cierre"] for record in carried["records"]}
    assert carried_by_product == {"A": 120, "B": 80, "C": 40}
    assert carried["totals"]["Inventario al cierre"] == 240


def test_semi_additive_rejects_duplicate_entity_snapshot_dates() -> None:
    source_frame = pd.DataFrame({
        "Product": ["A", "A"], "SnapshotDate": pd.to_datetime(["2024-03-31", "2024-03-31"]), "Stock": [120, 125],
    })
    sources = [{"source_id": "inventory", "logical_name": "Inventario", "columns": list(source_frame.columns), "rows": 2}]
    catalog = {
        "tables": [{"source_id": "inventory", "name": "Inventario", "classification": "fact", "grain": "Producto y fecha"}],
        "dimensions": [
            {"dimension_id": "product", "name": "Producto", "source_id": "inventory", "column": "Product", "data_type": "string"},
            {"dimension_id": "date", "name": "Fecha", "source_id": "inventory", "column": "SnapshotDate", "data_type": "date"},
        ],
        "hierarchies": [], "calendar": None, "saved_queries": [],
        "measures": [{
            "measure_id": "stock", "name": "Inventario", "source_id": "inventory", "expression": "SUM(Stock)",
            "aggregation_type": "semi_additive", "active": True, "null_policy": "ignore", "dependencies": [],
            "semi_additive": {
                "temporal_dimension_id": "date", "entity_dimension_ids": ["product"], "policy": "closing_balance",
                "snapshot_scope": "until_cutoff", "additive_dimension_ids": ["product"],
                "missing_date_policy": "exclude", "missing_entity_policy": "error", "carry_forward": False,
            },
        }],
    }
    with pytest.raises(AnalyticsQueryError, match="duplicados.*entidad y fecha"):
        run_query(
            catalog=catalog, relationships=[], sources=sources,
            request={"fact_source_id": "inventory", "dimension_ids": [], "measure_ids": ["stock"], "filters": [],
                     "time_context": {"dimension_id": "date", "operation": "mtd", "as_of": "2024-03-31"}, "offset": 0, "limit": 100},
            source_loader=lambda _: source_frame, owner_id="owner", company_id="company", project_id="duplicate-stock", revision=1, use_cache=False,
        )


def test_temporal_comparisons_include_grouped_results_not_only_grand_totals() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    frames["fact"] = pd.DataFrame({
        "ProductID": ["A", "A", "B", "B", "C"], "Family": ["ignored"] * 5,
        "Sales": [100, 150, 40, 80, 50], "Cost": [60, 90, 20, 40, 25],
        "SaleDate": pd.to_datetime(["2023-12-15", "2024-12-15", "2023-12-15", "2024-12-15", "2023-12-15"]),
    })
    frames["product"] = pd.DataFrame({"ProductID": ["A", "B", "C"], "Family": ["Herramientas", "Partes", "Antiguos"]})
    result = run_query(
        catalog=catalog, relationships=[_relationship()], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["family"], "measure_ids": ["sales"], "filters": [],
                 "time_context": {"dimension_id": "date", "operation": "mtd", "as_of": "2024-12-15",
                                  "comparison": "same_period_last_year", "comparison_mode": "equivalent_to_date"},
                 "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="group-comparison", revision=1, use_cache=False,
    )
    compared = {record["Familia"]: record for record in result["comparison"]["records"]}
    assert compared["Herramientas"]["totals"]["Ventas"] == 100
    assert compared["Herramientas"]["absolute_change"]["Ventas"] == 50
    assert compared["Herramientas"]["percent_change"]["Ventas"] == 50
    assert compared["Partes"]["absolute_change"]["Ventas"] == 40
    assert compared["Antiguos"]["totals"]["Ventas"] == 50
    assert compared["Antiguos"]["absolute_change"]["Ventas"] is None
    current_only = next(row for row in result["records"] if row["Familia"] == "Antiguos")
    assert current_only["Ventas"] is None


def test_subtotals_are_reaggregated_and_structured_independently_of_detail_rows() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    catalog["dimensions"].append({
        "dimension_id": "product-key", "name": "Producto", "source_id": "product",
        "column": "Family", "key_column": "ProductID", "data_type": "string",
    })
    catalog["dimensions"][0]["key_column"] = "Family"
    frames["product"] = pd.DataFrame({"ProductID": ["A", "B"], "Family": ["Misma etiqueta", "Misma etiqueta"]})
    result = run_query(
        catalog=catalog, relationships=[_relationship()], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["family", "product-key"], "measure_ids": ["sales", "margin"],
                 "filters": [], "include_subtotals": True, "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="subtotal-project", revision=1, use_cache=False,
    )
    details = [row for row in result["records"] if row["row_type"] == "detail"]
    subtotals = [row for row in result["records"] if row["row_type"] == "subtotal"]
    grand_total = next(row for row in result["records"] if row["row_type"] == "grand_total")
    assert len(details) == 3
    assert len(subtotals) == 2
    assert len({row["dimension_keys"]["product-key"] for row in details if row["Familia"] == "Misma etiqueta"}) == 2
    assert grand_total["Ventas"] == 1_000
    assert grand_total["Margen porcentual"] == pytest.approx(0.13)
    assert result["detail_rows"] == 3


def test_backend_matrix_has_exact_row_column_and_grand_totals() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    result = run_query(
        catalog=catalog, relationships=[_relationship()], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["family", "date"], "measure_ids": ["sales"], "filters": [],
                 "matrix": {"column_dimension_id": "family", "measure_id": "sales"}, "offset": 0, "limit": 1},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="matrix-project", revision=1, use_cache=False,
    )
    matrix = result["matrix"]
    assert matrix["grand_total"] == 1_000
    assert len(matrix["rows"]) == 1
    assert matrix["total_rows"] == 3
    assert matrix["offset"] == 0
    assert matrix["limit"] == 1
    assert sum(value for value in matrix["column_totals"].values() if value is not None) == 1_000
    assert all("total" in row for row in matrix["rows"])


def test_hierarchy_drill_filters_by_stable_member_key() -> None:
    sources, catalog, frames = _sources(), _catalog(), _frames()
    catalog["dimensions"].append({
        "dimension_id": "product-key", "name": "Producto", "source_id": "product",
        "column": "Family", "key_column": "ProductID", "data_type": "string",
    })
    catalog["hierarchies"] = [{"hierarchy_id": "family-product", "name": "Familia a producto", "levels": ["family", "product-key"]}]
    frames["product"] = pd.DataFrame({"ProductID": ["A", "B"], "Family": ["Misma etiqueta", "Misma etiqueta"]})
    result = run_query(
        catalog=catalog, relationships=[_relationship()], sources=sources,
        request={"fact_source_id": "fact", "dimension_ids": ["product-key"], "measure_ids": ["sales"], "filters": [],
                 "drill_context": {"hierarchy_id": "family-product", "level_index": 1, "path": ["Misma etiqueta"]},
                 "offset": 0, "limit": 100},
        source_loader=lambda source_id: frames[source_id], owner_id="owner", company_id="company", project_id="drill-project", revision=1, use_cache=False,
    )
    assert {row["dimension_keys"]["product-key"] for row in result["records"]} == {"A", "B"}
    assert sum(row["Ventas"] for row in result["records"]) == 1_000


def test_shares_reaggregate_before_paging_and_respect_scope():
    frames = _frames()
    query = {"fact_source_id": "fact", "measure_ids": ["sales"], "dimension_ids": ["family", "date"],
             "filters": [{"dimension_id": "family", "operator": "eq", "value": "B"}]}

    def share(mode, **overrides):
        answer = run_query(catalog=_catalog(), relationships=[_relationship()], sources=_sources(),
                           request={**query, "share_scope": mode, **overrides}, source_loader=frames.get,
                           owner_id="qa", company_id="qa_co", project_id="share-test", revision=1, use_cache=False)
        return [r[answer["share"]["column"]] for r in answer["records"]]

    assert sorted(share("general")) == ["40.000000", "50.000000"]
    assert sorted(share("filtered")) == ["44.444444", "55.555556"]
    assert sorted(share("parent", filters=[{"dimension_id": "family", "operator": "in", "value": ["A","B"]}])) == [
        "100.000000", "44.444444", "55.555556"]
    assert share("parent", offset=1, limit=1) == share("parent")[1:]
    assert share("parent", include_subtotals=True)[-2:] == ["100.000000", "100.000000"]
    # La participación de un margen usa el margen recalculado del total (13 %).
    assert share("general", measure_ids=["margin"], include_subtotals=True)[-1] == "76.923077"
    frames["fact"]["Sales"] = [0, -100, 100, 0]
    assert share("filtered") == [None, None]
    with pytest.raises(AnalyticsQueryError):
        share("filtered", share_measure_id="unknown")
