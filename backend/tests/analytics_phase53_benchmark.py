"""Benchmark sintético de consultas semánticas Fase 5.3; no accede a servicios ni APIs."""

from __future__ import annotations

import argparse
from decimal import Decimal
import json
import platform
import statistics
import sys
from threading import Event, Thread
from time import perf_counter, sleep
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

try:
    import psutil
except ImportError:  # pragma: no cover - herramienta de desarrollo opcional
    psutil = None

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.consolidation.analytics.engine import run_query


def _synthetic_context(rows: int) -> tuple[list[dict], dict, list[dict], dict[str, pd.DataFrame]]:
    product_count = max(2, rows // 10)
    products = pd.DataFrame({
        "ProductID": np.arange(product_count, dtype="int64"),
        "ProductName": [f"Product-{index:06d}" for index in range(product_count)],
        "Family": [f"Family-{index % 20:02d}" for index in range(product_count)],
        "FamilyID": [index % 20 for index in range(product_count)],
    })
    sales_index = np.arange(rows, dtype="int64")
    sales = pd.DataFrame({
        "ProductID": sales_index % product_count,
        "Qty": sales_index % 7 + 1,
        "Amount": sales_index % 100 + 1,
        "SaleDate": pd.to_datetime(np.where(sales_index % 2, "2025-12-15", "2024-12-15")),
    })
    purchase_count = max(1, rows // 2)
    purchase_index = np.arange(purchase_count, dtype="int64")
    purchases = pd.DataFrame({
        "ProductID": purchase_index % product_count,
        "Qty": purchase_index % 5 + 1,
        "Amount": purchase_index % 200 + 1,
    })
    inventory_ids = np.repeat(np.arange(product_count, dtype="int64"), 2)
    inventory_dates = np.tile(pd.to_datetime(["2025-12-01", "2025-12-15"]), product_count)
    inventory = pd.DataFrame({
        "ProductID": inventory_ids,
        "SnapshotDate": inventory_dates,
        "Stock": 12 + inventory_ids % 4 + (inventory_dates == pd.Timestamp("2025-12-15")),
    })
    frames = {"products": products, "sales": sales, "purchases": purchases, "inventory": inventory}
    sources = [
        {"source_id": source_id, "logical_name": source_id.title(), "columns": list(frame.columns), "rows": len(frame)}
        for source_id, frame in frames.items()
    ]
    catalog = {
        "tables": [
            {"source_id": "products", "name": "Products", "classification": "dimension", "grain": "One row per product"},
            {"source_id": "sales", "name": "Sales", "classification": "fact", "grain": "One row per sales line"},
            {"source_id": "purchases", "name": "Purchases", "classification": "fact", "grain": "One row per purchase line"},
            {"source_id": "inventory", "name": "Inventory", "classification": "fact", "grain": "One row per product snapshot"},
        ],
        "dimensions": [
            {"dimension_id": "family", "name": "Family", "source_id": "products", "column": "Family", "key_column": "FamilyID", "data_type": "string"},
            {"dimension_id": "product", "name": "Product", "source_id": "products", "column": "ProductName", "key_column": "ProductID", "data_type": "string"},
            {"dimension_id": "sale-date", "name": "Sale date", "source_id": "sales", "column": "SaleDate", "data_type": "date"},
            {"dimension_id": "inventory-date", "name": "Inventory date", "source_id": "inventory", "column": "SnapshotDate", "data_type": "date"},
        ],
        "hierarchies": [],
        "measures": [
            {"measure_id": "sales", "name": "Sales", "source_id": "sales", "expression": "SUM(Amount)", "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore"},
            {"measure_id": "purchases", "name": "Purchases", "source_id": "purchases", "expression": "SUM(Amount)", "aggregation_type": "additive", "unit": "USD", "currency": "USD", "active": True, "dependencies": [], "null_policy": "ignore"},
            {"measure_id": "stock", "name": "Closing stock", "source_id": "inventory", "expression": "SUM(Stock)", "aggregation_type": "semi_additive", "unit": "units", "currency": "", "active": True, "dependencies": [], "null_policy": "ignore",
             "semi_additive": {"temporal_dimension_id": "inventory-date", "entity_dimension_ids": ["product"], "policy": "closing_balance", "snapshot_scope": "until_cutoff", "additive_dimension_ids": ["family", "product"], "missing_date_policy": "error", "missing_entity_policy": "error", "carry_forward": False}},
        ],
        "calendar": {"source_id": "sales", "column": "SaleDate", "fiscal_start_month": 1},
        "saved_queries": [],
    }
    relationships = [
        {"relationship_id": f"{source_id}-products", "source_id": source_id, "source_columns": ["ProductID"], "target_id": "products", "target_columns": ["ProductID"], "cardinality": "N:1", "filter_direction": "single", "status": "confirmed"}
        for source_id in ("sales", "purchases", "inventory")
    ]
    return sources, catalog, relationships, frames


def _query_cases(rows: int, sources: list[dict], catalog: dict, relationships: list[dict], frames: dict[str, pd.DataFrame]) -> dict[str, dict]:
    load = lambda source_id: frames[source_id]
    scope = {"owner_id": "benchmark-owner", "company_id": "benchmark-company", "project_id": f"benchmark-{rows}", "revision": 1}
    common = {"catalog": catalog, "relationships": relationships, "sources": sources, "source_loader": load, **scope, "use_cache": False}
    definitions = {
        "multi_fact": {"fact_source_id": None, "dimension_ids": ["family"], "measure_ids": ["sales", "purchases"], "filters": [], "offset": 0, "limit": 100},
        "closing_snapshot": {"fact_source_id": "inventory", "dimension_ids": ["family"], "measure_ids": ["stock"], "filters": [], "time_context": {"dimension_id": "inventory-date", "operation": "mtd", "as_of": "2025-12-15"}, "offset": 0, "limit": 100},
        "grouped_yoy": {"fact_source_id": "sales", "dimension_ids": ["family"], "measure_ids": ["sales"], "filters": [], "time_context": {"dimension_id": "sale-date", "operation": "mtd", "as_of": "2025-12-15", "comparison": "same_period_last_year", "comparison_mode": "equivalent_to_date"}, "offset": 0, "limit": 100},
        "subtotals": {"fact_source_id": "sales", "dimension_ids": ["family", "product"], "measure_ids": ["sales"], "filters": [], "include_subtotals": True, "offset": 0, "limit": 100},
        "matrix": {"fact_source_id": "sales", "dimension_ids": ["family", "sale-date"], "measure_ids": ["sales"], "filters": [], "matrix": {"column_dimension_id": "family", "measure_id": "sales"}, "offset": 0, "limit": 100},
    }
    return {
        name: {"request": request, "execute": lambda request=request: run_query(**common, request=request)}
        for name, request in definitions.items()
    }


def _number(value: Any) -> Decimal:
    return Decimal(str(value))


def _sample_rss(stop: Event, peak: list[int]) -> None:
    if psutil is None:
        return
    process = psutil.Process()
    while not stop.is_set():
        peak[0] = max(peak[0], process.memory_info().rss)
        sleep(0.01)


def _check_exactness(name: str, result: dict, expected_sales: int, expected_purchases: int, expected_stock: int) -> None:
    if name == "multi_fact":
        assert _number(result["totals"]["Sales"]) == expected_sales
        assert _number(result["totals"]["Purchases"]) == expected_purchases
    elif name == "closing_snapshot":
        assert _number(result["totals"]["Closing stock"]) == expected_stock
    elif name == "grouped_yoy":
        assert result["comparison"] is not None
        assert len(result["comparison"]["records"]) == 20
    elif name == "subtotals":
        assert _number(result["totals"]["Sales"]) == expected_sales
        assert result["total_rows"] > result["detail_rows"]
    elif name == "matrix":
        assert _number(result["matrix"]["grand_total"]) == expected_sales


def run(sizes: list[int], repeats: int) -> dict[str, Any]:
    report: dict[str, Any] = {
        "python": __import__("sys").version.split()[0], "pandas": pd.__version__, "machine": platform.machine(),
        "repeats": repeats, "engine": "Pandas semantic engine; in-memory DataFrames; cache disabled; no API/PostgreSQL",
        "rss_measurement": "process RSS sampled every 10 ms across all scenarios for a row size; peak minus baseline is informative only for this process",
        "results": [],
    }
    if psutil is not None:
        report["available_memory_start_bytes"] = psutil.virtual_memory().available
    for rows in sizes:
        setup_started = perf_counter()
        sources, catalog, relationships, frames = _synthetic_context(rows)
        cases = _query_cases(rows, sources, catalog, relationships, frames)
        setup_ms = (perf_counter() - setup_started) * 1_000
        baseline_rss = psutil.Process().memory_info().rss if psutil is not None else None
        peak = [baseline_rss or 0]
        stop = Event()
        sampler = Thread(target=_sample_rss, args=(stop, peak), daemon=True)
        sampler.start()
        scenario_results: dict[str, Any] = {}
        try:
            expected_sales = int(frames["sales"]["Amount"].sum())
            expected_purchases = int(frames["purchases"]["Amount"].sum())
            expected_stock = int(sum(12 + index % 4 + 1 for index in range(max(2, rows // 10))))
            for name, case in cases.items():
                wall_times = []
                engine_times = []
                stable_result = None
                for _ in range(repeats):
                    started = perf_counter()
                    result = case["execute"]()
                    wall_times.append((perf_counter() - started) * 1_000)
                    engine_times.append(float(result["performance"]["total_ms"]))
                    _check_exactness(name, result, expected_sales, expected_purchases, expected_stock)
                    comparable = {key: result.get(key) for key in ("records", "totals", "comparison", "matrix", "total_rows")}
                    if stable_result is not None and comparable != stable_result:
                        raise AssertionError(f"El caso {name} varió entre repeticiones a {rows} filas.")
                    stable_result = comparable
                scenario_results[name] = {
                    "wall_median_ms": round(statistics.median(wall_times), 3),
                    "engine_median_ms": round(statistics.median(engine_times), 3),
                    "wall_repeats_ms": [round(value, 3) for value in wall_times],
                    "groups": stable_result["total_rows"],
                }
        finally:
            stop.set()
            sampler.join(timeout=1)
        report["results"].append({
            "sales_rows": len(frames["sales"]), "purchase_rows": len(frames["purchases"]),
            "inventory_snapshot_rows": len(frames["inventory"]), "product_rows": len(frames["products"]),
            "setup_ms": round(setup_ms, 3),
            "rss_baseline_bytes": baseline_rss,
            "rss_peak_bytes": peak[0] or None,
            "rss_delta_bytes": max(0, peak[0] - baseline_rss) if baseline_rss else None,
            "scenarios": scenario_results,
        })
        del cases, frames, sources, catalog, relationships
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="1000,10000,50000,100000")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--verbose", action="store_true", help="Incluye tiempos de cada repetición en vez de solo medianas.")
    arguments = parser.parse_args()
    sizes = [int(value) for value in arguments.sizes.split(",") if value.strip()]
    if not sizes or any(value <= 0 or value > 100_000 for value in sizes) or not 1 <= arguments.repeats <= 10:
        parser.error("Use tamaños entre 1 y 100.000 filas y entre 1 y 10 repeticiones.")
    report = run(sizes, arguments.repeats)
    if not arguments.verbose:
        report["results"] = [{
            key: value for key, value in item.items() if key != "scenarios"
        } | {
            "scenarios": {
                name: {key: value for key, value in result.items() if key != "wall_repeats_ms"}
                for name, result in item["scenarios"].items()
            },
        } for item in report["results"]]
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()