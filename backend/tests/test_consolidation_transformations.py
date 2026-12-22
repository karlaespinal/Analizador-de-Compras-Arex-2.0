from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.consolidation import executions, projects, transforms


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": f"{owner_id}@example.test"}
    return TestClient(app)


def _project_and_source(client: TestClient) -> tuple[str, str]:
    created = client.post("/api/v1/consolidation/projects", json={"name": "Transformaciones sintéticas"})
    assert created.status_code == 201, created.text
    project_id = created.json()["project_id"]
    uploaded = client.post(
        f"/api/v1/consolidation/projects/{project_id}/sources",
        files=[("files", ("stock.csv", b"SKU,Stock,Cost\n 000042 ,2,10\n000043,3,0\n,1,5\n", "text/csv"))],
        data={"selections": json.dumps([{"file_index": 0, "logical_name": "Inventario", "header_row": 1}])},
    )
    assert uploaded.status_code == 201, uploaded.text
    return project_id, uploaded.json()["sources"][0]["source_id"]


@pytest.mark.parametrize(
    ("how", "expected_left_keys", "expected_right_keys"),
    [
        ("inner", ["a", "a"], ["a", "a"]),
        ("left", ["a", "a", "b", None], ["a", "a", None, None]),
        ("right", ["a", "a", None, None], ["a", "a", "c", None]),
        ("full", ["a", "a", "b", None, None, None], ["a", "a", None, None, "c", None]),
        ("left_semi", ["a", "a"], None),
        ("left_anti", ["b", None], None),
    ],
)
def test_join_types_do_not_match_null_keys(
    how: str, expected_left_keys: list[str | None], expected_right_keys: list[str | None] | None,
) -> None:
    left = pd.DataFrame({"left_key": ["a", "b", None, "a"], "left_value": [1, 2, 3, 4]})
    right = pd.DataFrame({"right_key": ["a", "c", None], "right_value": [10, 30, 99]})
    params = {
        "left_columns": ["left_key"], "right_columns": ["right_key"],
        "how": how, "columns": ["right_value"],
    }

    result = transforms._run_join(left, right, params)

    def normalized(values: list) -> list:
        return [None if pd.isna(value) else value for value in values]

    assert sorted(normalized(result["left_key"].tolist()), key=lambda value: "" if value is None else value) == sorted(expected_left_keys, key=lambda value: "" if value is None else value)
    assert len(result) == len(expected_left_keys)
    if expected_right_keys is not None:
        assert sorted(normalized(result["right_key"].tolist()), key=lambda value: "" if value is None else value) == sorted(expected_right_keys, key=lambda value: "" if value is None else value)
    if how in {"left_semi", "left_anti"}:
        assert result.columns.tolist() == ["left_key", "left_value"]
    else:
        assert not (result.get("left_value", pd.Series(dtype=object)).eq(3) & result.get("right_value", pd.Series(dtype=object)).eq(99)).any()
    assert left["left_key"].iloc[0] == "a"
    assert pd.isna(right["right_key"].iloc[-1])


def test_join_preflight_is_exact_and_blocks_many_to_many_before_merge() -> None:
    left = pd.DataFrame({"key": ["x", "x", "y", None]})
    right = pd.DataFrame({"key": ["x", "x", "z"]})
    params = {"left_columns": ["key"], "right_columns": ["key"], "how": "left"}

    result = transforms.diagnose_join(left, right, params)

    assert result["estimate_exact"] is True
    assert result["estimated_output_rows"] == 6
    assert result["left_null_key_rows"] == 1
    assert result["many_to_many"] is True
    assert result["blocked"] is True
    with pytest.raises(transforms.TransformationError, match="N:N"):
        transforms._run_join(left, right, params)


def test_composite_join_and_pipeline_leave_original_sources_unchanged() -> None:
    inventory = pd.DataFrame({"SKU": [" 00001 ", "00002"], "Store": ["A", "A"], "Stock": [2, 3], "Cost": [4.5, 0.0]})
    prices = pd.DataFrame({"Code": ["00001", "00002"], "StoreCode": ["A", "A"], "Price": [10, 12]})
    original = inventory.copy(deep=True)
    sources = {"inventory": inventory, "prices": prices}
    pipeline = {
        "pipeline_id": "pipeline-1", "source_ids": ["inventory", "prices"], "depends_on": [],
        "operations": [
            {"step_id": "trim", "type": "trim", "parameters": {"column": "SKU"}},
            {"step_id": "join", "type": "join", "parameters": {
                "right_source_id": "prices", "left_columns": ["SKU", "Store"],
                "right_columns": ["Code", "StoreCode"], "how": "left", "columns": ["Price"],
            }},
            {"step_id": "value", "type": "calculated_column", "parameters": {
                "new_name": "Value", "expression": "Stock * Cost",
            }},
        ],
    }

    result = transforms.execute_pipeline("pipeline-1", {"pipeline-1": pipeline}, sources.__getitem__)

    assert result["SKU"].tolist() == ["00001", "00002"]
    assert result["Price"].tolist() == [10, 12]
    assert result["Value"].tolist() == [9.0, 0.0]
    pd.testing.assert_frame_equal(inventory, original)


def test_expression_parser_rejects_arbitrary_python_and_handles_zero_division() -> None:
    frame = pd.DataFrame({"Gross": [12.0, 0.0, None], "Discount": [2.0, 1.0, 2.0]})

    result = transforms.evaluate_expression("(Gross - Discount) / Gross", frame)

    assert result.iloc[0] == pytest.approx(10 / 12)
    assert pd.isna(result.iloc[1])
    assert pd.isna(result.iloc[2])
    with pytest.raises(transforms.TransformationError, match="no permitida"):
        transforms.evaluate_expression("__import__('os').system('whoami')", frame)


def test_cast_respects_regional_numeric_separators_and_keeps_identifiers_as_text() -> None:
    frame = pd.DataFrame({"SKU": pd.Series(["000123", "000004"], dtype="string"), "Cost": ["1.234,56", "0,25"]})

    result = transforms._apply_operation(frame, {
        "type": "cast_column",
        "parameters": {"column": "Cost", "target_type": "number", "decimal_separator": ",", "thousands_separator": "."},
    }, lambda _: frame)

    assert result["Cost"].tolist() == [1234.56, 0.25]
    assert result["SKU"].tolist() == ["000123", "000004"]
    assert str(result["SKU"].dtype) == "string"


def test_append_by_position_requires_confirmation_and_preserves_leading_zeroes() -> None:
    original = pd.DataFrame({"SKU": ["00001"], "Qty": [2]})
    extra = pd.DataFrame({"Code": ["00002"], "Units": [3]})
    loader = lambda source_id: extra
    pipeline = {
        "pipeline_id": "p", "source_ids": ["a", "b"], "operations": [{
            "type": "append", "parameters": {"source_ids": ["b"], "mode": "by_position"},
        }],
    }
    with pytest.raises(transforms.TransformationError, match="confirmación explícita"):
        transforms.execute_pipeline("p", {"p": pipeline}, lambda source_id: original if source_id == "a" else loader(source_id))
    pipeline["operations"][0]["parameters"]["confirm_by_position"] = True

    result = transforms.execute_pipeline("p", {"p": pipeline}, lambda source_id: original if source_id == "a" else loader(source_id))

    assert result["SKU"].tolist() == ["00001", "00002"]
    assert result["Qty"].tolist() == [2, 3]


def test_append_by_name_adds_missing_columns_without_deduplicating_rows() -> None:
    original = pd.DataFrame({"SKU": ["00001", "00001"], "Qty": [2, 3]})
    historical = pd.DataFrame({"SKU": ["00002"], "Family": ["Filters"]})
    result = transforms.execute_pipeline("append", {
        "append": {"pipeline_id": "append", "source_ids": ["current"], "operations": [{
            "type": "append", "parameters": {"source_ids": ["history"], "mode": "by_name"},
        }]},
    }, lambda source_id: original if source_id == "current" else historical)

    assert len(result) == 3
    assert result["SKU"].tolist() == ["00001", "00001", "00002"]
    assert result["Family"].isna().tolist() == [True, True, False]


def test_regex_quality_rule_rejects_unbounded_groups() -> None:
    frame = pd.DataFrame({"SKU": ["ABC1234", "ab", "XYZ9999"]})
    failures = transforms._rule_failure(frame, {
        "type": "regex", "columns": ["SKU"], "pattern": "[A-Z]{3}[0-9]{4}",
    }, lambda _: frame)
    assert failures.tolist() == [False, True, False]
    with pytest.raises(transforms.TransformationError, match="no es segura"):
        transforms._rule_failure(frame, {"type": "regex", "columns": ["SKU"], "pattern": "(.+)+"}, lambda _: frame)


def test_group_by_counts_rows_and_non_null_values_and_quality_examples_are_paged() -> None:
    frame = pd.DataFrame({"Family": ["A", "A", "B", None], "Amount": [2.0, None, 4.0, 5.0], "SKU": ["x", "x", "", None]})
    grouped = transforms._apply_operation(frame, {
        "type": "group_by", "parameters": {
            "columns": ["Family"], "aggregations": [
                {"function": "count", "name": "Rows"},
                {"function": "count", "column": "Amount", "name": "NonNullAmounts"},
                {"function": "sum", "column": "Amount", "name": "Total"},
            ],
        },
    }, lambda _: frame)
    report = transforms.analyze_quality(frame, [
        {"rule_id": "required", "name": "SKU required", "type": "required", "columns": ["SKU"]},
        {"rule_id": "unique", "name": "SKU unique", "type": "unique", "columns": ["SKU"]},
    ], lambda _: frame, offset=0, limit=1)

    assert grouped.set_index("Family").loc["A", "Rows"] == 2
    assert grouped.set_index("Family").loc["A", "NonNullAmounts"] == 1
    assert report["analysis_mode"] == "complete"
    assert report["rules"][0]["failed_rows"] == 2
    assert len(report["rules"][0]["examples"]) == 1
    assert report["null_values"] == 3


def test_pipeline_graph_rejects_cycles() -> None:
    with pytest.raises(transforms.TransformationError, match="circular"):
        transforms.validate_pipeline_graph({
            "one": {"depends_on": ["two"]},
            "two": {"depends_on": ["one"]},
        })


def test_processing_configuration_is_scoped_to_company_even_for_same_owner() -> None:
    project = projects.create_project("transform-scope-owner", "company-one", "Scoped processing")
    project_id = project["project_id"]
    try:
        configuration = projects.get_processing_configuration(project_id, "transform-scope-owner", "company-one")
        assert configuration["project_id"] == project_id
        with pytest.raises(projects.ConsolidationError) as error:
            projects.get_processing_configuration(project_id, "transform-scope-owner", "company-two")
        assert error.value.status_code == 404
    finally:
        projects.delete_project(project_id, "transform-scope-owner", "company-one")


def test_six_source_replenishment_pipeline_aggregates_before_joins() -> None:
    sources = {
        "products": pd.DataFrame({"SKU": ["0001", "0002"], "Supplier": ["S1", "S2"], "Name": ["Bolt", "Filter"]}),
        "inventory": pd.DataFrame({"SKU": ["0001", "0002"], "Stock": [4, 3], "UnitCost": [2.0, 3.0]}),
        "sales": pd.DataFrame({"SKU": ["0001", "0001", "0002"], "Amount": [10.0, 15.0, 5.0]}),
        "purchases": pd.DataFrame({"SKU": ["0001", "0001", "0002"], "Qty": [2, 3, 4]}),
        "suppliers": pd.DataFrame({"Supplier": ["S1", "S2"], "SupplierName": ["Acme", "Parts Co"]}),
        "calendar": pd.DataFrame({"Date": pd.to_datetime(["2026-01-01", "2026-02-01"]), "Month": [1, 2]}),
    }
    sales_pipeline = {
        "pipeline_id": "sales-aggregate", "source_ids": ["sales"], "depends_on": [],
        "operations": [{"type": "group_by", "parameters": {
            "columns": ["SKU"], "aggregations": [{"column": "Amount", "function": "sum", "name": "Sales"}],
        }}],
    }
    purchases_pipeline = {
        "pipeline_id": "purchase-aggregate", "source_ids": ["purchases"], "depends_on": [],
        "operations": [{"type": "group_by", "parameters": {
            "columns": ["SKU"], "aggregations": [{"column": "Qty", "function": "sum", "name": "Purchased"}],
        }}],
    }
    sources["sales_agg"] = transforms.execute_pipeline("sales-aggregate", {"sales-aggregate": sales_pipeline}, sources.__getitem__)
    sources["purchases_agg"] = transforms.execute_pipeline("purchase-aggregate", {"purchase-aggregate": purchases_pipeline}, sources.__getitem__)
    final_pipeline = {
        "pipeline_id": "consolidated", "source_ids": ["inventory", "products", "suppliers", "sales_agg", "purchases_agg"], "depends_on": [],
        "operations": [
            {"type": "join", "parameters": {
                "right_source_id": "products", "left_columns": ["SKU"], "right_columns": ["SKU"],
                "how": "left", "columns": ["Supplier", "Name"],
            }},
            {"type": "join", "parameters": {
                "right_source_id": "suppliers", "left_columns": ["Supplier"], "right_columns": ["Supplier"],
                "how": "left", "columns": ["SupplierName"],
            }},
            {"type": "join", "parameters": {
                "right_source_id": "sales_agg", "left_columns": ["SKU"], "right_columns": ["SKU"],
                "how": "left", "columns": ["Sales"],
            }},
            {"type": "join", "parameters": {
                "right_source_id": "purchases_agg", "left_columns": ["SKU"], "right_columns": ["SKU"],
                "how": "left", "columns": ["Purchased"],
            }},
            {"type": "calculated_column", "parameters": {"new_name": "InventoryValue", "expression": "Stock * UnitCost"}},
        ],
    }

    result = transforms.execute_pipeline("consolidated", {"consolidated": final_pipeline}, sources.__getitem__)

    assert len(sources) == 8  # seis fuentes originales y dos datasets agregados en memoria
    assert len(result) == 2
    assert result.set_index("SKU")["Sales"].to_dict() == {"0001": 25.0, "0002": 5.0}
    assert result.set_index("SKU")["Purchased"].to_dict() == {"0001": 5, "0002": 4}
    assert result.set_index("SKU")["InventoryValue"].to_dict() == {"0001": 8.0, "0002": 9.0}
    assert sources["sales"]["Amount"].tolist() == [10.0, 15.0, 5.0]
    assert sources["inventory"]["Stock"].tolist() == [4, 3]


def test_pipeline_api_saves_previews_executes_quality_and_isolates_owner() -> None:
    client = _client_for("transform-owner")
    project_id = None
    other_project_id = None
    try:
        project_id, source_id = _project_and_source(client)
        configuration = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines")
        assert configuration.status_code == 200
        initial_revision = configuration.json()["revision"]
        created = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": initial_revision,
            "name": "Inventario limpio",
            "source_ids": [source_id],
            "depends_on": [],
            "operations": [
                {"step_id": "trim-sku", "name": "Normalizar SKU", "type": "trim", "parameters": {"column": "SKU"}},
                {"step_id": "cast-stock", "name": "Stock numérico", "type": "cast_column", "parameters": {"column": "Stock", "target_type": "number"}},
                {"step_id": "cast-cost", "name": "Costo numérico", "type": "cast_column", "parameters": {"column": "Cost", "target_type": "number"}},
                {"step_id": "calculated-value", "name": "Valor", "type": "calculated_column", "parameters": {
                    "new_name": "Valor inventario", "expression": "Stock * Cost",
                }},
            ],
        })
        assert created.status_code == 201, created.text
        pipeline_id = created.json()["pipeline"]["pipeline_id"]
        no_change = client.put(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}", json={
            "expected_revision": created.json()["revision"],
            "name": created.json()["pipeline"]["name"],
            "source_ids": created.json()["pipeline"]["source_ids"],
            "depends_on": created.json()["pipeline"]["depends_on"],
            "operations": created.json()["pipeline"]["operations"],
        })
        assert no_change.status_code == 200, no_change.text
        assert no_change.json()["revision"] == created.json()["revision"]
        preview = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/preview", json={"limit": 2})
        assert preview.status_code == 200, preview.text
        assert preview.json()["rows"] == 3
        assert preview.json()["records"][0]["SKU"] == "000042"
        assert len(client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]) == 1

        quality = client.put(f"/api/v1/consolidation/projects/{project_id}/quality/rules", json={
            "expected_revision": created.json()["revision"],
            "rules": [{
                "rule_id": "required-sku", "name": "SKU requerido", "source_id": source_id,
                "type": "required", "columns": ["SKU"], "severity": "blocking", "active": True,
            }],
        })
        assert quality.status_code == 200, quality.text
        report = client.post(f"/api/v1/consolidation/projects/{project_id}/quality/run", json={"source_id": source_id, "limit": 1})
        assert report.status_code == 200, report.text
        assert report.json()["analysis_mode"] == "complete"
        assert report.json()["rules"][0]["failed_rows"] == 1
        assert len(report.json()["rules"][0]["examples"]) == 1

        invalid_rule = client.put(f"/api/v1/consolidation/projects/{project_id}/quality/rules", json={
            "expected_revision": quality.json()["revision"],
            "rules": [{
                "rule_id": "invalid-column", "name": "Columna externa", "source_id": source_id,
                "type": "required", "columns": ["not-in-source"],
            }],
        })
        assert invalid_rule.status_code == 422, invalid_rule.text
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"] == quality.json()["revision"]

        executed = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/execute")
        assert executed.status_code == 202, executed.text
        execution_id = executed.json()["execution_id"]
        status = client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{execution_id}")
        assert status.status_code == 200, status.text
        assert status.json()["status"] == "completed"
        derived_id = status.json()["result_source_id"]
        sources = client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]
        assert len(sources) == 2
        original_preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview")
        derived_preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{derived_id}/preview")
        assert original_preview.json()["records"][0]["SKU"] == " 000042 "
        assert derived_preview.json()["records"][0]["SKU"] == "000042"
        assert derived_preview.json()["records"][0]["Valor inventario"] == 20

        latest_config = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()
        definition = latest_config["pipelines"][0]
        invalid_update = client.put(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}", json={
            "expected_revision": latest_config["revision"],
            "name": f"{definition['name']} temporalmente inválido",
            "source_ids": definition["source_ids"],
            "depends_on": definition["depends_on"],
            "operations": [{"step_id": "invalid-step", "type": "trim", "parameters": {"column": "Missing"}}],
        })
        assert invalid_update.status_code == 200, invalid_update.text
        failed_execution = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/execute")
        failed_status = client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{failed_execution.json()['execution_id']}")
        assert failed_status.json()["status"] == "failed"
        assert failed_status.json()["error"]["code"] == "execution_failed"
        failed_config = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()
        assert failed_config["pipelines"][0]["last_run_source_id"] == derived_id
        assert len(client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]) == 2
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{derived_id}/preview").status_code == 200

        updated = client.put(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}", json={
            "expected_revision": failed_config["revision"],
            "name": f"{definition['name']} corregido",
            "source_ids": definition["source_ids"],
            "depends_on": definition["depends_on"],
            "operations": definition["operations"],
        })
        assert updated.status_code == 200, updated.text
        assert updated.json()["pipeline"]["status"] == "stale"
        assert updated.json()["pipeline"]["last_run_source_id"] == derived_id
        rerun = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/execute")
        assert rerun.status_code == 202, rerun.text
        rerun_status = client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{rerun.json()['execution_id']}")
        assert rerun_status.status_code == 200, rerun_status.text
        assert rerun_status.json()["status"] == "completed"
        assert rerun_status.json()["result_source_id"] == derived_id

        stale = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": initial_revision,
            "name": "Conflicto", "source_ids": [source_id], "operations": [],
        })
        assert stale.status_code == 409, stale.text

        other_project_id, other_source_id = _project_and_source(client)
        foreign_reference = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"],
            "name": "Referencia entre proyectos", "source_ids": [other_source_id], "operations": [],
        })
        assert foreign_reference.status_code == 404, foreign_reference.text
        client.delete(f"/api/v1/consolidation/projects/{other_project_id}")
        other_project_id = None

        removed = client.delete(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}")
        assert removed.status_code == 204, removed.text
        after_source_change = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines")
        assert after_source_change.json()["pipelines"][0]["status"] == "stale"
        assert after_source_change.json()["pipelines"][0]["last_run_source_id"] == derived_id
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{source_id}/preview").status_code == 404
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{derived_id}/preview").status_code == 200

        _client_for("transform-other-owner")
        denied = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines")
        assert denied.status_code == 404
    finally:
        if project_id:
            _client_for("transform-owner")
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        if other_project_id:
            client.delete(f"/api/v1/consolidation/projects/{other_project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_pipeline_dependencies_are_inferred_and_execute_in_topological_order() -> None:
    client = _client_for("transform-dependency-owner")
    project_id, base_id = _project_and_source(client)
    extra_ids = []
    try:
        for filename, payload, logical_name in (
            ("products.csv", b"SKU,Product\n000042,Widget\n000043,Gear\n", "Products"),
            ("suppliers.csv", b"SKU,Supplier\n000042,North\n000043,South\n", "Suppliers"),
        ):
            uploaded = client.post(
                f"/api/v1/consolidation/projects/{project_id}/sources",
                files=[("files", (filename, payload, "text/csv"))],
                data={"selections": json.dumps([{"file_index": 0, "logical_name": logical_name, "header_row": 1}])},
            )
            assert uploaded.status_code == 201, uploaded.text
            extra_ids.append(uploaded.json()["sources"][0]["source_id"])

        def create_and_run(name: str, source_id: str) -> tuple[str, str]:
            revision = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]
            created = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
                "expected_revision": revision, "name": name, "source_ids": [source_id], "operations": [],
            })
            assert created.status_code == 201, created.text
            pipeline_id = created.json()["pipeline"]["pipeline_id"]
            response = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{pipeline_id}/execute")
            assert response.status_code == 202, response.text
            status = client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{response.json()['execution_id']}")
            assert status.json()["status"] == "completed"
            return pipeline_id, status.json()["result_source_id"]

        first_pipeline, first_derived = create_and_run("Productos derivados", extra_ids[0])
        second_pipeline, second_derived = create_and_run("Proveedores derivados", extra_ids[1])
        revision = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]
        target = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": revision,
            "name": "Inventario enriquecido",
            "source_ids": [base_id, first_derived, second_derived],
            "operations": [
                {"type": "trim", "parameters": {"column": "SKU"}},
                {"type": "join", "parameters": {
                    "right_source_id": first_derived, "left_columns": ["SKU"], "right_columns": ["SKU"],
                    "how": "left", "columns": ["Product"],
                }},
                {"type": "join", "parameters": {
                    "right_source_id": second_derived, "left_columns": ["SKU"], "right_columns": ["SKU"],
                    "how": "left", "columns": ["Supplier"],
                }},
            ],
        })
        assert target.status_code == 201, target.text
        target_id = target.json()["pipeline"]["pipeline_id"]
        assert set(target.json()["pipeline"]["depends_on"]) == {first_pipeline, second_pipeline}
        execution_order = transforms.topological_pipeline_order(
            {item["pipeline_id"]: item for item in client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["pipelines"]},
            target_id,
        )
        assert set(execution_order[:-1]) == {first_pipeline, second_pipeline}
        assert execution_order[-1] == target_id

        execution = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines/{target_id}/execute")
        assert execution.status_code == 202, execution.text
        status = client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{execution.json()['execution_id']}")
        assert status.json()["status"] == "completed"
        derived_id = status.json()["result_source_id"]
        preview = client.get(f"/api/v1/consolidation/projects/{project_id}/sources/{derived_id}/preview")
        assert preview.status_code == 200
        assert preview.json()["records"][0]["Product"] == "Widget"
        assert preview.json()["records"][0]["Supplier"] == "North"
        blocked_delete = client.delete(
            f"/api/v1/consolidation/projects/{project_id}/pipelines/{first_pipeline}",
            params={"expected_revision": client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]},
        )
        assert blocked_delete.status_code == 409

        _client_for("another-transform-owner")
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/executions/{execution.json()['execution_id']}").status_code == 404
        assert client.post(f"/api/v1/consolidation/projects/{project_id}/executions/{execution.json()['execution_id']}/cancel").status_code == 404
    finally:
        _client_for("transform-dependency-owner")
        client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_execution_cooperative_cancel_and_company_concurrency_limit() -> None:
    client = _client_for("transform-cancel-owner")
    project_id, source_id = _project_and_source(client)
    try:
        revision = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]
        created = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": revision, "name": "Cancelación", "source_ids": [source_id],
            "operations": [{"type": "trim", "parameters": {"column": "SKU"}}],
        })
        pipeline_id = created.json()["pipeline"]["pipeline_id"]
        execution = executions.submit(project_id, "transform-cancel-owner", None, pipeline_id)
        with pytest.raises(projects.ConsolidationError) as active_limit:
            executions.submit(project_id, "transform-cancel-owner", None, pipeline_id)
        assert active_limit.value.status_code == 429
        _client_for("transform-other-cancel-owner")
        assert client.post(
            f"/api/v1/consolidation/projects/{project_id}/executions/{execution['execution_id']}/cancel",
        ).status_code == 404
        _client_for("transform-cancel-owner")
        requested = executions.request_cancel(project_id, "transform-cancel-owner", None, execution["execution_id"])
        assert requested["status"] == "cancellation_requested"

        def load(source_id_to_load: str) -> pd.DataFrame:
            with projects.access_source(project_id, source_id_to_load, "transform-cancel-owner", None) as (_, frame):
                return frame.copy(deep=True)

        executions.run_execution(execution["execution_id"], load)
        final = executions.get_execution(project_id, "transform-cancel-owner", None, execution["execution_id"])
        assert final["status"] == "cancelled"
        assert final["result_source_id"] is None
        assert len(client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]) == 1
    finally:
        _client_for("transform-cancel-owner")
        client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_pipeline_checks_cancellation_between_steps_without_publishing_partial_data() -> None:
    pipeline = {
        "pipeline_id": "target",
        "source_ids": ["source"],
        "depends_on": [],
        "operations": [
            {"type": "trim", "parameters": {"column": "SKU"}},
            {"type": "upper", "parameters": {"column": "SKU"}},
        ],
    }
    checks = 0
    published = []

    def should_cancel() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 3

    with pytest.raises(transforms.PipelineCancelled):
        transforms.execute_pipeline(
            "target", {"target": pipeline}, lambda _: pd.DataFrame({"SKU": [" item "]}),
            cancel_check=should_cancel,
            on_pipeline_result=lambda *_: published.append(True),
        )
    assert checks == 3
    assert published == []


def test_pipeline_graph_rejects_cycles_before_execution() -> None:
    pipelines = {
        "first": {"pipeline_id": "first", "depends_on": ["second"]},
        "second": {"pipeline_id": "second", "depends_on": ["first"]},
    }
    with pytest.raises(transforms.TransformationError, match="circular"):
        transforms.topological_pipeline_order(pipelines, "first")


def test_untracked_running_execution_is_marked_interrupted_without_auto_resume() -> None:
    client = _client_for("transform-restart-owner")
    project_id, source_id = _project_and_source(client)
    execution_id = None
    scope = None
    try:
        revision = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]
        created = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": revision, "name": "Interrumpido", "source_ids": [source_id], "operations": [],
        })
        pipeline_id = created.json()["pipeline"]["pipeline_id"]
        execution = executions.submit(project_id, "transform-restart-owner", None, pipeline_id)
        execution_id = execution["execution_id"]
        with executions._lock:
            removed_job = executions._jobs.pop(execution_id)
            scope = removed_job["scope"]
            executions._active_scopes.pop(scope, None)

        recovered = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines")
        assert recovered.status_code == 200
        saved = recovered.json()["pipelines"][0]
        assert saved["status"] == "failed"
        assert saved["last_execution"]["status"] == "failed"
        assert saved["last_execution"]["error"]["code"] == "server_restart"
        assert saved.get("last_run_source_id") is None
        assert len(client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]) == 1
    finally:
        if execution_id and scope:
            with executions._lock:
                executions._jobs.pop(execution_id, None)
                executions._active_scopes.pop(scope, None)
        _client_for("transform-restart-owner")
        client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_batch_publication_rolls_back_every_pipeline_on_persistence_failure(monkeypatch) -> None:
    client = _client_for("transform-batch-owner")
    project_id, source_id = _project_and_source(client)
    try:
        revision = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"]
        first = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": revision, "name": "Base", "source_ids": [source_id], "operations": [],
        })
        assert first.status_code == 201, first.text
        first_id = first.json()["pipeline"]["pipeline_id"]
        revision = first.json()["revision"]
        second = client.post(f"/api/v1/consolidation/projects/{project_id}/pipelines", json={
            "expected_revision": revision, "name": "Consumidor", "source_ids": [source_id],
            "depends_on": [first_id], "operations": [],
        })
        assert second.status_code == 201, second.text
        second_id = second.json()["pipeline"]["pipeline_id"]
        persisted_revision = second.json()["revision"]
        snapshots = [
            {"pipeline_id": pipeline_id, "dataframe": pd.DataFrame({"value": [value]}),
             "expected_snapshot": projects.pipeline_execution_snapshot(project_id, "transform-batch-owner", None, pipeline_id)}
            for pipeline_id, value in ((first_id, 1), (second_id, 2))
        ]

        def fail_persist(project) -> None:
            project.model_revision += 1
            raise RuntimeError("Fallo sintético de persistencia.")

        monkeypatch.setattr(projects, "_persist_mutation", fail_persist)
        with pytest.raises(RuntimeError, match="Fallo sintético"):
            projects.publish_pipeline_results(project_id, "transform-batch-owner", None, snapshots)
        assert len(client.get(f"/api/v1/consolidation/projects/{project_id}/sources").json()["sources"]) == 1
        pipelines = client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["pipelines"]
        assert client.get(f"/api/v1/consolidation/projects/{project_id}/pipelines").json()["revision"] == persisted_revision
        assert all(item.get("last_run_source_id") is None for item in pipelines)
        assert {item["status"] for item in pipelines} == {"pending"}
    finally:
        _client_for("transform-batch-owner")
        client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)