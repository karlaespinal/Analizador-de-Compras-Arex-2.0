from __future__ import annotations

import pandas as pd
import pytest

from backend.services import dashboard_intelligence
from backend.services.projected_procurement import (
    ProcurementSourceError,
    _apply_snapshot_policy,
    source_mapping_suggestions,
)


def test_snapshot_policy_selects_latest_by_item_and_warehouse() -> None:
    frame = pd.DataFrame({
        "SKU": ["001", "001", "001", "001"],
        "Warehouse": ["A", "A", "B", "B"],
        "Inventory date": ["2026-02-28", "2026-01-31", "2026-02-27", "2026-01-30"],
        "Stock": [12, 10, 7, 5],
    })
    mapping = {"codigo": "SKU", "almacen": "Warehouse", "fecha_snapshot": "Inventory date"}

    selected, _ = _apply_snapshot_policy(frame, mapping, {
        "politica_snapshot": "latest_per_item_warehouse",
        "fecha_corte": "2026-02-28",
    })

    assert selected.set_index("Warehouse")["Stock"].to_dict() == {"A": 12, "B": 7}
    assert selected["Stock"].sum() == 19


def test_snapshot_policy_is_explicit_about_global_item_and_exact_cutoff() -> None:
    frame = pd.DataFrame({
        "SKU": ["001", "001", "002"],
        "Inventory date": ["2026-02-28", "2026-02-27", "2026-02-27"],
        "Stock": [12, 7, 4],
    })
    mapping = {"codigo": "SKU", "fecha_snapshot": "Inventory date"}
    latest, _ = _apply_snapshot_policy(frame, mapping, {
        "politica_snapshot": "latest_per_item", "fecha_corte": "2026-02-28",
    })
    assert latest.set_index("SKU")["Stock"].to_dict() == {"001": 12, "002": 4}

    with pytest.raises(ProcurementSourceError, match="Faltan snapshots en la fecha exacta"):
        _apply_snapshot_policy(frame, mapping, {
            "politica_snapshot": "exact_cutoff", "fecha_corte": "2026-02-28",
        })


def test_snapshot_policy_rejects_duplicate_or_invalid_dates() -> None:
    mapping = {"codigo": "SKU", "fecha_snapshot": "Inventory date"}
    duplicate = pd.DataFrame({
        "SKU": ["001", "001"], "Inventory date": ["2026-02-28", "2026-02-28"], "Stock": [5, 6],
    })
    with pytest.raises(ProcurementSourceError, match="snapshots duplicados"):
        _apply_snapshot_policy(duplicate, mapping, {
            "politica_snapshot": "latest_per_item", "fecha_corte": "2026-02-28",
        })

    invalid = duplicate.iloc[:1].copy()
    invalid.loc[0, "Inventory date"] = None
    with pytest.raises(ProcurementSourceError, match="fecha de snapshot vacía o inválida"):
        _apply_snapshot_policy(invalid, mapping, {
            "politica_snapshot": "latest_per_item", "fecha_corte": "2026-02-28",
        })


def test_mapping_suggestions_include_evidence_and_never_auto_confirm(monkeypatch) -> None:
    model_id = "published-model"
    source_id = "source-products"
    digest = "f" * 64
    monkeypatch.setattr(dashboard_intelligence, "consumable_model", lambda *_args, **_kwargs: {
        "model": {"name": "Abastecimiento", "status": "published", "current_version": 3},
        "version": 2,
        "published": {"snapshot_sha256": digest, "published_at": "2026-12-21T00:00:00Z"},
        "snapshot": {"project": {"revision": 9}},
        "catalog": {
            "tables": [{"source_id": source_id, "name": "Products"}],
            "dimensions": [{"source_id": source_id, "column": "SKU", "label": "Código de producto"}],
            "hierarchies": [], "measures": [],
        },
        "sources": [{
            "source_id": source_id,
            "logical_name": "Products",
            "rows": 5,
            "columns": ["SKU", "Available stock", "Description"],
            "dtype_manifest": [
                {"name": "SKU", "dtype": "string"},
                {"name": "Available stock", "dtype": "int64"},
                {"name": "Description", "dtype": "string"},
            ],
        }],
        "relationships": [],
        "source_ids": {source_id},
    })

    result = source_mapping_suggestions(model_id, 2, source_id, "user-1", None, digest)

    assert result["requires_user_confirmation"] is True
    assert result["score_is_probability"] is False
    assert result["suggestions"]["codigo"][0]["column"] == "SKU"
    assert result["suggestions"]["codigo"][0]["recommended"] is True
    assert result["suggestions"]["stock"][0]["column"] == "Available stock"
    assert result["suggestions"]["stock"][0]["evidence"]