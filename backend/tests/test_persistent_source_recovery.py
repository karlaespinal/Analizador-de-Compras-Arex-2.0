from uuid import UUID

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.api.routes import workspace as routes
from backend.services import data_editor
from backend.services.data_sessions import DataSessionError, create_data_session, delete_data_session


OWNER = "11111111-1111-4111-8111-111111111111"
COMPANY = "22222222-2222-4222-8222-222222222222"
SOURCE = UUID("33333333-3333-4333-8333-333333333333")


def test_restore_active_source_rebuilds_a_missing_memory_session(monkeypatch):
    calls = []
    user = {"id": OWNER}
    frame = pd.DataFrame({"SKU": ["A"], "Stock": [7]})
    metadata = {"dataset_id": "new-session", "filename": "inventory.csv", "rows": 1}

    monkeypatch.setattr(routes.workspace, "active", lambda *args: {"source_id": SOURCE, "version": 4})
    monkeypatch.setattr(routes.workspace, "read", lambda *args: (frame, {"name": "inventory.csv", "current_version": 4}, {
        "artifact_sha256": "verified-hash",
    }))

    def create(owner, filename, dataframe, company, **kwargs):
        calls.append((owner, filename, dataframe, company, kwargs))
        return "new-session"

    monkeypatch.setattr(routes, "create_data_session", create)
    monkeypatch.setattr(routes, "read_data_metadata", lambda dataset_id, current_user: metadata)

    result = routes.restore_active("shared", None, (user, COMPANY))

    assert result is metadata
    assert calls[0][0:2] == (OWNER, "inventory.csv")
    assert calls[0][3] == COMPANY
    assert calls[0][4]["allow_eviction"] is False
    assert calls[0][4]["provenance"]["space"] == {"id": str(SOURCE), "version": 4, "current": 4}


def test_open_copy_commits_the_active_reference_only_after_recovery(monkeypatch):
    user = {"id": OWNER}
    frame = pd.DataFrame({"SKU": ["A"], "Stock": [7]})
    activated = []
    monkeypatch.setattr(routes.workspace, "active", lambda *args: None)
    monkeypatch.setattr(routes.workspace, "read", lambda *args: (frame, {"name": "inventory.csv", "current_version": 4}, {
        "artifact_sha256": "verified-hash",
    }))
    monkeypatch.setattr(routes, "create_data_session", lambda *args, **kwargs: "new-session")
    monkeypatch.setattr(routes.workspace, "activate", lambda *args: activated.append(args))
    monkeypatch.setattr(routes, "read_data_metadata", lambda *_: {"dataset_id": "new-session"})

    result = routes.open_copy(SOURCE, 4, "projected", (user, COMPANY))

    assert result == {"dataset_id": "new-session"}
    assert activated == [(OWNER, COMPANY, SOURCE, 4, "projected")]


def test_failed_open_does_not_replace_the_previous_active_source(monkeypatch):
    user = {"id": OWNER}
    frame = pd.DataFrame({"SKU": ["A"], "Stock": [7]})
    activated = []
    monkeypatch.setattr(routes.workspace, "active", lambda *args: None)
    monkeypatch.setattr(routes.workspace, "read", lambda *args: (frame, {"name": "inventory.csv", "current_version": 4}, {
        "artifact_sha256": "verified-hash",
    }))

    def fail_create(*args, **kwargs):
        raise DataSessionError("No hay espacio disponible.", 413)

    monkeypatch.setattr(routes, "create_data_session", fail_create)
    monkeypatch.setattr(routes.workspace, "activate", lambda *args: activated.append(args))

    with pytest.raises(HTTPException) as error:
        routes.open_copy(SOURCE, 4, "shared", (user, COMPANY))

    assert error.value.status_code == 413
    assert not activated


def test_persistent_transformations_replay_against_the_saved_snapshot():
    frame = pd.DataFrame({"SKU": [" A ", "B"]})
    operations = [
        {"operation": "limpiar_espacios", "parameters": {"columnas": ["SKU"]}},
        {"operation": "renombrar_columna", "parameters": {
            "columna": "SKU", "nuevo_nombre": "Item", "sobrescribir": False,
        }},
    ]

    restored = data_editor.replay_transformations(frame, operations)

    assert restored.to_dict("records") == [{"Item": "A"}, {"Item": "B"}]


def test_persistent_editor_operations_update_undo_and_reset_the_saved_stack(monkeypatch):
    frame = pd.DataFrame({"SKU": [" A ", "B"]})
    calls = []
    dataset_id = create_data_session(OWNER,"inventory.csv",frame,COMPANY,provenance={
        "space":{"id":str(SOURCE),"version":4},"transformations":[],
    })
    monkeypatch.setattr(data_editor.persistent_workspace,"replace_transformations",
                        lambda *args: calls.append(args[4]))
    parameters = {"columnas":["SKU"]}
    try:
        data_editor.apply_editor_operation(dataset_id,OWNER,"limpiar_espacios",parameters,0)
        data_editor.undo_editor_operation(dataset_id,OWNER,1)
        data_editor.apply_editor_operation(dataset_id,OWNER,"limpiar_espacios",parameters,2)
        data_editor.reset_editor(dataset_id,OWNER,3)
    finally:
        delete_data_session(dataset_id,OWNER)

    assert [len(stack) for stack in calls] == [1,0,1,0]