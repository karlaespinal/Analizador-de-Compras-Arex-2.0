from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import pytest
from pydantic import ValidationError

from backend.schemas.projected import ProjectedConfig, ProjectedSettingsUpdateRequest
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.projected_settings import (
    ProjectedSettingsError,
    read_projected_settings,
    record_projected_run,
    save_projected_settings,
)
import backend.services.projected_settings as projected_settings


@dataclass
class _Response:
    data: object


class _Query:
    def __init__(self, client: "_Client", table: str) -> None:
        self.client = client
        self.table_name = table
        self.filters: dict[str, str] = {}
        self.row: dict | None = None
        self.operation = "select"

    def select(self, _columns: str) -> "_Query":
        return self

    def eq(self, column: str, value: str) -> "_Query":
        self.filters[column] = value
        return self

    def limit(self, _value: int) -> "_Query":
        return self

    def order(self, _column: str) -> "_Query":
        return self

    def upsert(self, row: dict, on_conflict: str) -> "_Query":
        assert on_conflict == "usuario_id,empresa_id"
        self.operation = "upsert"
        self.row = row
        return self

    def execute(self) -> _Response:
        if self.operation == "upsert":
            key = (self.row["usuario_id"], self.row["empresa_id"])
            self.client.preferences[key] = self.row["preferencias"]
            return _Response([self.row])
        if self.table_name == "preferencias_usuario":
            key = (self.filters.get("usuario_id", ""), self.filters.get("empresa_id", ""))
            value = self.client.preferences.get(key)
            return _Response([{"preferencias": value}] if value is not None else [])
        return _Response([])


class _Client:
    def __init__(self, allowed: bool = True) -> None:
        self.allowed = allowed
        self.preferences: dict[tuple[str, str], dict] = {}

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def rpc(self, _name: str, _params: dict) -> "_Rpc":
        return _Rpc(self.allowed)


class _Rpc:
    def __init__(self, value: bool) -> None:
        self.value = value

    def execute(self) -> _Response:
        return _Response(self.value)


def test_projected_settings_persist_by_user_company_and_source(monkeypatch) -> None:
    owner_id = "projected-settings-user"
    company_id = "01234567-89ab-cdef-0123-456789abcdef"
    dataset_id = create_data_session(owner_id, "inventario.csv", pd.DataFrame({"SKU": ["001"], "Stock": [4]}))
    client = _Client()
    monkeypatch.setattr(projected_settings, "_client_for_user", lambda _token: client)
    user = {"id": owner_id, "access_token": "user-token"}
    request = ProjectedSettingsUpdateRequest(
        company_id=company_id,
        dataset_id=dataset_id,
        mapping={"codigo": "SKU", "stock": "Stock", "similar": None},
        config=ProjectedConfig(min_pedido=13, multiplo=8),
    )
    try:
        saved = save_projected_settings(user, request)
        restored = read_projected_settings(user, company_id, dataset_id)
    finally:
        delete_data_session(dataset_id, owner_id)

    assert saved["config"]["min_pedido"] == 13
    assert saved["config"]["multiplo"] == 8
    assert restored["has_saved_mapping"] is True
    assert restored["mapping"]["similar"] is None
    assert restored["mapping"]["codigo"] == "SKU"
    assert restored["data_version"] == 0


def test_projected_settings_reject_company_outside_authenticated_membership(monkeypatch) -> None:
    client = _Client(allowed=False)
    monkeypatch.setattr(projected_settings, "_client_for_user", lambda _token: client)

    with pytest.raises(ProjectedSettingsError) as error:
        read_projected_settings(
            {"id": "projected-settings-user", "access_token": "user-token"},
            "01234567-89ab-cdef-0123-456789abcdef",
        )

    assert error.value.status_code == 403
    assert "acceso" in error.value.detail.lower()


def test_projected_run_trace_persists_without_dataframe_payload(monkeypatch) -> None:
    owner_id = "projected-trace-user"
    company_id = "01234567-89ab-cdef-0123-456789abcdef"
    client = _Client()
    monkeypatch.setattr(projected_settings, "_client_for_user", lambda _token: client)
    user = {"id": owner_id, "access_token": "user-token"}
    calculation = {
        "result_id": "result-1",
        "source_id": "dataset-1",
        "source_type": "dataset",
        "source": "inventario.xlsx",
        "source_version": 3,
        "calculated_at": "2026-12-12T00:00:00+00:00",
        "mapping": {"codigo": "SKU"},
        "config": {"hist": 12},
        "summary": {"items_analyzed": 1, "suggested_units": 2},
        "dataframe": pd.DataFrame({"SKU": ["001"]}),
    }

    record_projected_run(user, company_id, calculation)
    restored = read_projected_settings(user, company_id)

    assert restored["last_run"]["result_id"] == "result-1"
    assert restored["last_run"]["summary"]["suggested_units"] == 2
    assert "dataframe" not in restored["last_run"]


def test_projected_settings_reject_duplicate_column_roles() -> None:
    with pytest.raises(ValidationError):
        ProjectedSettingsUpdateRequest(
            company_id="01234567-89ab-cdef-0123-456789abcdef",
            mapping={"codigo": "SKU", "stock": "SKU"},
        )