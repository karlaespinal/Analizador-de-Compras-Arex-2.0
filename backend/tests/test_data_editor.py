import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.data_editor import apply_editor_operation
from backend.services.data_sessions import create_data_session, delete_data_session, get_data_session


def _create_dataset(owner_id: str = "editor-user") -> str:
    return create_data_session(
        owner_id,
        "productos.csv",
        pd.DataFrame({"SKU": ["A-1", "A-1", "B-2"], "Costo": [10, 10, 20]}),
    )


def test_editor_applies_core_transformation_and_supports_undo_and_reset() -> None:
    dataset_id = _create_dataset()
    app.dependency_overrides[get_current_user] = lambda: {"id": "editor-user", "email": "editor@example.com"}
    client = TestClient(app)
    try:
        edit_response = client.post(
            f"/api/v1/data/editor/{dataset_id}/operations",
            json={
                "operation": "renombrar_columna",
                "parameters": {"columna": "SKU", "nuevo_nombre": "Código"},
                "expected_version": 0,
            },
        )
        edited_response = client.get(f"/api/v1/data/editor/{dataset_id}")
        undo_response = client.post(f"/api/v1/data/editor/{dataset_id}/undo", json={"expected_version": 1})
        reset_response = client.post(f"/api/v1/data/editor/{dataset_id}/reset", json={"expected_version": 2})
        original_after = get_data_session(dataset_id, "editor-user").dataframe
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, "editor-user")

    assert edit_response.status_code == 200, edit_response.text
    assert edited_response.status_code == 200
    assert edited_response.json()["columns"] == ["Código", "Costo"]
    assert edited_response.json()["history"][0]["operacion"] == "Renombrar columna"
    assert undo_response.status_code == 200
    assert undo_response.json()["columns"] == ["SKU", "Costo"]
    assert reset_response.status_code == 200
    assert reset_response.json()["changes_pending"] is False
    assert original_after.columns.tolist() == ["SKU", "Costo"]


def test_editor_rejects_stale_version_and_keeps_dataset_unchanged() -> None:
    dataset_id = _create_dataset()
    app.dependency_overrides[get_current_user] = lambda: {"id": "editor-user", "email": "editor@example.com"}
    try:
        response = TestClient(app).post(
            f"/api/v1/data/editor/{dataset_id}/operations",
            json={
                "operation": "eliminar_columnas",
                "parameters": {"columnas": ["Costo"]},
                "expected_version": 4,
            },
        )
        dataset = get_data_session(dataset_id, "editor-user").dataframe
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, "editor-user")

    assert response.status_code == 409
    assert dataset.columns.tolist() == ["SKU", "Costo"]


def test_editor_requires_confirmation_and_rejects_unknown_columns_without_mutation() -> None:
    dataset_id = _create_dataset()
    app.dependency_overrides[get_current_user] = lambda: {"id": "editor-user", "email": "editor@example.com"}
    client = TestClient(app)
    try:
        unconfirmed = client.post(
            f"/api/v1/data/editor/{dataset_id}/operations",
            json={
                "operation": "eliminar_columnas",
                "parameters": {"columnas": ["Costo"]},
                "expected_version": 0,
            },
        )
        unknown_column = client.post(
            f"/api/v1/data/editor/{dataset_id}/operations",
            json={
                "operation": "reemplazar_valores",
                "parameters": {"columnas": ["Inexistente"], "valor_anterior": "1", "valor_nuevo": "2"},
                "expected_version": 0,
            },
        )
        dataset = get_data_session(dataset_id, "editor-user").dataframe
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, "editor-user")

    assert unconfirmed.status_code == 422
    assert unknown_column.status_code == 422
    assert dataset.columns.tolist() == ["SKU", "Costo"]


def test_editor_endpoints_are_scoped_to_the_uploading_user() -> None:
    dataset_id = _create_dataset("owner-user")
    app.dependency_overrides[get_current_user] = lambda: {"id": "other-user", "email": "other@example.com"}
    try:
        response = TestClient(app).get(f"/api/v1/data/editor/{dataset_id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, "owner-user")

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("operation", "parameters", "expected_columns", "expected_rows"),
    [
        (
            "separar_por_delimitador",
            {"columna": "Código", "delimitador": "-", "nombres": ["Prefijo", "Número"]},
            ["Código", "Prefijo", "Número", "Costo", "Nota", "Vacía"],
            4,
        ),
        ("convertir_tipo", {"columna": "Costo", "tipo_destino": "Texto"}, ["Código", "Costo", "Nota", "Vacía"], 4),
        (
            "concatenar_columnas",
            {"columnas": ["Código", "Costo"], "nombre_nueva": "CodCosto"},
            ["Código", "Costo", "Nota", "Vacía", "CodCosto"],
            4,
        ),
        ("eliminar_duplicados", {"confirmar": True}, ["Código", "Costo", "Nota", "Vacía"], 3),
        ("limpiar_espacios", {"columnas": ["Nota"]}, ["Código", "Costo", "Nota", "Vacía"], 4),
        ("eliminar_filas_vacias", {"confirmar": True}, ["Código", "Costo", "Nota", "Vacía"], 3),
        ("eliminar_columnas_vacias", {"confirmar": True}, ["Código", "Costo", "Nota"], 4),
        (
            "reemplazar_valores",
            {"columnas": ["Código"], "valor_anterior": "A-1", "valor_nuevo": "Z-9"},
            ["Código", "Costo", "Nota", "Vacía"],
            4,
        ),
        ("eliminar_columnas", {"columnas": ["Vacía"], "confirmar": True}, ["Código", "Costo", "Nota"], 4),
        (
            "renombrar_columna",
            {"columna": "Código", "nuevo_nombre": "Código nuevo"},
            ["Código nuevo", "Costo", "Nota", "Vacía"],
            4,
        ),
        (
            "gestionar_nulos",
            {"columnas": ["Código"], "estrategia": "rellenar", "valor_relleno": "SIN-CODIGO"},
            ["Código", "Costo", "Nota", "Vacía"],
            4,
        ),
    ],
)
def test_editor_exposes_all_legacy_transformations(
    operation: str,
    parameters: dict,
    expected_columns: list[str],
    expected_rows: int,
) -> None:
    dataframe = pd.DataFrame({
        "Código": ["A-1", "A-1", "B-2", None],
        "Costo": [10, 10, 20, None],
        "Nota": [" hola  mundo ", " hola  mundo ", "x", None],
        "Vacía": [None, None, None, None],
    })
    original = dataframe.copy(deep=True)
    dataset_id = create_data_session("operation-user", "operaciones.csv", dataframe)
    try:
        result = apply_editor_operation(dataset_id, "operation-user", operation, parameters, 0)
        edited = get_data_session(dataset_id, "operation-user").dataframe
    finally:
        delete_data_session(dataset_id, "operation-user")

    assert result.columns == expected_columns
    assert result.total_rows == expected_rows
    pd.testing.assert_frame_equal(dataframe, original)
    assert edited.columns.tolist() == expected_columns

def test_arex_uses_editor_history():
    import pandas as pd
    from backend.services.data_sessions import create_data_session, delete_data_session
    from backend.services.data_editor import undo_editor_operation
    from backend.services.arex_tools import execute_arex_tool, apply_projected_proposal
    key = create_data_session("editor-agent", "source.csv", pd.DataFrame({"sku": ["A", "A"]}))
    try:
        proposal = execute_arex_tool("transformar_datos", dict(operation="eliminar_duplicados", parameters={"columnas": ["sku"]}), "editor-agent", key, None)
        result = apply_projected_proposal(proposal["proposal_id"], "editor-agent", None)
        assert result["rows"] == 1
        restored = undo_editor_operation(key, "editor-agent", result["version"])
        assert restored.total_rows == 2 and not restored.history
    finally:
        delete_data_session(key, "editor-agent")


def test_agent_insert_uses_editor_types_and_undo():
    import pytest
    import pandas as pd
    from backend.services.arex_agent.context import Context
    from backend.services.arex_tools import dispatch, apply_projected_proposal
    from backend.services.data_editor import undo_editor_operation
    from backend.services.data_sessions import create_data_session, delete_data_session

    owner = "typed-insert"
    key = create_data_session(owner, "stock.csv", pd.DataFrame({"SKU": ["001"], "Stock": [4]}))
    ctx = Context(owner, key, None)
    try:
        for bad in ({"SKU": "002", "Stock": "x"}, {"SKU": "001", "Stock": 2}):
            with pytest.raises(ValueError):
                dispatch(ctx, "editar_datos", {"operaciones": [dict(op="add_row", key="SKU", values=bad)]})
        with pytest.raises(ValueError):
            dispatch(ctx, "transformar_datos", dict(operation="eliminar_duplicados", parameters={"sql": "x"}))
        row = dict(op="add_row", key="SKU", values={"SKU": "002", "Stock": "8"})
        proposal = dispatch(ctx, "editar_datos", {"operaciones": [row]})
        assert len(ctx.dataset().dataframe) == 1
        state = apply_projected_proposal(proposal["proposal_id"], owner, None)
        assert state["preview"][1] == {"SKU": "002", "Stock": 8}
        assert undo_editor_operation(key, owner, state["version"]).total_rows == 1
    finally:
        delete_data_session(key, owner)

