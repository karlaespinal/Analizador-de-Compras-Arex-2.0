"""Benchmark sin servidor ni red. Los tiempos no incluyen lectura de Registry."""
from time import perf_counter
import tracemalloc
import pandas as pd

from backend.tests.test_predictive import spec
from backend.services.predictive_context import prepare
from backend.services.predictive_evaluation import evaluate


def run(n):
    cfg = spec()
    data = pd.DataFrame([dict(SKU=f"00-{i}", Date=d, Qty=10+i+j)
                         for i in range(n)
                         for j, d in enumerate(pd.date_range(end="2026-01-31", periods=36, freq="MS"))])
    t = perf_counter()
    rows = prepare(data, cfg, {})
    preparation = (perf_counter()-t)*1000
    for row in rows:
        evaluate(row,cfg,t+25)
    elapsed = (perf_counter()-t)*1000
    times = {k:round(sum(r["timings_ms"][k] for r in rows),2) for k in rows[0]["timings_ms"]}
    error = sum(abs(r["holdout"]["error"]) for r in rows)/n
    print(n, "prep",round(preparation,2), times, "total",round(elapsed,2),
          "input_bytes",data.memory_usage(deep=True).sum(),"holdout_MAE",round(error,4))
    tracemalloc.start()
    prepare(data, cfg, {})
    print("peak_prepare_python_bytes",tracemalloc.get_traced_memory()[1])
    tracemalloc.stop()


if __name__ == "__main__":
    for count in [1,5,20]:
        run(count)
