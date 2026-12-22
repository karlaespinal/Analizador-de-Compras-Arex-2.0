"""Benchmark local reproducible de blocking y puntuación MDM."""

from __future__ import annotations

import gc
from copy import deepcopy
import json
import platform
import random
from statistics import median
import sys
from threading import Event, Thread
from time import perf_counter
from pathlib import Path

import pandas as pd
import psutil

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.consolidation.mdm import (
    compare_record_fingerprints, generate_candidates, merge_incremental_candidates,
    prepare_records, record_fingerprint,
)


def _measure_with_rss_peak(action, process):
    initial_rss = process.memory_info().rss
    observed_peak = initial_rss
    stop_sampling = Event()

    def sample_rss():
        nonlocal observed_peak
        while not stop_sampling.wait(0.005):
            observed_peak = max(observed_peak, process.memory_info().rss)

    sampler = Thread(target=sample_rss, daemon=True)
    sampler.start()
    started = perf_counter()
    try:
        result = action()
    finally:
        elapsed_ms = (perf_counter() - started) * 1000
        stop_sampling.set()
        sampler.join()
        observed_peak = max(observed_peak, process.memory_info().rss)
    return result, elapsed_ms, max(0, observed_peak - initial_rss)


ATTRIBUTES = [
    {"attribute_id": "sku", "name": "Referencia", "data_type": "reference", "required": True,
     "business_key": True, "weight": 2, "comparison": "normalized", "threshold": 1,
     "blocking": True, "block_if_different": True,
     "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
     "numeric_tolerance": 0, "survivorship": "source_priority"},
    {"attribute_id": "description", "name": "Descripción", "data_type": "text", "required": False,
     "business_key": False, "weight": 1, "comparison": "text_similarity", "threshold": 0.8,
     "blocking": True, "block_if_different": False,
     "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
     "numeric_tolerance": 0, "survivorship": "source_priority"},
]


def _records(total_rows: int) -> list[dict]:
    rows_per_source = total_rows // 2
    overlaps = max(1, rows_per_source // 20)
    prepared = []
    for source_id, side in (("source-a", "a"), ("source-b", "b")):
        keys = [f"SKU-COMMON-{index:07d}" for index in range(overlaps)]
        keys.extend(f"SKU-{side.upper()}-{index:07d}" for index in range(rows_per_source - overlaps))
        descriptions = [f"sharedpart{index:07d}" for index in range(overlaps)]
        descriptions.extend(f"uniquepart{side}{index:07d}" for index in range(rows_per_source - overlaps))
        frame = pd.DataFrame({"row_id": [f"{source_id}-{index}" for index in range(rows_per_source)],
                              "sku": keys, "description": descriptions})
        prepared.extend(prepare_records(
            {"source_id": source_id, "priority": 10, "record_key_columns": ["row_id"],
             "attributes": {"sku": "sku", "description": "description"}},
            frame, ATTRIBUTES, source_name=source_id, source_revision="synthetic-r1",
            source_fingerprint=f"synthetic-{source_id}-{total_rows}", source_updated_at="2026-01-01T00:00:00Z",
        ))
    return prepared


def run_benchmark(repetitions: int = 3, sizes: tuple[int, ...] = (1_000, 10_000, 50_000)) -> dict:
    process = psutil.Process()
    report = {"repetitions": repetitions, "sizes": []}
    for size in sizes:
        if size > 50_000 or size % 2:
            report["sizes"].append({"records": size, "status": "not_run", "reason": "Limitación segura: máximo 50.000 registros por ejecución y cantidad par."})
            continue
        normalization_samples = []
        matching_samples = []
        rss_deltas = []
        final_metrics = None
        final_precision = final_recall = final_f1 = 0.0
        for _ in range(repetitions):
            gc.collect()
            start_rss = process.memory_info().rss
            start = perf_counter()
            records = _records(size)
            normalized_at = perf_counter()
            result = generate_candidates(records, ATTRIBUTES, review_threshold=0.55,
                                         match_threshold=0.9, max_candidates=10_000)
            finished = perf_counter()
            normalization_samples.append((normalized_at - start) * 1000)
            matching_samples.append((finished - normalized_at) * 1000)
            rss_deltas.append(max(0, process.memory_info().rss - start_rss))
            final_metrics = result["metrics"]
            true_positives = sum(
                candidate["left"]["source_id"] != candidate["right"]["source_id"]
                and candidate["left"]["normalized"].get("sku") == candidate["right"]["normalized"].get("sku")
                for candidate in result["candidates"]
            )
            expected_matches = max(1, (size // 2) // 20)
            final_precision = true_positives / len(result["candidates"]) if result["candidates"] else 0.0
            final_recall = true_positives / expected_matches
            final_f1 = 2 * final_precision * final_recall / (final_precision + final_recall) if final_precision + final_recall else 0.0
            del result, records
        report["sizes"].append({
            "records": size,
            "synthetic_known_match_pairs": expected_matches,
            "synthetic_true_positives": true_positives,
            "synthetic_precision": round(final_precision, 6),
            "synthetic_recall": round(final_recall, 6),
            "synthetic_f1": round(final_f1, 6),
            "normalization_and_record_preparation_median_ms": round(median(normalization_samples), 3),
            "blocking_and_scoring_median_ms": round(median(matching_samples), 3),
            "rss_delta_after_pipeline_median_bytes": int(median(rss_deltas)),
            "candidate_pairs_scored": final_metrics["candidate_pairs_scored"],
            "candidates_for_review": final_metrics["candidates_for_review"],
            "all_pairs_comparison_count": final_metrics["all_pairs_comparison_count"],
            "comparisons_avoided": final_metrics["comparisons_avoided"],
            "oversized_blocks_skipped": final_metrics["oversized_blocks_skipped"],
            "candidate_search_complete": final_metrics["candidate_search_complete"],
            "blocking_warnings": final_metrics["warnings"],
            "scores_are_probabilities": final_metrics["scores_are_probabilities"],
            "status": "completed",
        })
    incremental_results = []
    for size_report in report["sizes"]:
        size = size_report["records"]
        if size_report["status"] != "completed":
            continue
        baseline = _records(size)
        previous = {
            (record["source_id"], record["record_key"]): record_fingerprint(record)
            for record in baseline
        }
        previous_candidates = generate_candidates(
            baseline, ATTRIBUTES, review_threshold=0.55,
            match_threshold=0.9, max_candidates=10_000,
        )["candidates"]
        for change_percent in (1, 5, 10):
            changed_count = max(3, round(size * change_percent / 100))
            added_count = max(1, changed_count // 3)
            deleted_count = max(1, changed_count // 3)
            modified_count = changed_count - added_count - deleted_count
            diff_samples, refresh_samples, full_samples = [], [], []
            incremental_rss_samples, full_rss_samples = [], []
            last_diff = None
            exact_candidate_results = False
            last_reused = 0
            last_recalculated_pairs = 0
            incremental_candidate_count = full_candidate_count = 0
            full_pairs_scored = 0
            for repetition in range(repetitions):
                gc.collect()
                current = deepcopy(baseline)
                randomizer = random.Random(size * 1000 + change_percent * 100 + repetition)
                selected_indexes = randomizer.sample(
                    range(len(current)), deleted_count + modified_count,
                )
                deleted_indexes = set(selected_indexes[:deleted_count])
                modified_indexes = selected_indexes[deleted_count:]
                current = [record for index, record in enumerate(current) if index not in deleted_indexes]
                current_by_key = {
                    (record["source_id"], record["record_key"]): record
                    for record in current
                }
                for record_index, index in enumerate(modified_indexes):
                    identity = (baseline[index]["source_id"], baseline[index]["record_key"])
                    record = current_by_key[identity]
                    updated = f"{record['attributes']['description']}revision{record_index:07d}"
                    record["attributes"]["description"] = updated
                    record["canonical_attributes"]["description"] = updated
                    record["normalized"]["description"] = updated.casefold()
                for addition_index in range(added_count):
                    added = deepcopy(baseline[addition_index % len(baseline)])
                    added["record_key"] = f"benchmark-added-{size}-{change_percent}-{repetition}-{addition_index}"
                    added["row_number"] = size + addition_index
                    current.append(added)
                started = perf_counter()
                last_diff = compare_record_fingerprints(previous, current, include_details=False)
                diff_samples.append((perf_counter() - started) * 1000)
                current_fingerprints = {
                    (record["source_id"], record["record_key"]): record_fingerprint(record)
                    for record in current
                }
                changed_keys = {
                    identity for identity, fingerprint in current_fingerprints.items()
                    if previous.get(identity) != fingerprint
                } | (previous.keys() - current_fingerprints.keys())

                def refresh_incrementally():
                    delta_result = generate_candidates(
                        current, ATTRIBUTES, review_threshold=0.55, match_threshold=0.9,
                        max_candidates=10_000, focus_record_keys=changed_keys & current_fingerprints.keys(),
                    )
                    merged_result, reused_result = merge_incremental_candidates(
                        current, previous_candidates, changed_keys, delta_result["candidates"], max_candidates=10_000,
                    )
                    return delta_result, merged_result, reused_result

                (delta, merged, last_reused), incremental_ms, incremental_rss = _measure_with_rss_peak(
                    refresh_incrementally, process,
                )
                refresh_samples.append(incremental_ms)
                incremental_rss_samples.append(incremental_rss)
                last_recalculated_pairs = delta["metrics"]["candidate_pairs_scored"]
                incremental_candidate_count = len(merged)

                def semantic_signature(candidates):
                    return {
                        tuple(sorted(((item["left"]["source_id"], item["left"]["record_key"]),
                                      (item["right"]["source_id"], item["right"]["record_key"])))):
                        (item["score"], item["evidence"], item["missing_attributes"],
                         item["contradictions"], item["blocking_evidence"], item["recommendation"])
                        for item in candidates
                    }

                incremental_signature = semantic_signature(merged)
                del delta, merged
                gc.collect()

                rebuilt, full_ms, full_rss = _measure_with_rss_peak(
                    lambda: generate_candidates(
                        current, ATTRIBUTES, review_threshold=0.55,
                        match_threshold=0.9, max_candidates=10_000,
                    ), process,
                )
                full_samples.append(full_ms)
                full_rss_samples.append(full_rss)
                full_candidate_count = len(rebuilt["candidates"])
                full_pairs_scored = rebuilt["metrics"]["candidate_pairs_scored"]
                exact_candidate_results = incremental_signature == semantic_signature(rebuilt["candidates"])
                if not exact_candidate_results:
                    raise AssertionError("El refresh incremental difiere semánticamente del rebuild completo.")
                last_diff = last_diff or {}
                exact_delta = (
                    last_diff.get("records_modified") == modified_count
                    and last_diff.get("records_added") == added_count
                    and last_diff.get("records_deleted") == deleted_count
                    and last_diff.get("records_unchanged") == size - modified_count - deleted_count
                )
                if not exact_delta:
                    raise AssertionError("La clasificación de fingerprints no coincide con altas, cambios y bajas inyectados.")
                del rebuilt, current
            incremental_results.append({
                "records": size, "changed_percent": change_percent, "changed_records": changed_count,
                "records_added": last_diff["records_added"],
                "records_modified": last_diff["records_modified"],
                "records_deleted": last_diff["records_deleted"],
                "records_unchanged": last_diff["records_unchanged"],
                "fingerprint_diff_median_ms": round(median(diff_samples), 3),
                "incremental_candidate_refresh_median_ms": round(median(refresh_samples), 3),
                "candidate_full_rebuild_median_ms": round(median(full_samples), 3),
                "incremental_sampled_rss_peak_delta_bytes": int(median(incremental_rss_samples)),
                "full_rebuild_sampled_rss_peak_delta_bytes": int(median(full_rss_samples)),
                "incremental_reconciliation_total_median_ms": round(median(diff_samples) + median(refresh_samples), 3),
                "fingerprint_delta_exact": bool(exact_delta),
                "candidate_results_equivalent": exact_candidate_results,
                "candidates_reused": last_reused,
                "candidate_pairs_recalculated": last_recalculated_pairs,
                "incremental_candidates": incremental_candidate_count,
                "full_rebuild_candidates": full_candidate_count,
                "full_rebuild_candidate_pairs_scored": full_pairs_scored,
                "candidate_refresh_strategy": "focus_changed_records_and_reuse_unchanged_candidates",
                "incremental_candidate_reuse": last_reused > 0,
            })
        del baseline, previous, previous_candidates
    report["incremental_scenarios"] = incremental_results
    report["incremental_benchmark_note"] = (
        "Each delta contains additions, modifications and deletions; incremental refresh indexes the current domain, "
        "scores blocks involving added/modified keys and reuses intact candidates, while removing pairs touching "
        "deleted/modified keys. Each result is compared with an independent full rebuild. RSS is a 5 ms sampled "
        "process-level peak delta around each operation, not an isolated-process or production memory guarantee; "
        "the synthetic benchmark does not establish production throughput."
    )
    return report


if __name__ == "__main__":
    result = run_benchmark()
    print(f"Repeticiones={result['repetitions']}; Python={platform.python_version()}; plataforma={platform.platform()}")
    for item in result["sizes"]:
        print(
            f"N={item['records']}: prep={item['normalization_and_record_preparation_median_ms']}ms; "
            f"blocking+score={item['blocking_and_scoring_median_ms']}ms; RSS_delta={item['rss_delta_after_pipeline_median_bytes']}B; "
            f"pares={item['candidate_pairs_scored']}; evitadas={item['comparisons_avoided']}; "
            f"precision/recall/F1={item['synthetic_precision']}/{item['synthetic_recall']}/{item['synthetic_f1']}; "
            f"completa={item['candidate_search_complete']}"
        )
    for item in result["incremental_scenarios"]:
        print(
            f"Delta N={item['records']} {item['changed_percent']}% ({item['changed_records']} registros): "
            f"fingerprints={item['fingerprint_diff_median_ms']}ms; "
            f"incremental_candidatos={item['incremental_candidate_refresh_median_ms']}ms; "
            f"rebuild_candidatos={item['candidate_full_rebuild_median_ms']}ms; "
            f"total={item['incremental_reconciliation_total_median_ms']}ms; "
            f"altas/modificaciones/bajas={item['records_added']}/{item['records_modified']}/{item['records_deleted']}; "
            f"delta_exact={item['fingerprint_delta_exact']}; resultados_equivalentes={item['candidate_results_equivalent']}; "
            f"reutilizados={item['candidates_reused']}; pares_recalculados={item['candidate_pairs_recalculated']}; "
            f"rss_delta_inc/full={item['incremental_sampled_rss_peak_delta_bytes']}/"
            f"{item['full_rebuild_sampled_rss_peak_delta_bytes']} bytes"
        )
