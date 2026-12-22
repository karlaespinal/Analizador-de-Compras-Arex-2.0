"""Benchmark reproducible en memoria del motor de transformaciones."""

from __future__ import annotations

import argparse
import gc
import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
from time import perf_counter, sleep

import pandas as pd
import openpyxl
import psutil
import pyarrow

from backend.services.consolidation import storage, transforms

BENCHMARK_CASES = (1_000, 10_000, 50_000, 100_000, 500_000)


class PeakMemorySampler:
    def __init__(self) -> None:
        self._process = psutil.Process()
        self._stop = threading.Event()
        self.peak_bytes = self._process.memory_info().rss
        self._thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self) -> None:
        while not self._stop.is_set():
            try:
                self.peak_bytes = max(self.peak_bytes, self._process.memory_info().rss)
            except psutil.Error:
                return
            sleep(0.01)

    def __enter__(self) -> "PeakMemorySampler":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=1)


def _read_csv(payload: str, *, sku_column: str | None = None) -> pd.DataFrame:
    return pd.read_csv(StringIO(payload), dtype={"SKU": "string"} if sku_column else None)


def run_case(rows: int) -> dict[str, int | float | str | None]:
    if rows < 1 or rows > 500_000:
        raise ValueError("El benchmark acepta entre 1 y 500.000 filas por tabla.")
    process = psutil.Process()
    baseline_rss = process.memory_info().rss
    stages: dict[str, float] = {}
    with PeakMemorySampler() as sampler:
        keys = [f"{index:08d}" for index in range(rows)]
        sales_payload = pd.DataFrame({"SKU": keys, "Amount": [(index % 97) + 1 for index in range(rows)]}).to_csv(index=False)
        product_payload = pd.DataFrame({"SKU": keys, "Family": [f"F{index % 20:02d}" for index in range(rows)]}).to_csv(index=False)

        started = perf_counter()
        sales = _read_csv(sales_payload, sku_column="SKU")
        products = _read_csv(product_payload, sku_column="SKU")
        stages["read_ms"] = (perf_counter() - started) * 1_000
        del sales_payload, product_payload, keys
        gc.collect()

        started = perf_counter()
        sales["Amount"] = pd.to_numeric(sales["Amount"], errors="coerce")
        sales = transforms._apply_operation(sales, {
            "type": "calculated_column",
            "parameters": {"new_name": "DoubleAmount", "expression": "Amount * 2"},
        }, lambda _: sales)
        stages["transform_ms"] = (perf_counter() - started) * 1_000

        join_params = {
            "left_columns": ["SKU"], "right_columns": ["SKU"],
            "how": "left", "columns": ["Family"],
        }
        started = perf_counter()
        preflight = transforms.diagnose_join(sales, products, join_params)
        if preflight["blocked"]:
            raise RuntimeError(f"El caso excedió el preflight seguro: {preflight}")
        joined = transforms._run_join(sales, products, join_params)
        stages["join_ms"] = (perf_counter() - started) * 1_000

        started = perf_counter()
        quality = transforms.analyze_quality(joined, [
            {"rule_id": "sku-required", "name": "SKU requerido", "type": "required", "columns": ["SKU"]},
            {"rule_id": "amount-range", "name": "Importe permitido", "type": "range", "columns": ["Amount"], "minimum": 0},
        ], lambda _: products, limit=1)
        stages["quality_ms"] = (perf_counter() - started) * 1_000

        started = perf_counter()
        xlsx_bytes, _ = storage._snapshot_bytes(joined)
        stages["xlsx_materialize_ms"] = (perf_counter() - started) * 1_000
        parquet_bytes = None
        try:
            started = perf_counter()
            buffer = BytesIO()
            joined.to_parquet(buffer, index=False)
            parquet_bytes = len(buffer.getvalue())
            stages["parquet_materialize_ms"] = (perf_counter() - started) * 1_000
        except (ImportError, ValueError, ModuleNotFoundError):
            stages["parquet_materialize_ms"] = -1
        gc.collect()
        peak_rss = sampler.peak_bytes

    assert len(joined) == rows
    assert quality["analysis_mode"] == "complete"
    return {
        "rows_per_table": rows,
        "columns_per_input": 2,
        "read_ms": round(stages["read_ms"], 2),
        "transform_ms": round(stages["transform_ms"], 2),
        "join_preflight_and_execution_ms": round(stages["join_ms"], 2),
        "quality_ms": round(stages["quality_ms"], 2),
        "xlsx_materialize_ms": round(stages["xlsx_materialize_ms"], 2),
        "parquet_materialize_ms": round(stages["parquet_materialize_ms"], 2),
        "input_frame_bytes": int(sales.memory_usage(index=True, deep=True).sum() + products.memory_usage(index=True, deep=True).sum()),
        "output_frame_bytes": int(joined.memory_usage(index=True, deep=True).sum()),
        "xlsx_snapshot_bytes": len(xlsx_bytes),
        "parquet_bytes": parquet_bytes,
        "preflight_estimated_bytes": preflight["estimated_output_memory_bytes"],
        "peak_rss_bytes": peak_rss,
        "rss_delta_bytes": max(0, peak_rss - baseline_rss),
        "output_rows": len(joined),
        "quality_violations": quality["rule_violations"],
    }


def run_concurrent_case(rows: int, workers: int, repeats: int = 3) -> dict[str, int | float | list | str]:
    if workers < 1 or workers > 4:
        raise ValueError("El benchmark concurrente acepta entre uno y cuatro workers.")
    if repeats < 1 or repeats > 5:
        raise ValueError("El benchmark concurrente acepta entre una y cinco repeticiones.")
    process = psutil.Process()
    baseline_rss = process.memory_info().rss
    repeat_elapsed_ms: list[float] = []
    all_results: list[dict[str, int | float | str | None]] = []
    with PeakMemorySampler() as sampler, ThreadPoolExecutor(max_workers=workers) as executor:
        for _ in range(repeats):
            started = perf_counter()
            futures = [executor.submit(run_case, rows) for _ in range(workers)]
            results = [future.result() for future in futures]
            repeat_elapsed_ms.append(round((perf_counter() - started) * 1_000, 2))
            all_results.extend(results)
        peak_rss = sampler.peak_bytes
    if len({item["output_rows"] for item in all_results}) != 1:
        raise RuntimeError("Las ejecuciones concurrentes produjeron conteos de filas distintos.")
    durations = [item["join_preflight_and_execution_ms"] for item in all_results]
    return {
        "rows_per_execution": rows,
        "concurrency": workers,
        "repeats": repeats,
        "repeat_elapsed_ms": repeat_elapsed_ms,
        "mean_elapsed_ms": round(sum(repeat_elapsed_ms) / len(repeat_elapsed_ms), 2),
        "execution_durations_ms": durations,
        "peak_rss_bytes": peak_rss,
        "rss_delta_bytes": max(0, peak_rss - baseline_rss),
        "all_outputs_have_expected_rows": all(item["output_rows"] == rows for item in all_results),
        "quality_violations": sum(int(item["quality_violations"]) for item in all_results),
        "results": all_results,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, help="Ejecuta un solo tamaño en un proceso aislado.")
    parser.add_argument("--max-rows", type=int, default=500_000, help="Tamaño máximo para la secuencia progresiva.")
    parser.add_argument("--concurrency", type=int, default=1, help="Número de ejecuciones concurrentes del caso puntual (máximo 4).")
    parser.add_argument("--repeats", type=int, default=1, help="Repeticiones del caso puntual (máximo 5).")
    args = parser.parse_args()
    if args.rows:
        result = (
            run_case(args.rows)
            if args.concurrency == 1 and args.repeats == 1
            else run_concurrent_case(args.rows, args.concurrency, args.repeats)
        )
        print(json.dumps(result, ensure_ascii=False))
        return
    for rows in BENCHMARK_CASES:
        if rows > args.max_rows:
            break
        completed = subprocess.run(
            [sys.executable, "-m", "backend.tests.transformation_benchmark", "--rows", str(rows)],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode:
            print(json.dumps({"rows_per_table": rows, "error": completed.stderr.strip() or completed.stdout.strip()}))
            if rows <= 100_000:
                raise SystemExit(completed.returncode)
            break
        print(completed.stdout.strip())


if __name__ == "__main__":
    main()