from __future__ import annotations

from contextlib import contextmanager
from decimal import Decimal
import hashlib

import pandas as pd
import pytest

from backend.services.consolidation import projects, storage


def test_snapshot_round_trip_preserves_identifiers_nulls_and_dtypes() -> None:
    original = pd.DataFrame({
        "SKU": pd.Series(["000123", "000004"], dtype="string"),
        "Units": pd.Series([1, None], dtype="Int64"),
        "Amount": pd.Series([12.5, 0.0], dtype="float64"),
    })

    payload, manifest = storage._snapshot_bytes(original)
    restored = storage.restore_snapshot(payload, {
        "dtype_manifest": manifest,
        "columns": ["SKU", "Units", "Amount"],
    })

    assert restored["SKU"].tolist() == ["000123", "000004"]
    assert str(restored["SKU"].dtype) == "string"
    assert restored["Units"].tolist() == [1, pd.NA]
    assert str(restored["Units"].dtype) == "Int64"
    assert restored["Amount"].tolist() == [12.5, 0.0]


def test_derived_parquet_round_trip_and_xlsx_fallback_preserve_metadata() -> None:
    original = pd.DataFrame({
        "SKU": pd.Series(["000123", "000004"], dtype="string"),
        "Units": pd.Series([1, None], dtype="Int64"),
        "CreatedAt": pd.to_datetime(["2026-01-01T10:00:00Z", "2026-02-01T11:30:00Z"], utc=True),
        "Family": pd.Series(["A", "B"], dtype="category"),
    })

    payload, manifest, artifact_format = storage._snapshot_artifact(original, prefer_parquet=True)
    restored = storage.restore_snapshot(payload, {
        "artifact_format": artifact_format,
        "dtype_manifest": manifest,
        "columns": list(original.columns),
    })

    assert artifact_format == "parquet"
    pd.testing.assert_frame_equal(restored, original)

    mixed = pd.DataFrame({"Value": pd.Series([1, "two"], dtype=object)})
    fallback_payload, fallback_manifest, fallback_format = storage._snapshot_artifact(mixed, prefer_parquet=True)
    fallback = storage.restore_snapshot(fallback_payload, {
        "artifact_format": fallback_format,
        "dtype_manifest": fallback_manifest,
        "columns": ["Value"],
    })
    assert fallback_format == "xlsx"
    assert fallback["Value"].tolist() == [1, "two"]


def test_parquet_preserves_financial_precision_types_unicode_and_integrity_hashes() -> None:
    original = pd.DataFrame({
        "SKU": pd.Series(["00000042", "ART-ñ-東京", pd.NA], dtype="string"),
        "Integer": pd.Series([2, None, 7], dtype="Int64"),
        "Amount": pd.Series([0.1, None, -10.5], dtype="float64"),
        "NullableAmount": pd.Series([1.25, None, -10.5], dtype="Float64"),
        "DecimalCost": pd.Series([Decimal("0.1000"), Decimal("1234567890123456.7890"), None], dtype=object),
        "Date": pd.to_datetime(["2026-03-01T10:15:00Z", None, "2026-03-03T23:59:00Z"], utc=True),
        "Active": pd.Series([True, None, False], dtype="boolean"),
    })
    payload, manifest, artifact_format = storage._snapshot_artifact(original, prefer_parquet=True)
    metadata = {
        "artifact_format": artifact_format,
        "artifact_sha256": hashlib.sha256(payload).hexdigest(),
        "semantic_sha256": storage.semantic_fingerprint(original),
        "dtype_manifest": manifest,
        "columns": list(original.columns),
    }
    restored = storage.restore_snapshot(payload, metadata)

    assert artifact_format == "parquet"
    pd.testing.assert_frame_equal(restored, original)
    assert restored["DecimalCost"].iloc[1] == Decimal("1234567890123456.7890")
    damaged = dict(metadata, artifact_sha256="0" * 64)
    with pytest.raises(storage.ConsolidationStorageError, match="hash"):
        storage.restore_snapshot(payload, damaged)
    with pytest.raises(storage.ConsolidationStorageError, match="tipos de datos|precisión"):
        storage._snapshot_artifact(original, prefer_parquet=False)


def test_snapshot_size_limits_are_checked_before_persistence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(storage, "MAX_SNAPSHOT_CELLS", 2)

    with pytest.raises(storage.ConsolidationStorageError) as error:
        storage._snapshot_bytes(pd.DataFrame({"A": [1, 2, 3]}))

    assert error.value.status_code == 413


def test_persistence_requires_database_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AREX_AGENT_DATABASE_URL", raising=False)

    with pytest.raises(storage.ConsolidationStorageError) as error:
        storage.save_project(None, {}, expected_version=0)

    assert error.value.status_code == 503


def test_required_database_configuration_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AREX_AGENT_DATABASE_URL", raising=False)
    monkeypatch.setenv("AREX_AGENT_REQUIRE_DATABASE", "1")

    with pytest.raises(storage.ConsolidationStorageError) as error:
        storage.enabled()

    assert error.value.status_code == 503


def test_failed_persistence_keeps_temporary_project_and_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    project = projects.create_project("test-owner", None, "Persistence failure")
    project_id = project["project_id"]
    dataframe = pd.DataFrame({"SKU": pd.Series(["000123"], dtype="string")})

    def fail_to_save(*args: object, **kwargs: object) -> int:
        raise storage.ConsolidationStorageError("PostgreSQL unavailable.")

    try:
        source = projects.add_uploaded_sources(
            project_id, "test-owner", None, [("test.xlsx", "Items", "Items", dataframe)],
        )[0]
        monkeypatch.setattr(storage, "save_project", fail_to_save)

        with pytest.raises(projects.ConsolidationError, match="PostgreSQL unavailable"):
            projects.persist_project(project_id, "test-owner", None)

        assert projects.get_project(project_id, "test-owner", None)["storage_mode"] == "temporary"
        assert projects.list_project_sources(project_id, "test-owner", None)[0]["source_id"] == source["source_id"]
        with projects.access_source(project_id, source["source_id"], "test-owner", None) as (_, restored):
            assert restored["SKU"].tolist() == ["000123"]
    finally:
        projects.delete_project(project_id, "test-owner", None)


def test_model_layout_persistence_updates_metadata_only_with_revision_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    project_payload = projects.create_project("00000000-0000-4000-8000-000000000124", None, "Model metadata")
    project_id = project_payload["project_id"]
    project = projects._projects[project_id]
    project.storage_mode = "persistent"
    project.version = 4
    project.model = {
        "tables": [{"source_id": "source-1", "x": 230, "y": 90, "expanded": False, "classification": "dimension"}],
        "viewport": {"x": 15, "y": 20, "zoom": 0.75},
    }
    calls = []

    class Result:
        def fetchone(self):
            return (5,)

    class Connection:
        def execute(self, query, parameters):
            calls.append((query, parameters))
            return Result()

    @contextmanager
    def transaction(*args, **kwargs):
        yield Connection(), "company:test"

    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage.postgres_storage, "transaction", transaction)
    try:
        metadata = storage._project_values(project)[2]
        assert metadata["model"] == project.model
        assert storage.update_project_metadata(project, expected_version=4) == 5
        query, parameters = calls[0]
        assert "revision=revision+1" in query
        assert "where id=%s" in query
        assert parameters[-1] == 4
        assert "delete from arex_agent.consolidation_sources" not in query.lower()
        assert "consolidation_relationships" not in query.lower()
    finally:
        with projects._lock:
            projects._projects.pop(project_id, None)


def test_approved_measure_governance_persists_with_project_metadata_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    owner_id = "00000000-0000-4000-8000-000000000126"
    project_payload = projects.create_project(owner_id, None, "Approved measure persistence")
    project_id = project_payload["project_id"]
    source = projects.add_uploaded_sources(project_id, owner_id, None, [
        ("sales.csv", None, "Sales", pd.DataFrame({"Net": [10.0], "Cost": [4.0]})),
    ])[0]
    project = projects._projects[project_id]
    project.storage_mode = "persistent"
    project.version = 4
    calls = []

    class Result:
        def fetchone(self):
            return (5,)

    class Connection:
        def execute(self, query, parameters):
            calls.append((query, parameters))
            return Result()

    @contextmanager
    def transaction(*args, **kwargs):
        yield Connection(), "company:test"

    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage.postgres_storage, "transaction", transaction)
    try:
        saved = projects.approve_semantic_measures(project_id, owner_id, None, [{
            "temporary_measure_id": "arex_ephemeral_1", "name": "Beneficio bruto",
            "description": "Ventas netas menos costo",
            "business_definition": "Ventas netas menos costo de ventas.",
            "source_id": source["source_id"], "expression": "SUM(Net) - SUM(Cost)",
            "unit": "DOP", "currency": "DOP", "aggregation_type": "additive",
            "semi_additive": None,
        }], expected_revision=4)

        assert saved["revision"] == project.version == 5
        assert "update arex_agent.consolidation_projects" in calls[0][0].lower()
        metadata = storage._project_values(project)[2]
        measure = metadata["semantic_catalog"]["measures"][0]
        assert measure["governance"]["approved_by"] == owner_id
        assert measure["governance"]["version"] == 1
        assert measure["governance"]["source_versions"][source["source_id"]]
    finally:
        projects.delete_project(project_id, owner_id, None)


def test_snapshot_format_is_updated_only_after_transaction_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    owner_id = "00000000-0000-4000-8000-000000000125"
    project_payload = projects.create_project(owner_id, None, "Snapshot rollback")
    project_id = project_payload["project_id"]
    frame = pd.DataFrame({"SKU": pd.Series(["000123"], dtype="string")})
    sources = projects.add_uploaded_sources(project_id, owner_id, None, [
        ("source.csv", None, "Original", frame), ("derived.csv", None, "Derived", frame),
    ])
    project = projects._projects[project_id]
    project.storage_mode = "persistent"
    project.version = 1
    project.sources[sources[0]["source_id"]].snapshot_format = "xlsx"
    project.sources[sources[1]["source_id"]].source_kind = "derived"
    project.sources[sources[1]["source_id"]].snapshot_format = None
    serialization_count = 0

    class Result:
        def fetchone(self):
            return (2,)

    class Connection:
        def execute(self, query, parameters=None):
            return Result()

    @contextmanager
    def transaction(*args, **kwargs):
        yield Connection(), None

    def serialize(dataframe, *, prefer_parquet=False):
        nonlocal serialization_count
        serialization_count += 1
        if serialization_count == 2:
            raise storage.ConsolidationStorageError("Snapshot simulado inválido.")
        return b"snapshot", [], "parquet" if prefer_parquet else "xlsx"

    monkeypatch.setattr(storage, "enabled", lambda: True)
    monkeypatch.setattr(storage.postgres_storage, "transaction", transaction)
    monkeypatch.setattr(storage, "_snapshot_artifact", serialize)
    try:
        with pytest.raises(storage.ConsolidationStorageError, match="Snapshot simulado"):
            storage.save_project(project, {source["source_id"]: frame for source in sources}, expected_version=1)
        assert project.sources[sources[0]["source_id"]].snapshot_format == "xlsx"
        assert project.sources[sources[1]["source_id"]].snapshot_format is None
    finally:
        projects.delete_project(project_id, owner_id, None)


def test_excel_object_dates_keep_scalar_types_and_legacy_hashes():
    from datetime import datetime

    dates = pd.Series([pd.Timestamp("2024-01-08 12:15:00.123"), pd.NaT, "sin fecha"], dtype=object)
    frame = pd.DataFrame({"Fecha": dates, "Articulo_ID": ["000101", "000102", "000103"]})
    payload, manifest = storage._snapshot_bytes(frame)
    meta = {"dtype_manifest": manifest, "semantic_sha256": storage.semantic_fingerprint(frame)}
    restored = storage.restore_snapshot(payload, meta)
    assert isinstance(restored.Fecha.iloc[0], pd.Timestamp)
    assert restored.Fecha.iloc[1] is pd.NaT
    pd.testing.assert_frame_equal(restored, frame)

    legacy = pd.DataFrame({"Fecha": pd.Series([datetime(2024, 1, 8)], dtype=object)})
    payload, _ = storage._snapshot_bytes(legacy)
    old = {"dtype_manifest": [{"name": "Fecha", "dtype": "object"}],
           "semantic_sha256": storage.semantic_fingerprint(legacy)}
    assert type(storage.restore_snapshot(payload, old).Fecha.iloc[0]) is datetime

    precise = pd.DataFrame({"Fecha": pd.Series([pd.Timestamp("2024-01-08 00:00:00.000000001")], dtype=object)})
    with pytest.raises(storage.ConsolidationStorageError, match="precisión"):
        storage._snapshot_bytes(precise)



@pytest.mark.parametrize("failure,expected,status", [
    ("UndefinedTable", "migraciones", 503), ("InsufficientPrivilege", "Permisos", 403),
    ("OperationalError", "conexión", 503), ("PoolTimeout", "ocupadas", 503),
    ("QueryCanceled", "canceló", 503), ("UniqueViolation", "ya procesada", 409),
])
def test_sql_diagnostics_are_sanitized(monkeypatch, caplog, failure, expected, status):
    from uuid import uuid4
    from backend.services.arex_agent import storage as pg

    @contextmanager
    def broken():
        error = pg.PoolTimeout if failure == "PoolTimeout" else getattr(pg.psycopg.errors, failure)
        raise error("secret_test_do_not_log")
        yield

    monkeypatch.setattr(pg, "connection", broken)
    monkeypatch.setenv("AREX_AGENT_DATABASE_URL", "isolated")
    with pytest.raises(storage.ConsolidationStorageError, match=expected) as info:
        storage.list_projects(str(uuid4()), None)
    assert info.value.status_code == status
    assert failure in caplog.text and "secret_test_do_not_log" not in caplog.text + str(info.value)
    assert "stage=connect" in caplog.text and "elapsed_ms=" in caplog.text
    assert "sqlstate=" in caplog.text
