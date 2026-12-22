from backend.tests.mdm_accuracy_evaluation import (
    CASES,
    _attributes,
    _labelled_product_records,
    run_expanded_evaluation,
)
from backend.tests.mdm_benchmark import run_benchmark


def test_reference_evaluation_labels_exhaustive_231_pairs_independently():
    records, labels, _case_by_identity, ambiguous_pairs = _labelled_product_records(_attributes("exact"))

    assert len(records) == 22
    assert len(labels) == 231
    assert sum(labels.values()) == 5
    assert ambiguous_pairs == set()
    assert len(CASES) == 11


def test_expanded_domains_report_binary_metrics_and_ambiguous_human_review_separately():
    scenarios = run_expanded_evaluation()
    held_out = {(scenario["domain"], scenario["split"]): scenario for scenario in scenarios}

    assert {scenario["domain"] for scenario in scenarios} == {
        "products", "suppliers", "customers", "brands_and_manufacturers",
    }
    assert all(scenario["candidate_search_complete"] for scenario in scenarios)
    assert all(scenario["unblocked_critical_contradictions"] == 0 for scenario in scenarios)
    assert all(not scenario["critical_contradiction_cases_not_detected"] for scenario in scenarios)
    assert all(
        set(scenario["critical_contradiction_cases_expected"])
        == set(scenario["critical_contradiction_cases_blocked"])
        for scenario in scenarios
    )
    assert all(scenario["all_candidates_require_human_decision"] for scenario in scenarios)
    assert held_out[("customers", "held_out")]["ambiguous_pairs"] == 1
    assert held_out[("customers", "held_out")]["ambiguous_candidates_pending_human_review"] == 1
    assert held_out[("brands_and_manufacturers", "held_out")]["ambiguous_pairs"] == 1
    assert held_out[("brands_and_manufacturers", "held_out")]["ambiguous_candidates_pending_human_review"] == 1
    assert held_out[("customers", "held_out")]["threshold_metrics"]["0.75"]["suggestion_precision"] == 1
    assert held_out[("brands_and_manufacturers", "held_out")]["threshold_metrics"]["0.75"]["suggestion_precision"] == 1
    for domain in ("products", "suppliers", "customers", "brands_and_manufacturers"):
        metrics = held_out[(domain, "held_out")]["threshold_metrics"]["0.75"]
        assert metrics["false_positive_count"] == 0
        assert metrics["false_negative_suggestion_count"] == 0
        assert metrics["candidate_generation_recall"] == 1


def test_incremental_benchmark_mixes_adds_updates_and_deletes_and_matches_rebuild():
    report = run_benchmark(repetitions=1, sizes=(1_000,))

    assert len(report["incremental_scenarios"]) == 3
    for scenario in report["incremental_scenarios"]:
        assert scenario["records_added"] > 0
        assert scenario["records_modified"] > 0
        assert scenario["records_deleted"] > 0
        assert scenario["fingerprint_delta_exact"]
        assert scenario["candidate_results_equivalent"]
        assert scenario["incremental_candidates"] == scenario["full_rebuild_candidates"]
        assert scenario["incremental_sampled_rss_peak_delta_bytes"] >= 0
        assert scenario["full_rebuild_sampled_rss_peak_delta_bytes"] >= 0