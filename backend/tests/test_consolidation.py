from __future__ import annotations

import json
from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.schemas.consolidation import RelationshipSuggestionResponse
from backend.services.consolidation.relationships import WEIGHTS
from backend.security import get_current_user
from backend.services.data_sessions import create_data_session, delete_data_session


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {
        "id": owner_id,
        "email": f"{owner_id}@example.com",
    }
    return TestClient(app)


def _workbook() -> bytes:
    content = BytesIO()
    with pd.ExcelWriter(content, engine="openpyxl") as writer:
        pd.DataFrame([
            ["Informe de ventas", None, None],
            ["Cod_Articulo", "Cantidad", "Importe"],
            ["000042", 2, 19.5],
            ["000043", 1, 10.0],
        ]).to_excel(writer, sheet_name="Ventas", index=False, header=False)
        pd.DataFrame({"SKU": ["000042"], "Descripcion": ["Filtro"]}).to_excel(
            writer, sheet_name="Articulos", index=False,
        )
    return content.getvalue()


def _create_project(client: TestClient, name: str = "Proyecto prueba") -> str:
    response = client.post("/api/v1/consolidation/projects", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["project_id"]


def test_consolidation_inspects_multiple_sheets_profiles_and_preserves_codes() -> None:
    client = _client_for("consolidation-owner")
    project_id = None
    try:
        project_id = _create_project(client)
        workbook = _workbook()
        upload = [("files", ("comercial.xlsx", workbook, XLSX_MIME))]

        inspected = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources/inspect",
            files=upload,
        )
        assert inspected.status_code == 200, inspected.text
        assert inspected.json()["files"][0]["sheets"] == ["Ventas", "Articulos"]

        selections = [
            {"file_index": 0, "sheet": "Ventas", "logical_name": "Ventas", "header_row": 2},
            {"file_index": 0, "sheet": "Articulos", "logical_name": "Articulos", "header_row": 1},
        ]
        added = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("comercial.xlsx", workbook, XLSX_MIME))],
            data={"selections": json.dumps(selections)},
        )
        assert added.status_code == 201, added.text
        sources = added.json()["sources"]
        assert len(sources) == 2
        sales = next(source for source in sources if source["logical_name"] == "Ventas")
        assert sales["rows"] == 2
        assert sales["columns"] == ["Cod_Articulo", "Cantidad", "Importe"]

        preview = client.get(
            f"/api/v1/consolidation/projects/{project_id}/sources/{sales['source_id']}/preview"
        )
        assert preview.status_code == 200
        assert preview.json()["records"][0]["Cod_Articulo"] == "000042"

        profile = client.get(
            f"/api/v1/consolidation/projects/{project_id}/sources/{sales['source_id']}/profile"
        )
        assert profile.status_code == 200, profile.text
        article_code = next(column for column in profile.json()["columns"] if column["name"] == "Cod_Articulo")
        assert article_code["semantic_type"] == "identifier"
        assert article_code["unique_values"] == 2
        assert article_code["null_count"] == 0

        project_profiles = client.post(f"/api/v1/consolidation/projects/{project_id}/profile")
        assert project_profiles.status_code == 200, project_profiles.text
        profiles_by_name = {item["logical_name"]: item for item in project_profiles.json()["sources"]}
        assert set(profiles_by_name) == {"Ventas", "Articulos"}
        assert profiles_by_name["Ventas"]["row_count"] == 2
        assert profiles_by_name["Articulos"]["column_count"] == 2

        detected = client.post(f"/api/v1/consolidation/projects/{project_id}/relationships/detect")
        assert detected.status_code == 200, detected.text
        assert any(
            relationship["source_table"] == "Ventas"
            and relationship["target_table"] == "Articulos"
            and relationship["source_columns"] == ["Cod_Articulo"]
            and relationship["target_columns"] == ["SKU"]
            for relationship in detected.json()["relationships"]
        )
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_csv_keeps_leading_zeroes_and_reports_column_quality() -> None:
    client = _client_for("consolidation-csv-owner")
    project_id = None
    try:
        project_id = _create_project(client, "CSV de repuestos")
        selection = [{"file_index": 0, "logical_name": "Inventario", "header_row": 1}]
        response = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("inventario.csv", b"SKU;Existencia\n000123;4\n000124;\n", "text/csv"))],
            data={"selections": json.dumps(selection)},
        )
        assert response.status_code == 201, response.text
        source_id = response.json()["sources"][0]["source_id"]
        preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview")
        assert preview.json()["records"][0]["SKU"] == "000123"

        profile = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/profile")
        columns = {column["name"]: column for column in profile.json()["columns"]}
        assert columns["Existencia"]["null_count"] == 1
        assert columns["SKU"]["semantic_type"] == "identifier"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_automatic_report_endpoint_returns_a_draft_without_persisting_the_temporary_catalog() -> None:
    client = _client_for("consolidation-auto-report-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Informe automático efímero")
        csv_content = (
            "Venta_Neta,Costo_de_Ventas,Familia,Vendedor_ID,Moneda\n"
            "100.00,60.00,Filtros,1,DOP\n"
            "200.00,100.00,Bombas,2,DOP\n"
            "50.00,20.00,Filtros,1,DOP\n"
        ).encode("utf-8")
        added = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("ventas.csv", csv_content, "text/csv"))],
            data={"selections": json.dumps([{"file_index": 0, "logical_name": "Ventas", "header_row": 1}])},
        )
        assert added.status_code == 201, added.text

        report = client.post(f"/api/v1/consolidation/projects/{project_id}/analytics/auto-report")
        assert report.status_code == 200, report.text
        payload = report.json()
        assert payload["status"] == "ready"
        assert payload["mode"] == "read_only_temporary_draft"
        assert len(payload["widgets"]) == 3
        kpi = next(widget for widget in payload["widgets"] if widget["kind"] == "kpi")
        assert kpi["result"]["totals"]["Total de ventas netas · Ventas"] == "350.00"
        assert kpi["result"]["totals"]["Beneficio bruto preliminar · Ventas"] == "170.00"

        catalog = client.get(f"/api/v1/consolidation/projects/{project_id}/analytics/catalog")
        assert catalog.status_code == 200, catalog.text
        assert catalog.json()["catalog"]["measures"] == []
        assert catalog.json()["catalog"]["dimensions"] == []
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_project_indicator_availability_and_execution_are_revision_scoped_and_ephemeral() -> None:
    client = _client_for("consolidation-indicator-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Disponibilidad KPI por proyecto")
        csv_content = (
            "Venta_Neta,Costo_Venta,Familia,Vendedor_ID,Moneda\n"
            "100.00,60.00,Filtros,1,DOP\n"
            "200.00,100.00,Bombas,2,DOP\n"
            "50.00,20.00,Filtros,1,DOP\n"
        ).encode("utf-8")
        added = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("ventas.csv", csv_content, "text/csv"))],
            data={"selections": json.dumps([{"file_index": 0, "logical_name": "Ventas", "header_row": 1}])},
        )
        assert added.status_code == 201, added.text

        evaluation_response = client.get(f"/api/v1/consolidation/projects/{project_id}/analytics/indicators")
        assert evaluation_response.status_code == 200, evaluation_response.text
        evaluation = evaluation_response.json()
        assert len(evaluation["templates"]) == 57
        assert evaluation["evaluation"]["mode"] == "read_only_temporary"
        assert evaluation["measures"] == []
        seller_sales = next(item for item in evaluation["templates"] if item["id"] == "seller.sales")
        assert seller_sales["status"] == "available"
        candidate = seller_sales["candidates"][0]
        assert any(
            item["seller_dimension"] and item["dimension_id"] == candidate["default_dimension_id"]
            for item in candidate["eligible_dimensions"]
        )

        execution = client.post(
            f"/api/v1/consolidation/projects/{project_id}/analytics/indicators/execute",
            json={
                "expected_revision": evaluation["revision"],
                "candidate_id": candidate["candidate_id"],
                "visualization": "table",
            },
        )
        assert execution.status_code == 200, execution.text
        result = execution.json()
        assert result["status"] == "calculated_not_certified"
        assert result["reconciliation"]["status"] == "matched"
        assert {str(row["Vendedor_ID"]) for row in result["result"]["records"]} == {"1", "2"}
        assert result["result"]["totals"][result["measure"]["name"]] == "350.00"

        catalog = client.get(f"/api/v1/consolidation/projects/{project_id}/analytics/catalog")
        assert catalog.status_code == 200, catalog.text
        assert catalog.json()["catalog"]["measures"] == []
        assert catalog.json()["catalog"]["dimensions"] == []

        stale = client.post(
            f"/api/v1/consolidation/projects/{project_id}/analytics/indicators/execute",
            json={
                "expected_revision": evaluation["revision"] + 1,
                "candidate_id": candidate["candidate_id"],
                "visualization": "table",
            },
        )
        assert stale.status_code == 409
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_preserves_excel_numeric_cells_with_zero_padding_format() -> None:
    from openpyxl import load_workbook

    workbook = BytesIO()
    pd.DataFrame({"SKU": [123], "Existencia": [4]}).to_excel(workbook, index=False)
    loaded = load_workbook(BytesIO(workbook.getvalue()))
    loaded.active["A2"].number_format = "000000"
    formatted = BytesIO()
    loaded.save(formatted)
    loaded.close()

    client = _client_for("consolidation-excel-format-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Códigos formateados")
        selections = [{"file_index": 0, "sheet": "Sheet1", "logical_name": "Articulos"}]
        response = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("articulos.xlsx", formatted.getvalue(), XLSX_MIME))],
            data={"selections": json.dumps(selections)},
        )
        assert response.status_code == 201, response.text
        source_id = response.json()["sources"][0]["source_id"]
        preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview")
        assert preview.status_code == 200
        assert preview.json()["records"][0]["SKU"] == "000123"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_can_reference_data_lineal_source() -> None:
    client = _client_for("consolidation-lineal-owner")
    project_id = None
    dataset_id = create_data_session(
        "consolidation-lineal-owner",
        "lineal.csv",
        pd.DataFrame({"SKU": ["000007"], "Stock": [3]}),
    )
    try:
        project_id = _create_project(client, "Reutilizar Datos Lineal")
        response = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources/from-dataset",
            json={"dataset_id": dataset_id, "logical_name": "Inventario", "version": "original"},
        )
        assert response.status_code == 201, response.text
        source_id = response.json()["source_id"]
        preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview")
        assert preview.status_code == 200
        assert preview.json()["records"][0]["SKU"] == "000007"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        delete_data_session(dataset_id, "consolidation-lineal-owner")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_project_is_not_visible_to_another_user() -> None:
    owner_client = _client_for("consolidation-owner-a")
    project_id = None
    try:
        project_id = _create_project(owner_client, "Privado")
        other_client = _client_for("consolidation-owner-b")
        try:
            response = other_client.get(f"/api/v1/consolidation/projects/{project_id}")
        finally:
            app.dependency_overrides.pop(get_current_user, None)
        assert response.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: {
            "id": "consolidation-owner-a", "email": "consolidation-owner-a@example.com",
        }
        if project_id:
            owner_client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_verifies_active_company_membership(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.api.routes import consolidation

    verified = []
    monkeypatch.setattr(
        consolidation,
        "verify_projected_company",
        lambda user, company_id: verified.append((user["id"], company_id)),
    )
    monkeypatch.setattr(
        consolidation,
        "verify_projected_company_write",
        lambda user, company_id: verified.append((user["id"], company_id)),
    )
    client = _client_for("consolidation-company-owner")
    project_id = None
    try:
        response = client.post(
            "/api/v1/consolidation/projects",
            headers={"X-AREX-Company": "company-test"},
            json={"name": "Empresa autorizada"},
        )
        assert response.status_code == 201, response.text
        project_id = response.json()["project_id"]
        assert verified == [("consolidation-company-owner", "company-test")]
        denied = client.get(
            f"/api/v1/consolidation/projects/{project_id}",
            headers={"X-AREX-Company": "another-company"},
        )
        assert denied.status_code == 404
    finally:
        if project_id:
            client.delete(
                f"/api/v1/consolidation/projects/{project_id}",
                headers={"X-AREX-Company": "company-test"},
            )
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_rejects_company_writes_for_read_only_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.api.routes import consolidation
    from backend.services.projected_settings import ProjectedSettingsError

    def deny_write(*_args) -> None:
        raise ProjectedSettingsError("Rol de solo lectura.", 403)

    monkeypatch.setattr(consolidation, "verify_projected_company_write", deny_write)
    client = _client_for("consolidation-read-only-owner")
    try:
        response = client.post(
            "/api/v1/consolidation/projects",
            headers={"X-AREX-Company": "company-test"},
            json={"name": "Debe denegarse"},
        )
        assert response.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_detects_and_confirms_a_relationship_between_sources() -> None:
    client = _client_for("consolidation-relationship-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Relaciones entre fuentes")
        selections = [
            {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
            {"file_index": 1, "logical_name": "Articulos", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"COD_ART,Importe\n000042,10\n000042,20\n000043,5\n", "text/csv")),
                ("files", ("articulos.csv", b"SKU,Descripcion\n000042,Filtro\n000043,Aceite\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text

        detected = client.post(f"/api/v1/consolidation/projects/{project_id}/relationships/detect")
        assert detected.status_code == 200, detected.text
        suggestion = next(
            relationship for relationship in detected.json()["relationships"]
            if relationship["source_table"] == "Ventas" and relationship["target_table"] == "Articulos"
        )
        assert suggestion["source_columns"] == ["COD_ART"]
        assert suggestion["target_columns"] == ["SKU"]
        assert suggestion["cardinality"] == "N:1"
        assert suggestion["unique_value_coverage"] == 1.0
        assert suggestion["row_coverage"] == 1.0
        assert suggestion["status"] == "proposed"
        assert suggestion["sample_matches"]
        base = f"/api/v1/consolidation/projects/{project_id}/relationships"
        path = base + "/" + suggestion["relationship_id"]
        assert client.patch(path, json={"filter_direction": "none"}).status_code == 200
        assert client.post(path + "/validate").status_code == 200
        again = client.post(base + "/detect").json()["relationships"]
        assert next(r for r in again if r["relationship_id"] == suggestion["relationship_id"])["filter_direction"] == "none"

        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "confirmed"
        assert confirmed.json()["filter_direction"] == "none"
        assert confirmed.json()["relationship_id"] == suggestion["relationship_id"]
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_sampled_candidate_requires_full_validation_before_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.services.consolidation import relationships

    monkeypatch.setattr(relationships, "CANDIDATE_SAMPLE_SIZE", 2)
    client = _client_for("consolidation-sampled-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Validación completa")
        selections = [
            {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
            {"file_index": 1, "logical_name": "Clientes", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"ID_CLIENTE,Importe\nC1,10\nC1,20\nC2,30\nC2,40\n", "text/csv")),
                ("files", ("clientes.csv", b"CODIGO,Nombre\nC1,Cliente 1\nC2,Cliente 2\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text
        detected = client.post(f"/api/v1/consolidation/projects/{project_id}/relationships/detect")
        assert detected.status_code == 200, detected.text
        suggestion = next(item for item in detected.json()["relationships"] if item["source_table"] == "Ventas")
        assert suggestion["validation_state"] == "sampled"
        assert suggestion["candidate_discovery_sampled"] is True

        premature = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/decision",
            json={"decision": "confirm"},
        )
        assert premature.status_code == 409

        validation = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/validate",
        )
        assert validation.status_code == 200, validation.text
        assert validation.json()["valid"] is True
        assert validation.json()["source_rows"] == 4
        assert validation.json()["confidence"] is not None
        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "confirmed"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_manual_composite_relationship_is_validated_before_confirmation() -> None:
    client = _client_for("consolidation-composite-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Clave compuesta")
        selections = [
            {"file_index": 0, "logical_name": "Movimientos", "header_row": 1},
            {"file_index": 1, "logical_name": "Inventario", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("movimientos.csv", b"Articulo,Almacen,Importe\nA,N,10\nA,N,12\nA,S,20\nB,N,30\n", "text/csv")),
                ("files", ("inventario.csv", b"SKU,Bodega,Existencia\nA,N,2\nA,S,3\nB,N,4\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text
        source, target = uploaded.json()["sources"]
        created = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships",
            json={
                "source_id": source["source_id"],
                "source_columns": ["Articulo", "Almacen"],
                "target_id": target["source_id"],
                "target_columns": ["SKU", "Bodega"],
                "cardinality": "N:1",
                "filter_direction": "single",
            },
        )
        assert created.status_code == 201, created.text
        relationship = created.json()
        assert relationship["created_by"] == "manual"
        assert relationship["evidence"] == {}
        legacy = {**relationship, "evidence": dict.fromkeys(WEIGHTS, 0.0)}
        assert RelationshipSuggestionResponse.model_validate(legacy).evidence == {}
        assert legacy["evidence"] == dict.fromkeys(WEIGHTS, 0.0)
        automatic = {**legacy, "created_by": "automatic"}
        assert RelationshipSuggestionResponse.model_validate(automatic).evidence == legacy["evidence"]
        assert relationship["status"] == "proposed"

        validation = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relationship['relationship_id']}/validate",
        )
        assert validation.status_code == 200, validation.text
        assert validation.json()["valid"] is True
        assert validation.json()["cardinality"] == "N:1"
        assert validation.json()["matched_records"] == 4
        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relationship['relationship_id']}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "confirmed"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_does_not_confirm_many_to_many_relationships() -> None:
    client = _client_for("consolidation-many-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Cardinalidad ambigua")
        selections = [
            {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
            {"file_index": 1, "logical_name": "Clientes", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"ID_CLIENTE,Importe\nC1,10\nC1,20\nC2,5\n", "text/csv")),
                ("files", ("clientes.csv", b"CODIGO,Nombre\nC1,Cliente 1\nC1,Duplicado\nC2,Cliente 2\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text
        detected = client.post(f"/api/v1/consolidation/projects/{project_id}/relationships/detect")
        assert detected.status_code == 200, detected.text
        suggestion = next(
            relationship for relationship in detected.json()["relationships"]
            if relationship["source_table"] == "Ventas" and relationship["target_table"] == "Clientes"
        )
        assert suggestion["cardinality"] == "N:N"
        assert suggestion["risk_of_multiplication"] is True

        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 409
        rejected = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{suggestion['relationship_id']}/decision",
            json={"decision": "reject"},
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "rejected"
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_consolidation_native_assets_are_served_from_the_active_frontend() -> None:
    client = TestClient(app)
    page = client.get("/")
    script = client.get("/js/modules/consolidation.js?v=20261220-phase61-mdm")
    analytics = client.get("/js/modules/consolidation-analytics.js")
    modeler = client.get("/js/modules/consolidation-modeler.js")
    stylesheet = client.get("/css/modules/consolidation.css?v=20261220-phase61-mdm")
    mdm = client.get("/js/modules/consolidation-mdm.js")

    assert page.status_code == 200
    assert 'href="./css/modules/consolidation.css?v=20261220-phase61-mdm"' in page.text
    assert script.status_code == 200
    assert "renderConsolidation" in script.text
    assert "detectRelationships" in script.text
    assert "consolidation-mdm.js" in script.text
    assert mdm.status_code == 200
    assert "renderMdmWorkspace" in mdm.text
    assert analytics.status_code == 200
    assert "renderAnalyticalWorkspace" in analytics.text
    assert modeler.status_code == 200
    assert "renderDataModeler" in modeler.text
    assert stylesheet.status_code == 200
    assert ".consolidation-module" in stylesheet.text
    assert "/api/v1/consolidation/projects/{project_id}/sources" in app.openapi()["paths"]
    assert "/api/v1/consolidation/projects/{project_id}/relationships/detect" in app.openapi()["paths"]
    assert "/api/v1/consolidation/projects/{project_id}/model" in app.openapi()["paths"]
    assert "/api/v1/consolidation/projects/{project_id}/model/validate" in app.openapi()["paths"]
    assert "/api/v1/consolidation/projects/{project_id}/analytics/query" in app.openapi()["paths"]
    assert "/api/v1/consolidation/projects/{project_id}/mdm/domains" in app.openapi()["paths"]


@pytest.mark.parametrize("filename", ["unsafe.xls", "not-supported.json"])
def test_consolidation_rejects_file_types_without_a_safe_reader(filename: str) -> None:
    client = _client_for("consolidation-format-owner")
    project_id = None
    try:
        project_id = _create_project(client, "Formatos")
        response = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources/inspect",
            files=[("files", (filename, b"sample", "application/octet-stream"))],
        )
        assert response.status_code == 415
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_excel_export_literals_and_identifiers_are_preserved():
    from openpyxl import load_workbook
    from backend.services.consolidation.exports import workbook_bytes

    payload = workbook_bytes(["=header", "Artículo", "Fecha", "Venta"],
                             [["=1+2", "000101", pd.Timestamp("2024-01-08"), "720000"]], 1,
                             numeric={"Venta"}, totals={"Venta": "720000"})
    book = load_workbook(BytesIO(payload))
    sheet = book["Resultados"]
    assert sheet["A1"].data_type == sheet["A2"].data_type == "s"
    assert sheet["A2"].value == "=1+2"
    assert sheet["B2"].value == "000101"
    assert sheet["C2"].value.date().isoformat() == "2024-01-08"
    assert sheet["D2"].value == book["Totales"]["A2"].value == 720000


def test_export_all_groups_with_revision_and_filtered_shares() -> None:
    from openpyxl import load_workbook

    client = _client_for("export-owner")
    project = f"/api/v1/consolidation/projects/{_create_project(client)}"
    try:
        selection = [{"file_index": 0, "logical_name": "Ventas", "header_row": 1}]
        upload = client.post(
            project + "/sources",
            files=[("files", ("ventas.csv", b"SKU;Valor\n000101;100\n000102;300\n000101;-25\n", "text/csv"))],
            data={"selections": json.dumps(selection)},
        )
        source = upload.json()["sources"][0]["source_id"]
        detail = client.get(f"{project}/sources/{source}/export")
        assert detail.status_code == 200
        assert list(load_workbook(BytesIO(detail.content)).active.values)[1][0] == "000101"
        catalog_url = project + "/analytics/catalog"
        context = client.get(catalog_url).json()
        catalog = context["catalog"]
        catalog["tables"] = [dict(source_id=source, name="Ventas", classification="fact", grain="Venta")]
        catalog["dimensions"] = [dict(dimension_id="sku", name="Producto", source_id=source,
                                      column="SKU", data_type="string")]
        catalog["measures"] = [dict(measure_id="importe", name="Importe", source_id=source,
                                    expression="SUM(Valor)")]
        saved = client.put(catalog_url, json={"expected_revision": context["revision"], **catalog})
        assert saved.status_code == 200, saved.text
        query = dict(fact_source_id=source, dimension_ids=["sku"], measure_ids=["importe"],
                     limit=1, offset=1, share_scope="general")
        result = client.post(project + "/analytics/query", json=query)
        assert result.status_code == 200, result.text
        assert len(result.json()["records"]) == 1
        export = project + "/analytics/export?expected_revision="
        assert client.post(export + str(context["revision"]), json=query).status_code == 409
        url = export + str(result.json()["revision"])
        response = client.post(url, json=query)
        assert response.status_code == 200, response.text
        assert "no-store" in response.headers["Cache-Control"]
        book = load_workbook(BytesIO(response.content))
        assert sorted(list(book.active.values)[1:]) == [("000101", 75, 20), ("000102", 300, 80)]
        assert list(book["Totales"].values)[1] == (375,)
        query.update(filters=[dict(dimension_id="sku", operator="eq", value="000101")], offset=0)
        for scope, expected in [("general", 20), ("filtered", 100)]:
            response = client.post(url, json={**query, "share_scope": scope})
            assert list(load_workbook(BytesIO(response.content)).active.values)[1:] == [("000101", 75, expected)]
    finally:
        client.delete(project)
        app.dependency_overrides.pop(get_current_user, None)
