from __future__ import annotations

import pandas as pd

from backend.services.arex_tools import apply_projected_proposal, execute_arex_tool
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.projected_sessions import (
    create_projected_result,
    delete_projected_result,
    get_latest_projected_result,
    undo_projected_dataframe,
)


def test_arex_can_analyze_every_dashboard_column() -> None:
    owner_id = "arex-dashboard-tools-owner"
    dataframe = pd.DataFrame({f"columna_{index}": [index, index + 1] for index in range(40)})
    dataframe["columna_40"] = [12, 24]
    dataset_id = create_data_session(owner_id, "dashboard.csv", dataframe)
    try:
        analysis = execute_arex_tool("analizar_dashboard", {}, owner_id, dataset_id, None)
        column = execute_arex_tool(
            "consultar_columna_dashboard", {"columna": "columna_40"}, owner_id, dataset_id, None,
        )
    finally:
        delete_data_session(dataset_id, owner_id)

    assert "columna_40" in analysis["columns"]
    assert analysis["column_statistics"]["columna_40"]["max"] == 24
    assert column["statistics"]["mean"] == 18


def test_arex_can_analyze_every_projected_column() -> None:
    owner_id = "arex-projected-tools-owner"
    dataframe = pd.DataFrame({f"columna_{index}": [index, index + 1] for index in range(40)})
    dataframe["columna_40"] = [12, 24]
    result = create_projected_result(owner_id, "proyectado.csv", 2, False, dataframe)
    try:
        analysis = execute_arex_tool("analizar_proyectado", {}, owner_id, None, None)
        column = execute_arex_tool("consultar_columna_proyectado", {"columna": "columna_40"}, owner_id, None, None)
    finally:
        delete_projected_result(result.result_id, owner_id)

    assert "columna_40" in analysis["columns"]
    assert analysis["column_statistics"]["columna_40"]["max"] == 24
    assert column["statistics"]["mean"] == 18


def test_arex_can_propose_new_column_and_edit_projected_values_with_confirmation() -> None:
    owner_id = "arex-projected-edit-owner"
    dataframe = pd.DataFrame({"SKU": ["A-1", "B-2"], "Stock": [2, 4], "Clase": [None, "Normal"]})
    result = create_projected_result(owner_id, "proyectado.csv", 2, False, dataframe)
    try:
        proposal = execute_arex_tool(
            "proponer_cambios_proyectado",
            {
                "operaciones": [
                    {"op": "add_value_column", "column": "Estado", "value": "Revisado"},
                    {"op": "set_value", "column": "Stock", "value": 10, "where_column": "SKU", "where_value": "B-2"},
                    {"op": "add_formula_column", "column": "Stock doble", "formula": 'col("Stock") * 2'},
                    {"op": "set_value", "column": "Clase", "value": "Sin clasificar", "where_column": "Clase", "where_value": None},
                ],
            },
            owner_id,
            None,
            None,
        )
        before_confirmation = get_latest_projected_result(owner_id, None)
        assert before_confirmation.dataframe.equals(dataframe)

        applied = apply_projected_proposal(proposal["proposal_id"], owner_id, None)
        after_confirmation = get_latest_projected_result(owner_id, None)
        assert after_confirmation.dataframe["Estado"].tolist() == ["Revisado", "Revisado"]
        assert after_confirmation.dataframe["Stock"].tolist() == [2, 10]
        assert after_confirmation.dataframe["Stock doble"].tolist() == [4, 20]
        assert after_confirmation.dataframe["Clase"].tolist() == ["Sin clasificar", "Normal"]
        assert applied["version"] == 1
        assert undo_projected_dataframe(owner_id, None).dataframe.equals(dataframe)
    finally:
        delete_projected_result(result.result_id, owner_id)

def test_arex_rejects_executable_formula():
    import pytest
    from backend.services.arex_agent.changes import transform
    with pytest.raises(ValueError):
        transform(pd.DataFrame({"SKU": ["A"]}), [
            dict(op="add_formula_column", column="x", formula="__import__(123)")], None)


def test_filtered_dashboard_statistics_are_consistent():
    from backend.services.arex_agent.context import Context
    from backend.services.arex_agent.registry import dispatch

    owner = "filtered"
    key = create_data_session(owner, "stock.csv", pd.DataFrame({"SKU": ["A", "B"], "Stock": [10, 90]}))
    try:
        ctx = Context(owner, key, None, filters={"SKU": "A"})
        result = dispatch(ctx, "analizar_dashboard", {})
        assert result["rows"] == 1 and result["column_statistics"]["Stock"]["mean"] == 10
        assert dispatch(ctx, "detectar_anomalias", {"columna": "Stock"})["rows"] == 1
    finally:
        delete_data_session(key, owner)

