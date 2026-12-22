from __future__ import annotations

import pandas as pd
import pytest

from backend.services.consolidation import relationships as relationship_service
from backend.services.consolidation.relationships import (
    WEIGHTS,
    detect_relationship_candidates,
    get_relationship_weights,
    validate_key_relationship,
)


def test_detects_semantic_relationship_and_reports_distinct_coverage_metrics() -> None:
    tables = [
        {
            "source_id": "sales-id",
            "logical_name": "Ventas",
            "dataframe": pd.DataFrame({"COD_ART": ["00001", "00002", "00002", "99999"]}),
        },
        {
            "source_id": "products-id",
            "logical_name": "Articulos",
            "dataframe": pd.DataFrame({"SKU": ["00001", "00002", "00003"]}),
        },
    ]

    suggestions = detect_relationship_candidates(tables)

    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert (suggestion["source_id"], suggestion["source_columns"]) == ("sales-id", ["COD_ART"])
    assert (suggestion["target_id"], suggestion["target_columns"]) == ("products-id", ["SKU"])
    assert suggestion["cardinality"] == "N:1"
    assert suggestion["unique_value_coverage"] == round(2 / 3, 6)
    assert suggestion["row_coverage"] == 0.75
    assert suggestion["matched_records"] == 3
    assert suggestion["unmatched_records"] == 1
    assert suggestion["status"] == "proposed"
    assert suggestion["confidence"] >= 50


def test_duplicate_dimension_key_is_explained_and_never_auto_confirmed() -> None:
    tables = [
        {
            "source_id": "sales-id",
            "logical_name": "Ventas",
            "dataframe": pd.DataFrame({"ID_CLIENTE": ["C1", "C2", "C1"]}),
        },
        {
            "source_id": "customers-id",
            "logical_name": "Clientes",
            "dataframe": pd.DataFrame({"CODIGO": ["C1", "C1", "C2"]}),
        },
    ]

    suggestions = detect_relationship_candidates(tables)

    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion["cardinality"] == "N:N"
    assert suggestion["target_duplicates"] == 1
    assert suggestion["risk_of_multiplication"] is True
    assert suggestion["status"] == "proposed"
    assert any("duplic" in warning.casefold() for warning in suggestion["warnings"])


def test_validates_composite_keys_and_detects_non_unique_target() -> None:
    source = pd.DataFrame({
        "Articulo": ["A", "A", "A", "B"],
        "Almacen": ["N", "N", "S", "N"],
        "Importe": [10, 12, 20, 30],
    })
    target = pd.DataFrame({
        "SKU": ["A", "A", "B"],
        "Bodega": ["N", "S", "N"],
    })

    validation = validate_key_relationship(source, ["Articulo", "Almacen"], target, ["SKU", "Bodega"])

    assert validation["valid"] is True
    assert validation["cardinality"] == "N:1"
    assert validation["row_coverage"] == 1.0
    assert validation["target_duplicates"] == 0
    assert validation["risk_of_multiplication"] is False

    duplicated_target = pd.concat([target, target.iloc[[0]]], ignore_index=True)
    duplicate_validation = validate_key_relationship(
        source, ["Articulo", "Almacen"], duplicated_target, ["SKU", "Bodega"],
    )
    assert duplicate_validation["valid"] is False
    assert duplicate_validation["target_duplicates"] == 1
    assert duplicate_validation["risk_of_multiplication"] is True


def test_identifier_values_keep_leading_zeroes_distinct() -> None:
    source = pd.DataFrame({"COD_ART": ["00123"]})
    target = pd.DataFrame({"SKU": ["123"]})

    validation = validate_key_relationship(source, ["COD_ART"], target, ["SKU"])

    assert validation["matched_records"] == 0
    assert validation["row_coverage"] == 0
    assert validation["valid"] is False


def test_candidate_sampling_is_reproducible_but_score_uses_every_row(monkeypatch) -> None:
    monkeypatch.setattr(relationship_service, "CANDIDATE_SAMPLE_SIZE", 10)
    identifiers = [f"C{index:04d}" for index in range(100)]
    tables = [
        {
            "source_id": "sales-id",
            "logical_name": "Ventas",
            "dataframe": pd.DataFrame({"ID_CLIENTE": identifiers}),
        },
        {
            "source_id": "customers-id",
            "logical_name": "Clientes",
            "dataframe": pd.DataFrame({"CODIGO": identifiers}),
        },
    ]

    suggestions = detect_relationship_candidates(tables)

    assert len(suggestions) == 1
    assert suggestions[0]["candidate_discovery_sampled"] is True
    assert suggestions[0]["validation_state"] == "sampled"
    assert suggestions[0]["matched_records"] == 10
    assert suggestions[0]["row_coverage"] == 1.0
    validation = validate_key_relationship(
        tables[0]["dataframe"], ["ID_CLIENTE"],
        tables[1]["dataframe"], ["CODIGO"],
        expected_cardinality="1:1",
    )
    assert validation["matched_records"] == 100
    assert validation["row_coverage"] == 1.0


def test_relationship_weights_are_backend_configurable_and_normalized(monkeypatch) -> None:
    import json

    configured = {name: 0 for name in WEIGHTS}
    configured["value_match"] = 4
    configured["referential_integrity"] = 2
    monkeypatch.setenv("AREX_CONSOLIDATION_RELATIONSHIP_WEIGHTS", json.dumps(configured))

    weights = get_relationship_weights()

    assert weights["value_match"] == 2 / 3
    assert weights["referential_integrity"] == 1 / 3
    assert sum(weights.values()) == 1


def test_candidate_column_limit_stops_unbounded_comparisons(monkeypatch) -> None:
    monkeypatch.setattr(relationship_service, "MAX_CANDIDATE_COLUMNS", 1)
    tables = [
        {"source_id": "one", "logical_name": "Uno", "dataframe": pd.DataFrame({"CODIGO": ["A"]})},
        {"source_id": "two", "logical_name": "Dos", "dataframe": pd.DataFrame({"CODIGO": ["A"]})},
    ]

    with pytest.raises(relationship_service.RelationshipLimitError):
        detect_relationship_candidates(tables)