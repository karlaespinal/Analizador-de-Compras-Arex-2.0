from __future__ import annotations

import pandas as pd
import pytest

from backend.schemas.consolidation_mdm import MdmDomainWrite
from backend.services.consolidation.mdm import (
    MdmError,
    consolidate_attributes,
    generate_candidates,
    normalize_value,
    prepare_records,
    run_slot,
)


def _attributes():
    return [
        {"attribute_id": "sku", "name": "Referencia", "data_type": "reference", "required": True,
         "business_key": True, "weight": 2, "comparison": "normalized", "threshold": 1,
         "blocking": True, "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "description", "name": "Descripción", "data_type": "text", "required": False,
         "business_key": False, "weight": 1, "comparison": "text_similarity", "threshold": 0.7,
         "blocking": True, "block_if_different": False,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold", "accent_fold"],
         "numeric_tolerance": 0, "survivorship": "most_complete"},
    ]


def _mapping(source_id, sku_column="SKU", desc_column="Desc", priority=10):
    return {"source_id": source_id, "priority": priority, "record_key_columns": ["RowID"],
            "attributes": {"sku": sku_column, "description": desc_column}}


def _records(source_id, frame, *, fingerprint="hash"):
    return prepare_records(_mapping(source_id), frame, _attributes(), source_name=source_id,
                           source_revision="r1", source_fingerprint=fingerprint,
                           source_updated_at="2026-01-01T00:00:00+00:00")


def test_normalization_preserves_leading_zeroes_and_significant_hyphens_by_default():
    rules = ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"]
    assert normalize_value("  0007-AB  ", rules) == "0007-ab"
    assert normalize_value("  Bujía Ágil ", [*rules, "accent_fold"]) == "bujia agil"
    assert normalize_value(None, rules) is None


def test_candidate_generation_explains_match_and_never_auto_merges():
    left = _records("source-a", pd.DataFrame({"RowID": ["a1"], "SKU": ["00017-X"], "Desc": ["Filtro aceite"]}))
    right = _records("source-b", pd.DataFrame({"RowID": ["b1"], "SKU": ["00017-X"], "Desc": ["Filtro de aceite"]}))
    result = generate_candidates([*left, *right], _attributes(), review_threshold=0.5, max_candidates=100)
    assert result["metrics"]["candidates_for_review"] == 1
    candidate = result["candidates"][0]
    assert candidate["score"] > 0.8
    assert candidate["status"] == "pending"
    assert candidate["recommendation"] == "strong_candidate"
    assert candidate["left"]["record_key"] != candidate["right"]["record_key"]
    assert result["metrics"]["scores_are_probabilities"] is False


def test_critical_attribute_conflict_remains_visible_and_blocked():
    left = _records("source-a", pd.DataFrame({"RowID": ["a1"], "SKU": ["AA-1"], "Desc": ["Filtro premium"]}))
    right = _records("source-b", pd.DataFrame({"RowID": ["b1"], "SKU": ["AA-2"], "Desc": ["Filtro premium"]}))
    result = generate_candidates([*left, *right], _attributes(), review_threshold=0.5, max_candidates=100)
    assert result["metrics"]["candidates_for_review"] == 1
    assert result["candidates"][0]["status"] == "blocked"
    assert result["candidates"][0]["contradictions"][0]["attribute_id"] == "sku"


def test_candidate_blocking_reduces_pair_comparisons():
    records = []
    for source_id in ("source-a", "source-b"):
        records.extend(_records(source_id, pd.DataFrame({
            "RowID": [f"{source_id}-{i}" for i in range(10)],
            "SKU": [f"P{i:04d}-R" for i in range(10)],
            "Desc": [f"syntheticpart{i:04d}" for i in range(10)],
        })))
    result = generate_candidates(records, _attributes(), review_threshold=0.5, max_candidates=1000)
    assert result["metrics"]["all_pairs_comparison_count"] == 190
    assert result["metrics"]["candidate_pairs_scored"] < 190
    assert result["metrics"]["comparisons_avoided"] > 0


def test_stable_record_keys_must_be_present_and_unique():
    mapping = _mapping("source-a")
    with pytest.raises(MdmError, match="no es única"):
        prepare_records(mapping, pd.DataFrame({"RowID": ["x", "x"], "SKU": ["A", "B"], "Desc": ["a", "b"]}),
                        _attributes(), source_name="A", source_revision="r1", source_fingerprint="h",
                        source_updated_at="now")


def test_dictionary_canonicalization_changes_comparison_and_golden_value_not_source_value():
    mapping = _mapping("source-a")
    frame = pd.DataFrame({"RowID": ["x"], "SKU": ["00017-X"], "Desc": ["Parts 東京"]})
    attributes = _attributes()
    attributes[1]["survivorship"] = "source_priority"
    record = prepare_records(
        mapping, frame, attributes, source_name="A", source_revision="r1", source_fingerprint="hash",
        source_updated_at="now", dictionary_by_attribute={"description": {"parts 東京": "Parts International"}},
    )[0]
    assert record["attributes"]["description"] == "Parts 東京"
    assert record["canonical_attributes"]["description"] == "Parts International"
    assert record["normalized"]["description"] == "parts international"
    assert record["dictionary_hits"] == ["description"]
    golden, conflicts = consolidate_attributes([record], attributes)
    assert golden["description"]["value"] == "Parts International"
    assert golden["description"]["provenance"]["strategy"] == "dictionary"
    assert conflicts == []


def test_missing_business_key_never_gets_strong_match_recommendation():
    left = _records("source-a", pd.DataFrame({"RowID": ["a1"], "SKU": [None], "Desc": ["filtro aceite"]}))
    right = _records("source-b", pd.DataFrame({"RowID": ["b1"], "SKU": ["00017-X"], "Desc": ["filtro aceite"]}))
    result = generate_candidates([*left, *right], _attributes(), review_threshold=0.5,
                                 match_threshold=0.9, max_candidates=100)
    assert result["metrics"]["candidates_for_review"] == 1
    assert result["candidates"][0]["recommendation"] == "insufficient_key_data"


def test_survivorship_records_attribute_provenance_and_manual_conflicts():
    attributes = _attributes()
    members = [
        {"source_id": "source-a", "record_key": "a", "source_priority": 20,
         "attributes": {"sku": "00017", "description": "short"}, "normalized": {"sku": "00017", "description": "short"}},
        {"source_id": "source-b", "record_key": "b", "source_priority": 10,
         "attributes": {"sku": "00017", "description": "long description"}, "normalized": {"sku": "00017", "description": "long description"}},
    ]
    result, conflicts = consolidate_attributes(members, attributes)
    assert result["sku"]["value"] == "00017"
    assert result["description"]["value"] == "long description"
    assert result["description"]["provenance"]["source_id"] == "source-b"
    assert conflicts == []
    attributes[1]["survivorship"] = "manual"
    result, conflicts = consolidate_attributes(members, attributes)
    assert result["description"]["provenance"]["status"] == "override_required"
    assert conflicts == [{"attribute_id": "description", "type": "manual_value_required"}]


def test_domain_contract_requires_explicit_business_key_and_mappings():
    body = {
        "expected_revision": 0, "name": "Productos", "domain_type": "products",
        "attributes": [{"attribute_id": "description", "name": "Descripción"}],
        "source_mappings": [{"source_id": "source-a", "record_key_columns": ["RowID"], "attributes": {"description": "Desc"}}],
    }
    with pytest.raises(ValueError, match="clave empresarial"):
        MdmDomainWrite.model_validate(body)


def test_mdm_execution_slot_rejects_an_overlapping_run_and_releases_on_exit():
    with run_slot():
        with pytest.raises(MdmError, match="ejecución MDM en curso") as error:
            with run_slot():
                pass
        assert error.value.status_code == 429
    with run_slot():
        pass
