from __future__ import annotations

from threading import Event

import pytest

from backend.services.consolidation import mdm
from backend.services.consolidation.mdm_jobs import MdmJobError, MdmJobRegistry


def test_mdm_job_registry_rejects_duplicate_domain_and_delivers_cooperative_cancel():
    registry = MdmJobRegistry(max_workers=1)
    started = Event()
    observed_cancel = Event()

    def worker(cancel_event):
        started.set()
        if cancel_event.wait(timeout=2):
            observed_cancel.set()

    try:
        registry.submit("run-a", "project:domain", worker)
        assert started.wait(timeout=1)
        with pytest.raises(MdmJobError, match="activa para este dominio") as error:
            registry.submit("run-b", "project:domain", worker)
        assert error.value.status_code == 409
        assert registry.request_cancel("run-a") is True
        assert registry.cancellation_requested("run-a") is True
        registry.wait("run-a", timeout=2)
        assert observed_cancel.is_set()
        assert registry.request_cancel("run-a") is False
        registry.submit("run-c", "project:domain", lambda _: None)
        registry.wait("run-c", timeout=2)
    finally:
        registry.close()


def test_mdm_job_registry_bounds_process_concurrency():
    registry = MdmJobRegistry(max_workers=1)
    started = Event()
    release = Event()
    try:
        registry.submit("run-a", "project:domain-a", lambda _: (started.set(), release.wait(timeout=2)))
        assert started.wait(timeout=1)
        with pytest.raises(MdmJobError, match="límite local") as error:
            registry.submit("run-b", "project:domain-b", lambda _: None)
        assert error.value.status_code == 429
        release.set()
        registry.wait("run-a", timeout=2)
    finally:
        release.set()
        registry.close()


def test_mdm_job_registry_accepts_a_worker_that_finishes_before_callback_registration():
    registry = MdmJobRegistry(max_workers=1)
    finished = Event()
    try:
        registry.submit("run-fast", "project:fast-domain", lambda _: finished.set())
        assert finished.wait(timeout=1)
        registry.wait("run-fast", timeout=1)
    finally:
        registry.close()


def _mdm_records(references, descriptions=None):
    import pandas as pd

    descriptions = descriptions or ["Filtro de aceite"] * len(references)
    attributes = [
        {"attribute_id": "reference", "name": "Referencia", "data_type": "reference", "business_key": True,
         "blocking": True, "blocking_strategies": ["exact", "prefix", "ngrams"],
         "comparison": "text_similarity", "threshold": 0.5, "weight": 2,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"]},
        {"attribute_id": "description", "name": "Descripción", "data_type": "text", "business_key": False,
         "blocking": True, "blocking_strategies": ["tokens", "ngrams"],
         "comparison": "text_similarity", "threshold": 0.5, "weight": 1,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"]},
    ]
    frame = pd.DataFrame({"row_id": range(len(references)), "ref": references, "description": descriptions})
    mapping = {"source_id": "source-a", "record_key_columns": ["row_id"],
               "attributes": {"reference": "ref", "description": "description"}}
    records = mdm.prepare_records(
        mapping, frame, attributes, source_name="test", source_revision="1",
        source_fingerprint="0" * 64, source_updated_at="2026-12-20T00:00:00Z",
    )
    return records, attributes


def test_blocking_union_emits_evidence_for_typographical_variants():
    records, attributes = _mdm_records(["AB-100", "AB-10O"])
    result = mdm.generate_candidates(records, attributes, review_threshold=0.4, match_threshold=0.8,
                                     max_candidates=10, max_comparisons=10)
    assert len(result["candidates"]) == 1
    candidate = result["candidates"][0]
    assert "reference" in candidate["blocking_evidence"]
    assert {"exact", "ngram", "tokens"}.intersection(candidate["blocking_strategies"])
    assert result["metrics"]["candidate_search_complete"] is True


def test_oversized_blocks_are_subdivided_and_report_incomplete_coverage():
    records, attributes = _mdm_records(["SAME"] * 6, [f"unique description {index}" for index in range(6)])
    result = mdm.generate_candidates(records, attributes, review_threshold=0.4, max_candidates=100,
                                     max_block_size=2, max_comparisons=100)
    assert result["metrics"]["oversized_blocks_skipped"] > 0
    assert result["metrics"]["candidate_search_complete"] is False
    assert result["metrics"]["warnings"][0]["code"] == "oversized_blocks_incomplete"


def test_blocking_enforces_comparison_cap_without_silent_truncation():
    records, attributes = _mdm_records(["SAME"] * 3)
    with pytest.raises(mdm.MdmError, match="máximo configurado de 2 comparaciones") as error:
        mdm.generate_candidates(records, attributes, review_threshold=0.4, max_candidates=10,
                                max_block_size=10, max_comparisons=2)
    assert error.value.status_code == 413


def test_stable_record_fingerprints_classify_added_modified_deleted_and_unchanged():
    def record(key, value):
        return {"source_id": "source-a", "record_key": key, "attributes": {"name": value},
                "canonical_attributes": {"name": value}, "normalized": {"name": value.casefold()}}

    previous_records = [record("id-1", "Old"), record("id-2", "Keep"), record("id-3", "Delete")]
    previous = {(item["source_id"], item["record_key"]): mdm.record_fingerprint(item) for item in previous_records}
    current = [record("id-1", "Changed"), record("id-2", "Keep"), record("id-4", "New")]
    result = mdm.compare_record_fingerprints(previous, current)
    assert (result["records_added"], result["records_modified"], result["records_deleted"], result["records_unchanged"]) == (1, 1, 1, 1)
    assert result["records_changed"] == 3
    assert {item["change"] for item in result["record_fingerprints"]} == {"added", "modified", "deleted"}


def test_incremental_fingerprinting_rejects_duplicate_stable_keys():
    duplicate = {"source_id": "source-a", "record_key": "same", "attributes": {},
                 "canonical_attributes": {}, "normalized": {}}
    with pytest.raises(mdm.MdmError, match="claves de registro únicas"):
        mdm.compare_record_fingerprints({}, [duplicate, duplicate])


def test_candidate_generation_observes_cancellation_before_publishing_results():
    records, attributes = _mdm_records(["AB-100", "AB-101"])
    cancel = Event()
    cancel.set()
    with pytest.raises(mdm.MdmCancelled, match="cancelada durante la construcción de índices"):
        mdm.generate_candidates(records, attributes, review_threshold=0.4, max_candidates=10,
                                is_cancelled=cancel.is_set)


def test_candidate_generation_reports_measured_stage_progress():
    records, attributes = _mdm_records(["AB-100", "AB-10O"])
    events = []
    mdm.generate_candidates(
        records, attributes, review_threshold=0.4, max_candidates=10,
        progress_callback=lambda stage, completed, total: events.append((stage, completed, total)),
    )
    assert ("building_indexes", 2, 2) in events
    assert any(stage == "blocking" and completed == total and total > 0 for stage, completed, total in events)
    assert ("scoring", 1, 1) in events


def test_incremental_candidate_refresh_matches_full_rebuild_after_add_change_and_delete():
    from copy import deepcopy

    source_a, attributes = _mdm_records(
        ["AB-100", "CD-200", "EF-300"],
        ["Filtro aceite", "Bomba agua", "Pastilla freno"],
    )
    source_b = deepcopy(source_a)
    for record in source_b:
        record["source_id"] = "source-b"
    source_c = deepcopy(source_a)
    for record in source_c:
        record["source_id"] = "source-c"
    initial = [*source_a, *source_b, *source_c]
    previous_result = mdm.generate_candidates(
        initial, attributes, review_threshold=0.4, match_threshold=0.8,
        max_candidates=100, max_comparisons=100,
    )
    assert previous_result["candidates"]
    previous_candidates = deepcopy(previous_result["candidates"])
    unchanged_pair = next(
        candidate for candidate in previous_candidates
        if {record["source_id"] for record in (candidate["left"], candidate["right"])} == {"source-a", "source-c"}
    )
    unchanged_pair["status"] = "confirmed"
    unchanged_pair["decision"] = {"decision": "duplicate", "reason": "revisado por una persona"}

    final_records = deepcopy(initial)
    changed_record = next(record for record in final_records
                          if record["source_id"] == "source-b" and record["normalized"]["reference"] == "cd-200")
    changed_record["attributes"]["description"] = "Bomba hidráulica de agua"
    changed_record["canonical_attributes"]["description"] = "Bomba hidráulica de agua"
    changed_record["normalized"]["description"] = "bomba hidráulica de agua"
    deleted_identity = ("source-b", next(record["record_key"] for record in final_records
                                         if record["source_id"] == "source-b" and record["normalized"]["reference"] == "ef-300"))
    final_records = [record for record in final_records
                     if (record["source_id"], record["record_key"]) != deleted_identity]
    added = deepcopy(source_a[0])
    added["source_id"] = "source-b"
    added["record_key"] = '[["row_id",3]]'
    added["attributes"]["ref"] = "AB-100"
    added["canonical_attributes"]["ref"] = "AB-100"
    added["normalized"]["reference"] = "ab-100"
    added["attributes"]["description"] = "Filtro aceite"
    added["canonical_attributes"]["description"] = "Filtro aceite"
    added["normalized"]["description"] = "filtro aceite"
    final_records.append(added)

    previous_fingerprints = {
        (record["source_id"], record["record_key"]): mdm.record_fingerprint(record)
        for record in initial
    }
    current_fingerprints = {
        (record["source_id"], record["record_key"]): mdm.record_fingerprint(record)
        for record in final_records
    }
    changed = {
        identity for identity, fingerprint in current_fingerprints.items()
        if previous_fingerprints.get(identity) != fingerprint
    } | (previous_fingerprints.keys() - current_fingerprints.keys())
    delta_candidates = mdm.generate_candidates(
        final_records, attributes, review_threshold=0.4, match_threshold=0.8,
        max_candidates=100, max_comparisons=100, focus_record_keys=changed & current_fingerprints.keys(),
    )
    incremental, reused_count = mdm.merge_incremental_candidates(
        final_records, previous_candidates, changed, delta_candidates["candidates"], max_candidates=100,
    )
    rebuilt = mdm.generate_candidates(
        final_records, attributes, review_threshold=0.4, match_threshold=0.8,
        max_candidates=100, max_comparisons=100,
    )

    def semantic_candidates(candidates):
        return {
            tuple(sorted(((item["left"]["source_id"], item["left"]["record_key"]),
                          (item["right"]["source_id"], item["right"]["record_key"])))):
            (item["score"], item["evidence"], item["missing_attributes"], item["contradictions"],
             item["blocking_evidence"], item["recommendation"])
            for item in candidates
        }

    assert semantic_candidates(incremental) == semantic_candidates(rebuilt["candidates"])
    assert reused_count > 0
    assert any(item.get("decision", {}).get("decision") == "duplicate" for item in incremental)
    assert delta_candidates["metrics"]["candidate_pairs_scored"] < rebuilt["metrics"]["candidate_pairs_scored"]
    assert any(item["left"]["record_key"] == added["record_key"] or item["right"]["record_key"] == added["record_key"]
               for item in incremental)


def test_incremental_candidate_merge_drops_pairs_touching_deleted_or_modified_records():
    records, attributes = _mdm_records(["AB-100", "AB-101"])
    baseline = mdm.generate_candidates(records, attributes, review_threshold=0.4, max_candidates=10)
    assert baseline["candidates"]
    changed_identity = (records[0]["source_id"], records[0]["record_key"])
    current = [records[1]]
    delta = mdm.generate_candidates(
        current, attributes, review_threshold=0.4, max_candidates=10,
        focus_record_keys=set(),
    )
    merged, reused = mdm.merge_incremental_candidates(
        current, baseline["candidates"], {changed_identity}, delta["candidates"], max_candidates=10,
    )
    assert merged == []
    assert reused == 0


def test_reference_similarity_respects_short_codes_leading_zeroes_and_significant_suffixes():
    attribute = {"comparison": "reference_similarity"}
    assert mdm._similarity("brg-30", "brg-3o", attribute) > 0.8
    assert mdm._similarity("filter-20", "filter-200", attribute) == 0
    assert mdm._similarity("filter-201", "filter-202", attribute) == 0
    assert mdm._similarity("bearing-old", "bearing-new", attribute) == 0
    assert mdm._similarity("000123", "123", attribute) == 0
    assert mdm._similarity("ab1", "ab2", attribute) == 0
    assert mdm._similarity("filter-20", "filter-20", attribute) == 1


def test_focused_blocking_includes_pairs_when_only_the_right_record_changed():
    records, attributes = _mdm_records(["AB-100", "AB-101"], ["Same component", "Same component"])
    focused_key = (records[1]["source_id"], records[1]["record_key"])
    result = mdm.generate_candidates(
        records, attributes, review_threshold=0.4, max_candidates=10,
        focus_record_keys={focused_key},
    )
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["left"]["record_key"] != result["candidates"][0]["right"]["record_key"]