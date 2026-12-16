from __future__ import annotations

from io import BytesIO

import pandas as pd
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session
from backend.services.projected_sessions import create_projected_result, delete_projected_result
from backend.services.related_tables import delete_connection, register_test_engine
from core.proyectado import calcular_proyectado


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": "projected@example.com"}
    return TestClient(app)


def _source() -> pd.DataFrame:
    return pd.DataFrame({
        "SKU": ["A-1", "B-2", "A-3"],
        "Descripción": ["Tornillo", "Tuerca", "Arandela"],
        "Stock": [0, 60, 2],
        "Mínimo": [5, 5, 4],
        "Máximo": [20, 100, 25],
        **{f"M.{12 - month}": [month + 2, month, month + 1] for month in range(12)},
    })


def _request(dataset_id: str) -> dict:
    return {
        "source_type": "dataset",
        "dataset_id": dataset_id,
        "mapping": {
            "codigo": "SKU",
            "descripcion": "Descripción",
            "stock": "Stock",
            "minimo": "Mínimo",
            "maximo": "Máximo",
        },
        "config": {"hist": 12, "leadtime": 7, "seguridad": 20, "servicio": 95},
    }


def test_projected_upload_matches_legacy_calculation_and_supports_filters_and_exports() -> None:
    owner_id = "projected-upload-owner"
    dataframe = _source()
    dataset_id = create_data_session(owner_id, "inventario.csv", dataframe)
    client = _client_for(owner_id)
    result_id = None
    published_dataset_id = None
    try:
        response = client.post("/api/v1/projected/calculate", json=_request(dataset_id))
        assert response.status_code == 200
        calculated = response.json()
        result_id = calculated["result_id"]

        request = _request(dataset_id)
        expected = calcular_proyectado(dataframe, request["mapping"], request["config"])
        assert calculated["summary"]["items_analyzed"] == len(expected)
        assert calculated["summary"]["items_to_buy"] == int((expected["Sugerido de compra"] > 0).sum())
        assert calculated["summary"]["suggested_units"] == int(expected["Sugerido de compra"].sum())

        published = client.post(f"/api/v1/projected/results/{result_id}/publish")
        assert published.status_code == 200, published.text
        published_dataset_id = published.json()["dataset_id"]
        dashboard = client.post("/api/v1/dashboard/analysis", json={"dataset_id": published_dataset_id})
        assert dashboard.status_code == 200, dashboard.text
        assert dashboard.json()["categories"]["compras"]["kpis"]["suggested_units"] == calculated["summary"]["suggested_units"]

        republished = client.post(
            f"/api/v1/projected/results/{result_id}/publish",
            params={"replace_dataset_id": published_dataset_id},
        )
        assert republished.status_code == 200, republished.text
        assert republished.json()["dataset_id"] == published_dataset_id
        assert republished.json()["version"] == 1
        stale = client.post(f"/api/v1/projected/results/{result_id}/export",
                            json={"format": "csv", "expected_version": 1})
        assert stale.status_code == 409
        refreshed = client.post("/api/v1/dashboard/analysis", json={"dataset_id": published_dataset_id})
        assert refreshed.status_code == 200
        assert refreshed.json()["version"] == 1

        query = client.post(
            f"/api/v1/projected/results/{result_id}/query",
            json={"search": "A-", "only_purchase": True, "page": 1, "page_size": 1},
        )
        assert query.status_code == 200
        matching = (expected["Sugerido de compra"] > 0) & expected["Código"].str.contains("A-")
        assert query.json()["total_rows"] == int(matching.sum())
        assert len(query.json()["records"]) == 1

        exported = client.post(
            f"/api/v1/projected/results/{result_id}/export",
            json={"format": "csv", "search": "A-", "only_purchase": True},
        )
        assert exported.status_code == 200
        assert "text/csv" in exported.headers["content-type"]
        assert "Código" in exported.content.decode("utf-8-sig")

        exported_xlsx = client.post(
            f"/api/v1/projected/results/{result_id}/export",
            json={"format": "xlsx", "search": "A-", "only_purchase": True},
        )
        assert exported_xlsx.status_code == 200
        assert exported_xlsx.content[:2] == b"PK"

    finally:
        if result_id:
            client.delete(f"/api/v1/projected/results/{result_id}")
        if published_dataset_id:
            client.delete(f"/api/v1/data/{published_dataset_id}")
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)


def test_projected_query_filters_by_brand_abc_and_family() -> None:
    owner_id = "projected-categorical-filters-owner"
    dataframe = _source().assign(
        Marca=["Acme", "Acme", "Bravo"],
        Familia=["Motor", "Frenos", "Motor"],
    )
    dataset_id = create_data_session(owner_id, "inventario.csv", dataframe)
    client = _client_for(owner_id)
    result_id = None
    try:
        request = _request(dataset_id)
        request["mapping"]["marca"] = "Marca"
        calculated = client.post("/api/v1/projected/calculate", json=request)
        assert calculated.status_code == 200, calculated.text
        result_id = calculated.json()["result_id"]

        unfiltered = client.post(
            f"/api/v1/projected/results/{result_id}/query",
            json={"page": 1, "page_size": 100},
        )
        assert unfiltered.status_code == 200, unfiltered.text
        query = unfiltered.json()
        assert set(query["filter_options"]["marca"]) == {"Acme", "Bravo"}
        assert set(query["filter_options"]["familia"]) == {"Frenos", "Motor"}
        assert query["filter_options"]["categoria_abc"]

        row = query["records"][0]
        filtered = client.post(
            f"/api/v1/projected/results/{result_id}/query",
            json={
                "page": 1,
                "page_size": 100,
                "marca": row["Marca"],
                "categoria_abc": row["Categoría ABC"],
                "familia": row["Familia"],
            },
        )
        assert filtered.status_code == 200, filtered.text
        assert filtered.json()["total_rows"] == 1
        assert filtered.json()["records"][0]["Código"] == row["Código"]

        exported = client.post(
            f"/api/v1/projected/results/{result_id}/export",
            json={
                "format": "csv",
                "marca": row["Marca"],
                "categoria_abc": row["Categoría ABC"],
                "familia": row["Familia"],
            },
        )
        assert exported.status_code == 200
        assert exported.content.decode("utf-8-sig").count("\n") == 2
    finally:
        if result_id:
            client.delete(f"/api/v1/projected/results/{result_id}")
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)


def test_projected_filter_options_are_scoped_to_other_selected_filters() -> None:
    owner_id = "projected-cascading-filters-owner"
    dataframe = pd.DataFrame({
        "Marca": ["Acme", "Acme", "Bravo"],
        "Categoría ABC": ["A", "B", "C"],
        "Familia": ["Motor", "Frenos", "Carrocería"],
        "Sugerido de compra": [1, 0, 3],
        "Código": ["A-1", "A-2", "B-1"],
    })
    result = create_projected_result(owner_id, "inventario.xlsx", len(dataframe), False, dataframe)
    client = _client_for(owner_id)
    try:
        filtered_by_brand = client.post(
            f"/api/v1/projected/results/{result.result_id}/query",
            json={"marca": "Acme", "page": 1, "page_size": 100},
        )
        assert filtered_by_brand.status_code == 200, filtered_by_brand.text
        assert filtered_by_brand.json()["filter_options"]["categoria_abc"] == ["A", "B"]
        assert filtered_by_brand.json()["filter_options"]["familia"] == ["Frenos", "Motor"]

        filtered_by_category = client.post(
            f"/api/v1/projected/results/{result.result_id}/query",
            json={"marca": "Acme", "categoria_abc": "A", "page": 1, "page_size": 100},
        )
        assert filtered_by_category.status_code == 200, filtered_by_category.text
        filtered_payload = filtered_by_category.json()
        assert filtered_payload["total_rows"] == 1
        assert [row["Categoría ABC"] for row in filtered_payload["records"]] == ["A"]
        assert filtered_payload["records"][0]["Código"] == "A-1"
        assert filtered_by_category.json()["filter_options"]["familia"] == ["Motor"]

        filtered_xlsx = client.post(
            f"/api/v1/projected/results/{result.result_id}/export",
            json={"format": "xlsx", "marca": "Acme", "categoria_abc": "A"},
        )
        assert filtered_xlsx.status_code == 200, filtered_xlsx.text
        workbook = load_workbook(BytesIO(filtered_xlsx.content), read_only=True, data_only=True)
        try:
            worksheet = workbook[workbook.sheetnames[0]]
            rows = list(worksheet.iter_rows(values_only=True))
            assert len(rows) == 2
            category_column = [cell.value for cell in worksheet[1]].index("Categoría ABC") + 1
            assert rows[1][category_column - 1] == "A"
        finally:
            workbook.close()
    finally:
        delete_projected_result(result.result_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)


def test_projected_exports_include_all_rows_and_format_dates() -> None:
    owner_id = "projected-export-all-rows-owner"
    row_count = 125
    dataframe = pd.DataFrame({
        "Código": [f"SKU-{index:03}" for index in range(row_count)],
        "Fecha de Ultima Compra": pd.to_datetime(["2024-07-23"] * row_count),
    })
    result = create_projected_result(owner_id, "inventario.xlsx", row_count, False, dataframe)
    client = _client_for(owner_id)
    try:
        page = client.post(
            f"/api/v1/projected/results/{result.result_id}/query",
            json={"page": 1, "page_size": 100},
        )
        assert page.status_code == 200, page.text
        assert len(page.json()["records"]) == 100
        assert page.json()["records"][0]["Fecha de Ultima Compra"] == "23/07/2024"

        csv_export = client.post(
            f"/api/v1/projected/results/{result.result_id}/export",
            json={"format": "csv"},
        )
        assert csv_export.status_code == 200, csv_export.text
        csv_rows = csv_export.content.decode("utf-8-sig").splitlines()
        assert len(csv_rows) == row_count + 1
        assert "23/07/2024" in csv_rows[1]

        xlsx_export = client.post(
            f"/api/v1/projected/results/{result.result_id}/export",
            json={"format": "xlsx"},
        )
        assert xlsx_export.status_code == 200, xlsx_export.text
        workbook = load_workbook(BytesIO(xlsx_export.content), read_only=True, data_only=True)
        try:
            worksheet = workbook[workbook.sheetnames[0]]
            rows = list(worksheet.iter_rows(values_only=True))
            assert len(rows) == row_count + 1
            assert rows[1][1] == "23/07/2024"
        finally:
            workbook.close()
    finally:
        delete_projected_result(result.result_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)


def test_projected_result_is_scoped_to_the_authenticated_user() -> None:
    owner_id = "projected-result-owner"
    dataset_id = create_data_session(owner_id, "inventario.csv", _source())
    owner_client = _client_for(owner_id)
    result_id = None
    try:
        response = owner_client.post("/api/v1/projected/calculate", json=_request(dataset_id))
        assert response.status_code == 200
        result_id = response.json()["result_id"]

        other_client = _client_for("projected-other-owner")
        isolated = other_client.post(
            f"/api/v1/projected/results/{result_id}/query",
            json={"page": 1, "page_size": 25},
        )
        assert isolated.status_code == 404
    finally:
        if result_id:
            delete_projected_result(result_id, owner_id)
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)


def test_projected_sql_uses_owned_connection_and_reports_row_limit(monkeypatch) -> None:
    owner_id = "projected-sql-owner"
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    metadata = MetaData()
    inventory = Table(
        "inventory",
        metadata,
        Column("sku", String, primary_key=True),
        Column("stock", Integer),
        Column("M.12", Integer),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(inventory.insert(), [
            {"sku": "A", "stock": 0, "M.12": 5},
            {"sku": "B", "stock": 3, "M.12": 2},
            {"sku": "C", "stock": 10, "M.12": 1},
        ])
    connection_id = register_test_engine(owner_id, engine)
    monkeypatch.setattr("backend.services.projected.MAX_SQL_ANALYSIS_ROWS", 2)
    client = _client_for(owner_id)
    result_id = None
    try:
        inspected = client.post("/api/v1/projected/inspect-sql", json={
            "connection_id": connection_id,
            "table": "inventory",
        })
        assert inspected.status_code == 200
        assert inspected.json()["mapping"]["codigo"] == "sku"
        response = client.post("/api/v1/projected/calculate", json={
            "source_type": "sql",
            "connection_id": connection_id,
            "table": "inventory",
            "mapping": {"codigo": "sku", "stock": "stock"},
            "config": {"hist": 3},
        })
        assert response.status_code == 200
        result_id = response.json()["result_id"]
        assert response.json()["source_rows"] == 2
        assert response.json()["more_rows_available"] is True
    finally:
        if result_id:
            client.delete(f"/api/v1/projected/results/{result_id}")
        app.dependency_overrides.pop(get_current_user, None)
        delete_connection(connection_id, owner_id)


def test_projected_rejects_mapping_columns_not_in_source() -> None:
    owner_id = "projected-invalid-map-owner"
    dataset_id = create_data_session(owner_id, "inventario.csv", _source())
    client = _client_for(owner_id)
    try:
        request = _request(dataset_id)
        request["mapping"]["stock"] = "password"
        response = client.post("/api/v1/projected/calculate", json=request)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 422


def test_projected_validation_reports_missing_required_inventory_mapping() -> None:
    owner_id = "projected-validation-owner"
    dataset_id = create_data_session(owner_id, "inventario.csv", _source())
    client = _client_for(owner_id)
    request = _request(dataset_id)
    request["mapping"]["stock"] = None
    try:
        response = client.post("/api/v1/projected/validate", json=request)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)

    assert response.status_code == 200, response.text
    assert response.json()["valid"] is False
    assert {item["role"] for item in response.json()["missing_required"]} == {"stock"}


def test_projected_accepts_global_order_minimum_and_supplier_multiple() -> None:
    owner_id = "projected-order-constraints-owner"
    dataset_id = create_data_session(owner_id, "inventario.csv", _source())
    client = _client_for(owner_id)
    request = _request(dataset_id)
    request["config"].update({"min_pedido": 13, "multiplo": 8})
    result_id = None
    try:
        response = client.post("/api/v1/projected/calculate", json=request)
        assert response.status_code == 200, response.text
        result_id = response.json()["result_id"]
        from backend.services.projected_sessions import get_projected_result

        result = get_projected_result(result_id, owner_id).dataframe
        row = result.loc[result["Código"].eq("A-1")].iloc[0]
        assert row["Sugerido de compra"] >= 13
        assert row["Sugerido de compra"] % 8 == 0
    finally:
        if result_id:
            client.delete(f"/api/v1/projected/results/{result_id}")
        app.dependency_overrides.pop(get_current_user, None)
        delete_data_session(dataset_id, owner_id)


def test_projected_requires_authentication() -> None:
    response = TestClient(app).post("/api/v1/projected/calculate", json=_request("not-found"))

    assert response.status_code == 401


def test_arex_rejects_different_company_for_projection():
    import pytest
    from backend.services.projected import validate_projected_source
    from backend.schemas.projected import ProjectedCalculateRequest
    owner = "isolated"
    key = create_data_session(owner, "inv.csv", _source(), "other")
    try:
        with pytest.raises(ValueError):
            validate_projected_source(ProjectedCalculateRequest(**_request(key)), owner)
    finally:
        delete_data_session(key, owner)


def test_agent_sort_before_pagination_and_undo_specific_result():
    from backend.services.arex_tools import dispatch, apply_projected_proposal
    from backend.services.arex_agent.context import Context
    from backend.services.projected_sessions import (create_projected_result, query_projected_result,
                                                      undo_projected_dataframe, delete_projected_result)
    owner = "specific-result"
    frame = pd.DataFrame({"Código": ["X", "Y", "Z"], "Marca": ["A", "B", "A"], "Sugerido de compra": [1, 9, 4]})
    results = [create_projected_result(owner, str(i), 3, False, frame.copy()) for i in range(2)]
    key = results[0].result_id
    try:
        ctx = Context(owner, None, None, result_id=key, conversation_id="sort")
        dispatch(ctx, "filtrar_proyectado", dict(marca="A", order="Sugerido de compra"))
        page = query_projected_result(key, owner, "", False, 1, 1, {"marca": "A"}, order="Sugerido de compra")
        assert page["records"][0]["Código"] == "Z"
        dispatch(ctx, "buscar_articulos", dict(source="proyectado", current_view=True))
        assert ctx.references()["proyectado"][0]["projection_view"]["marca"] == "A"
        proposal = dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": [
            dict(op="increase_percentage", column="Sugerido de compra", value=100, previous=True)]})
        assert proposal["affected_rows"] == 2 and proposal["operations"][0]["resolved_filters"]
        apply_projected_proposal(proposal["proposal_id"], owner, None)
        assert results[0].dataframe["Cantidad ajustada"].tolist() == [2, 9, 8]
        query_projected_result(results[1].result_id, owner, "", False, 1, 1)
        assert undo_projected_dataframe(owner, None, key, 1, selected=True).dataframe.equals(frame)
        assert results[1].edit_version == 0
    finally:
        for result in results:
            delete_projected_result(result.result_id, owner)



def test_agent_reinsert_from_source_and_reject_stale_purchase():
    import pytest
    from backend.services.arex_agent.context import Context
    from backend.services.arex_tools import dispatch, apply_projected_proposal
    from backend.services.projected import calculate_projected
    from backend.schemas.projected import ProjectedCalculateRequest
    from backend.services.projected_sessions import delete_projected_result

    owner = "reinsert"
    key = create_data_session(owner, "stock.csv", _source())
    result = calculate_projected(ProjectedCalculateRequest(**_request(key)), owner)
    ctx = Context(owner, key, None, result_id=result["result_id"])

    def propose(op):
        return dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": [op]})["proposal_id"]

    def confirm(proposal):
        ctx.result_version = apply_projected_proposal(proposal, owner, None)["version"]

    try:
        original = ctx.projected().dataframe.set_index("Código").loc["A-1"]
        insert = dict(op="add_row", code="A-1")
        with pytest.raises(ValueError):
            propose(insert)
        confirm(propose(dict(op="delete_rows", where_column="Código", where_value="A-1")))
        assert len(ctx.projected().dataframe) == 2
        confirm(propose(insert))
        restored = ctx.projected().dataframe.set_index("Código").loc["A-1"]
        pd.testing.assert_series_equal(original, restored, check_dtype=False)
        pending = propose(dict(op="update_row", column="Sugerido de compra", value=1,
                               where_column="Código", where_value="A-1"))
        edit = dispatch(ctx, "editar_datos", {"operaciones": [dict(op="update_row", column="Stock",
                        value=10, where_column="SKU", where_value="A-1")]})
        apply_projected_proposal(edit["proposal_id"], owner, None)
        with pytest.raises(ValueError, match="Recalcula"):
            confirm(pending)
        assert "Cantidad ajustada" not in ctx.projected().dataframe
    finally:
        delete_projected_result(ctx.result_id, owner)
        delete_data_session(key, owner)
