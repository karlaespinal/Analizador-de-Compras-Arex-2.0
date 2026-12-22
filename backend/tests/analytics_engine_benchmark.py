"""Comparación aislada Pandas/DuckDB para la Fase 5 (no accede a servicios ni APIs)."""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import statistics
import tempfile
from threading import Event, Thread
from time import perf_counter, sleep
from typing import Any

import numpy as np
import pandas as pd

try:
    import psutil
except ImportError:  # pragma: no cover - herramienta de desarrollo opcional
    psutil = None

try:
    import duckdb
except ImportError:  # pragma: no cover - la dependencia permanece opcional
    duckdb = None


def _frames(rows: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    product_count = max(1, rows // 10)
    indexes = np.arange(rows, dtype="int64")
    product_ids = indexes % product_count
    facts = pd.DataFrame({
        "product_id": product_ids,
        "amount": (indexes % 100_000).astype("float64") / 100,
        "quantity": (indexes % 17 + 1).astype("int64"),
        "sale_date": pd.Timestamp("2023-01-01") + pd.to_timedelta(indexes % 730, unit="D"),
        "decimal_amount": [Decimal(int(value % 100_000)).scaleb(-4) for value in indexes],
    })
    products = pd.DataFrame({
        "product_id": np.arange(product_count, dtype="int64"),
        "family": [f"Family-{value % 20:02d}" for value in range(product_count)],
    })
    return facts, products


def _sample_rss(stop: Event, peak: list[int]) -> None:
    if psutil is None:
        return
    process = psutil.Process()
    while not stop.is_set():
        peak[0] = max(peak[0], process.memory_info().rss)
        sleep(0.01)


def _run_pandas(fact_path: Path, product_path: Path) -> list[tuple[Any, ...]]:
    facts = pd.read_parquet(fact_path)
    products = pd.read_parquet(product_path)
    selected = facts.loc[(facts["amount"] >= 2) & (facts["sale_date"] >= pd.Timestamp("2023-07-01"))]
    joined = selected.merge(products, how="left", on="product_id", validate="many_to_one", sort=False)
    joined["month"] = joined["sale_date"].dt.strftime("%Y-%m")
    result = joined.groupby(["family", "month"], dropna=False, sort=False, observed=True).agg(
        amount_sum=("amount", "sum"),
        amount_avg=("amount", "mean"),
        distinct_products=("product_id", "nunique"),
        decimal_sum=("decimal_amount", "sum"),
    ).reset_index().sort_values(["family", "month"])
    return [tuple(row) for row in result.itertuples(index=False, name=None)]


def _run_duckdb(fact_path: Path, product_path: Path) -> list[tuple[Any, ...]]:
    connection = duckdb.connect(database=":memory:")
    try:
        rows = connection.execute(
            """
            SELECT d.family,
                   strftime(f.sale_date, '%Y-%m') AS month,
                   SUM(f.amount) AS amount_sum,
                   AVG(f.amount) AS amount_avg,
                   COUNT(DISTINCT f.product_id) AS distinct_products,
                   SUM(f.decimal_amount) AS decimal_sum
            FROM read_parquet(?) AS f
            LEFT JOIN read_parquet(?) AS d ON f.product_id = d.product_id
            WHERE f.amount >= ? AND f.sale_date >= ?
            GROUP BY d.family, month
            ORDER BY d.family, month
            """,
            [str(fact_path), str(product_path), 2, date(2023, 7, 1)],
        ).fetchall()
        return rows
    finally:
        connection.close()


def _assert_equivalent(pandas_rows: list[tuple[Any, ...]], duckdb_rows: list[tuple[Any, ...]]) -> None:
    if len(pandas_rows) != len(duckdb_rows):
        raise AssertionError(f"Cantidad de grupos distinta: Pandas={len(pandas_rows)}, DuckDB={len(duckdb_rows)}")
    for pandas_row, duckdb_row in zip(pandas_rows, duckdb_rows, strict=True):
        if pandas_row[:2] != duckdb_row[:2] or pandas_row[4] != duckdb_row[4] or pandas_row[5] != duckdb_row[5]:
            raise AssertionError(f"Resultado categórico/Decimal distinto: {pandas_row!r} != {duckdb_row!r}")
        if any(not np.isclose(float(pandas_row[index]), float(duckdb_row[index]), rtol=1e-12, atol=1e-12) for index in (2, 3)):
            raise AssertionError(f"SUM/AVG no equivalente: {pandas_row!r} != {duckdb_row!r}")


def _measure(function, fact_path: Path, product_path: Path, repeats: int) -> dict[str, Any]:
    durations = []
    expected = None
    peak = [psutil.Process().memory_info().rss if psutil is not None else 0]
    stop = Event()
    sampler = Thread(target=_sample_rss, args=(stop, peak), daemon=True)
    sampler.start()
    try:
        for _ in range(repeats):
            started = perf_counter()
            result = function(fact_path, product_path)
            durations.append((perf_counter() - started) * 1_000)
            if expected is not None:
                _assert_equivalent(expected, result)
            expected = result
    finally:
        stop.set()
        sampler.join(timeout=1)
    return {
        "median_ms": round(statistics.median(durations), 3),
        "repeats_ms": [round(value, 3) for value in durations],
        "rss_peak_bytes": peak[0] or None,
        "groups": len(expected or []),
    }


def run(sizes: list[int], repeats: int) -> dict[str, Any]:
    report: dict[str, Any] = {
        "python": __import__("sys").version.split()[0],
        "pandas": pd.__version__,
        "pyarrow": __import__("pyarrow").__version__,
        "duckdb_available": duckdb is not None,
        "duckdb": getattr(duckdb, "__version__", None),
        "repeats": repeats,
        "sampling": "Parquet read + numeric/date filter + many-to-one join + family/month groupby + SUM/AVG/COUNT DISTINCT/Decimal SUM",
        "results": [],
    }
    with tempfile.TemporaryDirectory(prefix="arex-analytics-bench-", dir=Path(__file__).parent) as temporary_directory:
        directory = Path(temporary_directory)
        for rows in sizes:
            facts, products = _frames(rows)
            fact_path, product_path = directory / "facts.parquet", directory / "products.parquet"
            facts.to_parquet(fact_path, index=False)
            products.to_parquet(product_path, index=False)
            pandas_result = _measure(_run_pandas, fact_path, product_path, repeats)
            result: dict[str, Any] = {"rows": rows, "pandas": pandas_result}
            if duckdb is not None:
                duckdb_result = _measure(_run_duckdb, fact_path, product_path, repeats)
                _assert_equivalent(_run_pandas(fact_path, product_path), _run_duckdb(fact_path, product_path))
                result["duckdb"] = duckdb_result
            report["results"].append(result)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="1000,10000,50000,100000")
    parser.add_argument("--repeats", type=int, default=3)
    arguments = parser.parse_args()
    sizes = [int(value) for value in arguments.sizes.split(",") if value.strip()]
    if not sizes or any(value <= 0 or value > 100_000 for value in sizes) or not 1 <= arguments.repeats <= 10:
        parser.error("Use tamaños entre 1 y 100.000 filas y entre 1 y 10 repeticiones.")
    print(json.dumps(run(sizes, arguments.repeats), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()