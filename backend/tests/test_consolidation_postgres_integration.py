from __future__ import annotations

import hashlib
import os
from copy import deepcopy
from decimal import Decimal
from uuid import UUID, uuid4

import pandas as pd
import pytest

import backend.config
from backend.services.arex_agent import storage as postgres_storage
from backend.services.consolidation import executions, projects, storage
from backend.services.consolidation.analytics import indicator_drafts
from backend.services.consolidation import transforms
from backend.services.consolidation.analytics.engine import run_query
from backend.services.consolidation.profiling import profile_dataframe


pytestmark = pytest.mark.skipif(
    os.getenv("AREX_CONSOLIDATION_INTEGRATION_TESTS") != "1",
    reason="La integración PostgreSQL requiere activación y usuarios de prueba autorizados.",
)


def _test_context() -> tuple[str, str, str, str]:
    if not os.getenv("AREX_AGENT_DATABASE_URL", "").strip():
        pytest.fail("AREX_AGENT_DATABASE_URL no está configurado para la integración PostgreSQL.")
    if not storage.enabled():
        pytest.fail("El almacenamiento PostgreSQL de AREX no está habilitado.")

    try:
        owner_id = str(UUID(os.environ["AREX_CONSOLIDATION_TEST_OWNER_ID"]))
        company_id = str(UUID(os.environ["AREX_CONSOLIDATION_TEST_COMPANY_ID"]))
        other_owner = str(UUID(os.environ["AREX_CONSOLIDATION_TEST_OTHER_OWNER_ID"]))
        other_company_id = str(UUID(os.environ["AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID"]))
    except (KeyError, ValueError):
        pytest.fail(
            "Configura dos cuentas con permiso de escritura, cada una en su propia empresa.",
            pytrace=False,
        )
    if company_id == other_company_id or owner_id == other_owner:
        pytest.fail("Usa dos empresas y dos cuentas distintas.", pytrace=False)
    return owner_id, company_id, other_owner, other_company_id


@pytest.mark.postgres_integration
def test_postgres_role_rls_cold_recovery_and_company_isolation() -> None:
    owner_id, company_id, other_owner, other_company_id = _test_context()
    project_id = None

    with postgres_storage.connection() as db:
        login_name = db.execute("select session_user").fetchone()[0]
        login_flags = db.execute(
            "select rolcanlogin, rolsuper, rolbypassrls from pg_roles where rolname=session_user"
        ).fetchone()
        runtime_flags = db.execute(
            "select rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
            "from pg_roles where rolname='arex_agent_runtime'"
        ).fetchone()
        assert login_flags is not None and login_flags[0] and not login_flags[1] and not login_flags[2]
        assert runtime_flags == (False, False, False, False, False)
        assert db.execute(
            "select pg_has_role(session_user, 'arex_agent_runtime', 'MEMBER')"
        ).fetchone()[0], f"El login de aplicación {login_name!r} no pertenece al rol runtime."

        rls_tables = db.execute(
            "select c.relname, c.relrowsecurity from pg_class c "
            "join pg_namespace n on n.oid=c.relnamespace "
            "where n.nspname='arex_agent' and c.relname = any(%s)",
            (["consolidation_projects", "consolidation_sources", "consolidation_relationships",
              "consolidation_indicator_drafts"],),
        ).fetchall()
        assert {name for name, enabled in rls_tables if enabled} == {
            "consolidation_projects", "consolidation_sources", "consolidation_relationships",
            "consolidation_indicator_drafts",
        }

        policies = db.execute(
            "select tablename, policyname, cmd, roles, qual, with_check from pg_policies "
            "where schemaname='arex_agent' and tablename = any(%s)",
            (["consolidation_projects", "consolidation_sources", "consolidation_relationships",
              "consolidation_indicator_drafts"],),
        ).fetchall()
        assert len(policies) == 8
        for _, policy, command, roles, using, with_check in policies:
            assert "arex_agent_runtime" in roles
            assert using and "arex_agent.scope" in using and "arex_agent.actor" in using
            if policy.endswith("_manage"):
                assert command == "ALL"
                assert with_check and "arex_agent.scope" in with_check and "arex_agent.actor" in with_check
                assert "arex_agent.access_level" in using and "arex_agent.access_level" in with_check
            else:
                assert policy.endswith("_read") and command == "SELECT"
                assert with_check is None

    def assert_runtime_context(company: str, account: str) -> None:
        expected_scope = f"company:{company}"
        with postgres_storage.transaction(account, company) as (db, scope):
            assert scope == expected_scope
            actor, active_scope, access_level = db.execute(
                "select arex_agent.actor(), arex_agent.scope(), arex_agent.access_level()"
            ).fetchone()
            assert str(actor) == account
            assert active_scope == expected_scope
            assert access_level in {"admin_empresa", "analista"}
            assert db.execute("select current_user").fetchone()[0] == "arex_agent_runtime"
            assert db.execute(
                "select has_schema_privilege(current_user, 'arex_agent', 'USAGE')"
            ).fetchone()[0]
            for table in ("consolidation_projects", "consolidation_sources", "consolidation_relationships",
                          "consolidation_indicator_drafts"):
                for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE"):
                    assert db.execute(
                        "select has_table_privilege(current_user, %s, %s)",
                        (f"arex_agent.{table}", privilege),
                    ).fetchone()[0]

    assert_runtime_context(company_id, owner_id)
    assert_runtime_context(other_company_id, other_owner)
    assert_runtime_context(company_id, owner_id)

    project = projects.create_project(owner_id, company_id, "PostgreSQL integration", "synthetic test data")
    project_id = project["project_id"]
    try:
        added = projects.add_uploaded_sources(
            project_id,
            owner_id,
            company_id,
            [
                (
                    "sales.xlsx", "Sales", "Sales",
                    pd.DataFrame({"SKU": pd.Series(["000123", "000004"], dtype="string"), "Amount": [12.5, 7.0]}),
                ),
                (
                    "catalog.xlsx", "Catalog", "Catalog",
                    pd.DataFrame({"SKU": pd.Series(["000123", "000004"], dtype="string"), "Name": ["A", "B"]}),
                ),
            ],
        )
        sales_id, catalog_id = (source["source_id"] for source in added)
        model = {
            "tables": [
                {"source_id": sales_id, "x": 380, "y": 140, "expanded": True, "classification": "fact"},
                {"source_id": catalog_id, "x": 810, "y": 140, "expanded": False, "classification": "dimension"},
            ],
            "viewport": {"x": 120, "y": 40, "zoom": 0.9},
        }
        model_revision = projects.get_model_configuration(project_id, owner_id, company_id)["revision"]
        configured = projects.update_model_configuration(
            project_id, owner_id, company_id, model, expected_revision=model_revision,
        )
        assert configured["revision"] == model_revision + 1
        relationship = {
            "relationship_id": str(uuid4()),
            "source_id": sales_id,
            "source_columns": ["SKU"],
            "target_id": catalog_id,
            "target_columns": ["SKU"],
            "cardinality": "N:1",
            "filter_direction": "single",
            "status": "confirmed",
            "created_by": "manual",
        }
        projects.store_relationships(project_id, owner_id, company_id, [relationship])
        saved = projects.persist_project(project_id, owner_id, company_id)
        assert saved["storage_mode"] == "persistent"
        assert saved["version"] == 1

        draft = indicator_drafts.create_indicator_draft(
            owner_id, company_id, project_id, name="KPIs de prueba", project_revision=7,
            items=[{"candidate_id": "candidate-rev-7", "dimension_id": "dimension-family",
                    "visualization": "table"}],
        )
        assert draft["status"] == "draft" and not draft["stale"] and draft["revision"] == 1
        reopened = indicator_drafts.list_indicator_drafts(owner_id, company_id, project_id, 7)
        assert len(reopened["items"]) == 1 and reopened["items"][0]["definition"]["items"][0]["candidate_id"] == "candidate-rev-7"
        assert not reopened["items"][0]["stale"]
        stale = indicator_drafts.list_indicator_drafts(owner_id, company_id, project_id, 8)
        assert stale["items"][0]["stale"]
        updated_draft = indicator_drafts.update_indicator_draft(
            owner_id, company_id, project_id, draft["draft_id"], expected_draft_revision=1,
            name="KPIs actualizados", project_revision=8,
            items=[{"candidate_id": "candidate-rev-8", "dimension_id": None, "visualization": "kpi"}],
        )
        assert updated_draft["revision"] == 2 and not updated_draft["stale"]
        with pytest.raises(indicator_drafts.IndicatorDraftError) as conflict:
            indicator_drafts.update_indicator_draft(
                owner_id, company_id, project_id, draft["draft_id"], expected_draft_revision=1,
                name="Conflicto", project_revision=8,
                items=[{"candidate_id": "candidate-rev-8", "dimension_id": None, "visualization": "kpi"}],
            )
        assert conflict.value.status_code == 409
        with pytest.raises(indicator_drafts.IndicatorDraftError) as isolation:
            indicator_drafts.list_indicator_drafts(other_owner, other_company_id, project_id, 8)
        assert isolation.value.status_code == 404
        indicator_drafts.delete_indicator_draft(owner_id, company_id, project_id, draft["draft_id"], 2)
        assert indicator_drafts.list_indicator_drafts(owner_id, company_id, project_id, 8)["items"] == []

        processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        pipeline_id = str(uuid4())
        configured_pipeline = projects.save_pipeline_definition(
            project_id, owner_id, company_id,
            {
                "pipeline_id": pipeline_id,
                "name": "Ventas por SKU",
                "source_ids": [sales_id],
                "depends_on": [],
                "operations": [{
                    "step_id": str(uuid4()), "name": "Agrupar ventas", "type": "group_by",
                    "parameters": {
                        "columns": ["SKU"],
                        "aggregations": [{"column": "Amount", "function": "sum", "name": "Total"}],
                    },
                    "enabled": True,
                }],
            },
            expected_revision=processing["revision"],
        )
        quality = projects.save_quality_rules(
            project_id, owner_id, company_id,
            [{
                "rule_id": str(uuid4()), "name": "SKU obligatorio", "source_id": sales_id,
                "type": "required", "columns": ["SKU"], "severity": "blocking", "active": True,
            }],
            expected_revision=configured_pipeline["revision"],
        )
        pipeline_map = {configured_pipeline["pipeline"]["pipeline_id"]: configured_pipeline["pipeline"]}

        def load_source(source_id: str) -> pd.DataFrame:
            with projects.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
                return dataframe

        derived = transforms.execute_pipeline(pipeline_id, pipeline_map, load_source)
        published = projects.publish_pipeline_result(project_id, owner_id, company_id, pipeline_id, derived)
        derived_id = published["source"]["source_id"]
        assert published["revision"] == quality["revision"] + 1

        consumer_id = str(uuid4())
        consumer = projects.save_pipeline_definition(
            project_id, owner_id, company_id,
            {
                "pipeline_id": consumer_id,
                "name": "Catálogo con ventas",
                "source_ids": [catalog_id, derived_id],
                "depends_on": [],
                "operations": [{
                    "step_id": str(uuid4()), "name": "Incorporar ventas", "type": "join",
                    "parameters": {
                        "right_source_id": derived_id, "left_columns": ["SKU"],
                        "right_columns": ["SKU"], "how": "left", "columns": ["Total"],
                    },
                    "enabled": True,
                }],
            },
            expected_revision=published["revision"],
        )
        assert consumer["pipeline"]["depends_on"] == [pipeline_id]
        processing_after_child = projects.get_processing_configuration(project_id, owner_id, company_id)
        pipeline_map = {item["pipeline_id"]: item for item in processing_after_child["pipelines"]}
        consumer_result = transforms.execute_pipeline(consumer_id, pipeline_map, load_source)
        consumer_published = projects.publish_pipeline_result(
            project_id, owner_id, company_id, consumer_id, consumer_result,
        )
        consumer_derived_id = consumer_published["source"]["source_id"]

        # A cache-cold load exercises the same PostgreSQL recovery path used after a process restart.
        with projects._lock:
            projects._projects.pop(project_id, None)
        recovered = projects.get_project(project_id, owner_id, company_id)
        assert recovered["storage_mode"] == "persistent"
        assert recovered["version"] == consumer_published["revision"]
        recovered_model = projects.get_model_configuration(project_id, owner_id, company_id)
        assert recovered_model["revision"] == consumer_published["revision"]
        assert recovered_model["model"] == model
        recovered_sources = projects.list_project_sources(project_id, owner_id, company_id)
        assert len(recovered_sources) == 4
        assert next(source for source in recovered_sources if source["source_id"] == derived_id)["source_kind"] == "derived"
        assert next(source for source in recovered_sources if source["source_id"] == consumer_derived_id)["source_kind"] == "derived"
        recovered_processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        assert recovered_processing["revision"] == consumer_published["revision"]
        assert recovered_processing["pipelines"][0]["last_run_source_id"] == derived_id
        assert recovered_processing["pipelines"][0]["status"] == "completed"
        recovered_consumer = next(item for item in recovered_processing["pipelines"] if item["pipeline_id"] == consumer_id)
        assert recovered_consumer["depends_on"] == [pipeline_id]
        assert recovered_consumer["last_run_source_id"] == consumer_derived_id
        assert recovered_consumer["status"] == "completed"
        assert recovered_processing["quality_rules"] == quality["quality_rules"]
        with projects.access_source(project_id, derived_id, owner_id, company_id) as (_, dataframe):
            assert dataframe["SKU"].tolist() == ["000123", "000004"]
            assert dataframe["Total"].tolist() == [12.5, 7.0]
        with projects.access_source(project_id, consumer_derived_id, owner_id, company_id) as (_, dataframe):
            assert dataframe["Name"].tolist() == ["A", "B"]
            assert dataframe["Total"].tolist() == [12.5, 7.0]
        with projects.access_source(project_id, sales_id, owner_id, company_id) as (_, dataframe):
            assert dataframe["SKU"].tolist() == ["000123", "000004"]
            profile = profile_dataframe(dataframe)
            assert profile["row_count"] == 2
            assert profile["columns"][0]["unique_values"] == 2
        recovered_relationships = projects.list_project_relationships(project_id, owner_id, company_id)
        assert recovered_relationships == [relationship]

        assert storage.load_project(project_id, other_owner, other_company_id) is None
        assert project_id not in {
            item["project_id"] for item in projects.list_projects(other_owner, other_company_id)
        }
    finally:
        if project_id:
            with projects._lock:
                projects._projects.pop(project_id, None)
            persisted = storage.load_project(project_id, owner_id, company_id)
            if persisted is not None:
                storage.delete_project(project_id, owner_id, company_id, persisted["revision"])

    with postgres_storage.connection() as db:
        actor, scope, current_user = db.execute(
            "select current_setting('arex.actor', true), current_setting('arex.scope', true), current_user"
        ).fetchone()
        assert actor in (None, "")
        assert scope in (None, "")
        assert current_user == login_name


@pytest.mark.postgres_integration
def test_postgres_phase41_pipeline_graph_atomicity_and_snapshot_integrity(monkeypatch) -> None:
    owner_id, company_id, other_owner, other_company_id = _test_context()
    project_id = None
    execution_ids: list[str] = []
    source_ids: dict[str, str] = {}
    frames = {
        "Productos": pd.DataFrame({
            "SKU": pd.Series(["000001", "000002"], dtype="string"),
            "Producto": pd.Series(["Fijación — Tornillo 🔩", "Filtro"], dtype="string"),
            "UnitCost": pd.Series([2.0, 3.0], dtype="float64"),
            "DecimalCost": pd.Series(["2.0000", "3.0000"], dtype="string"),
            "Active": pd.Series([True, pd.NA], dtype="boolean"),
            "Family": pd.Series(["Ferretería", pd.NA], dtype="string"),
            "SupplierID": pd.Series(["S1", "S2"], dtype="string"),
        }),
        "Inventario": pd.DataFrame({
            "SKU": pd.Series(["000001", "000001", "000002"], dtype="string"),
            "Period": pd.Series(["2026-01", "2026-02", "2026-01"], dtype="string"),
            "Stock": pd.Series([4, 5, 3], dtype="int64"),
        }),
        "Ventas": pd.DataFrame({
            "SKU": pd.Series([" 000001 ", "000001", "000001", "000002"], dtype="string"),
            "Period": pd.Series(["2026-01", "2026-01", "2026-02", "2026-01"], dtype="string"),
            "Qty": pd.Series([2, 3, 1, 4], dtype="Int64"),
            "Amount": pd.Series([10.0, 15.0, 5.0, 20.0], dtype="float64"),
        }),
        "Compras": pd.DataFrame({
            "SKU": pd.Series(["000001", "000001", "000001", "000002"], dtype="string"),
            "Period": pd.Series(["2026-01", "2026-01", "2026-02", "2026-01"], dtype="string"),
            "Qty": pd.Series([2, 3, 1, 4], dtype="Int64"),
        }),
        "Proveedores": pd.DataFrame({
            "SupplierID": pd.Series(["S1", "S2"], dtype="string"),
            "SupplierName": pd.Series(["Parts 東京", "Suministros"], dtype="string"),
        }),
        "Calendario": pd.DataFrame({
            "Period": pd.Series(["2026-01", "2026-02"], dtype="string"),
            "Date": pd.to_datetime(["2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"], utc=True),
            "IsWorkingDay": pd.Series([True, False], dtype="bool"),
        }),
    }
    original_fingerprints = {name: storage.semantic_fingerprint(frame) for name, frame in frames.items()}

    def step(step_type: str, parameters: dict) -> dict:
        return {
            "step_id": str(uuid4()), "name": step_type, "type": step_type,
            "parameters": parameters, "enabled": True,
        }

    try:
        project = projects.create_project(owner_id, company_id, "Fase 4.1 E2E local", "Synthetic certification only")
        project_id = project["project_id"]
        uploaded = projects.add_uploaded_sources(
            project_id, owner_id, company_id,
            [(f"{name}.csv", None, name, frame.copy(deep=True)) for name, frame in frames.items()],
        )
        source_ids = {name: source["source_id"] for name, source in zip(frames, uploaded)}

        model = {
            "tables": [
                {
                    "source_id": source_ids[name], "x": index * 240, "y": 80,
                    "expanded": index != 2, "classification": "fact" if name in {"Inventario", "Ventas", "Compras"} else "dimension",
                }
                for index, name in enumerate(frames)
            ],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        }
        model_revision = projects.get_model_configuration(project_id, owner_id, company_id)["revision"]
        projects.update_model_configuration(project_id, owner_id, company_id, model, expected_revision=model_revision)
        relationships = [
            {
                "relationship_id": str(uuid4()), "source_id": source_ids[source], "source_columns": [source_column],
                "target_id": source_ids[target], "target_columns": [target_column], "cardinality": "N:1",
                "filter_direction": "single", "status": "confirmed", "created_by": "manual",
            }
            for source, source_column, target, target_column in (
                ("Inventario", "SKU", "Productos", "SKU"),
                ("Ventas", "SKU", "Productos", "SKU"),
                ("Compras", "SKU", "Productos", "SKU"),
                ("Productos", "SupplierID", "Proveedores", "SupplierID"),
                ("Ventas", "Period", "Calendario", "Period"),
            )
        ]
        projects.store_relationships(project_id, owner_id, company_id, relationships)
        assert projects.persist_project(project_id, owner_id, company_id)["storage_mode"] == "persistent"

        processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        quality = projects.save_quality_rules(
            project_id, owner_id, company_id,
            [
                {"rule_id": str(uuid4()), "name": "SKU obligatorio", "source_id": source_ids["Inventario"],
                 "type": "required", "columns": ["SKU"], "severity": "blocking", "active": True},
                {"rule_id": str(uuid4()), "name": "Stock no negativo", "source_id": source_ids["Inventario"],
                 "type": "range", "columns": ["Stock"], "minimum": 0, "severity": "warning", "active": True},
            ],
            expected_revision=processing["revision"],
        )
        quality_result = transforms.analyze_quality(
            frames["Inventario"], quality["quality_rules"], lambda source_id: frames["Inventario"],
        )
        assert quality_result["rules_passed"] == 2

        def save_pipeline(pipeline: dict) -> dict:
            current = projects.get_processing_configuration(project_id, owner_id, company_id)
            return projects.save_pipeline_definition(
                project_id, owner_id, company_id, pipeline, expected_revision=current["revision"],
            )

        sales_pipeline_id, purchases_pipeline_id = str(uuid4()), str(uuid4())
        sales_pipeline = {
            "pipeline_id": sales_pipeline_id, "name": "Ventas por producto y período",
            "source_ids": [source_ids["Ventas"]], "depends_on": [],
            "operations": [
                step("trim", {"column": "SKU"}),
                step("group_by", {"columns": ["SKU", "Period"], "aggregations": [
                    {"column": "Qty", "function": "sum", "name": "SoldQty"},
                    {"column": "Amount", "function": "sum", "name": "SalesAmount"},
                ]}),
            ],
        }
        purchases_pipeline = {
            "pipeline_id": purchases_pipeline_id, "name": "Compras por producto y período",
            "source_ids": [source_ids["Compras"]], "depends_on": [],
            "operations": [
                step("trim", {"column": "SKU"}),
                step("group_by", {"columns": ["SKU", "Period"], "aggregations": [
                    {"column": "Qty", "function": "sum", "name": "BoughtQty"},
                ]}),
            ],
        }
        save_pipeline(sales_pipeline)
        save_pipeline(purchases_pipeline)

        def load_source(source_id: str) -> pd.DataFrame:
            with projects.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
                return dataframe.copy(deep=True)

        def run_pipeline(pipeline_id: str) -> dict:
            submitted = executions.submit(project_id, owner_id, company_id, pipeline_id)
            execution_ids.append(submitted["execution_id"])
            executions.run_execution(submitted["execution_id"], load_source)
            return executions.get_execution(project_id, owner_id, company_id, submitted["execution_id"])

        sales_run = run_pipeline(sales_pipeline_id)
        purchases_run = run_pipeline(purchases_pipeline_id)
        assert sales_run["status"] == purchases_run["status"] == "completed"
        sales_derived_id, purchases_derived_id = sales_run["result_source_id"], purchases_run["result_source_id"]

        target_pipeline_id = str(uuid4())
        target_operations = [
            step("join", {"right_source_id": source_ids["Productos"], "left_columns": ["SKU"], "right_columns": ["SKU"],
                          "how": "left", "columns": ["Producto", "UnitCost", "DecimalCost", "Active", "Family", "SupplierID"]}),
            step("join", {"right_source_id": sales_derived_id, "left_columns": ["SKU", "Period"], "right_columns": ["SKU", "Period"],
                          "how": "left", "columns": ["SoldQty", "SalesAmount"]}),
            step("join", {"right_source_id": purchases_derived_id, "left_columns": ["SKU", "Period"], "right_columns": ["SKU", "Period"],
                          "how": "left", "columns": ["BoughtQty"]}),
            step("join", {"right_source_id": source_ids["Proveedores"], "left_columns": ["SupplierID"], "right_columns": ["SupplierID"],
                          "how": "left", "columns": ["SupplierName"]}),
            step("join", {"right_source_id": source_ids["Calendario"], "left_columns": ["Period"], "right_columns": ["Period"],
                          "how": "left", "columns": ["Date", "IsWorkingDay"]}),
            step("calculated_column", {"new_name": "InventoryValue", "expression": "Stock * UnitCost"}),
        ]
        target_pipeline = {
            "pipeline_id": target_pipeline_id, "name": "Inventario consolidado",
            "source_ids": [source_ids["Inventario"], source_ids["Productos"], sales_derived_id,
                           purchases_derived_id, source_ids["Proveedores"], source_ids["Calendario"]],
            "depends_on": [], "operations": target_operations,
        }
        target_saved = save_pipeline(target_pipeline)
        assert set(target_saved["pipeline"]["depends_on"]) == {sales_pipeline_id, purchases_pipeline_id}

        # Re-ejecuta el grafo completo en orden topológico y materializa sus tres salidas en un lote.
        for pipeline_id, new_name in (
            (sales_pipeline_id, "Ventas normalizadas v2"),
            (purchases_pipeline_id, "Compras normalizadas v2"),
        ):
            current = projects.get_processing_configuration(project_id, owner_id, company_id)
            definition = deepcopy(next(item for item in current["pipelines"] if item["pipeline_id"] == pipeline_id))
            definition["name"] = new_name
            save_pipeline(definition)
        graph_run = run_pipeline(target_pipeline_id)
        assert graph_run["status"] == "completed", graph_run["error"]
        derived_report_id = graph_run["result_source_id"]

        with projects.access_source(project_id, derived_report_id, owner_id, company_id) as (_, report):
            assert len(report) == 3
            assert report.set_index(["SKU", "Period"])["SoldQty"].to_dict() == {
                ("000001", "2026-01"): 5, ("000001", "2026-02"): 1, ("000002", "2026-01"): 4,
            }
            assert report.set_index(["SKU", "Period"])["BoughtQty"].to_dict() == {
                ("000001", "2026-01"): 5, ("000001", "2026-02"): 1, ("000002", "2026-01"): 4,
            }
            assert report.set_index(["SKU", "Period"])["InventoryValue"].to_dict() == {
                ("000001", "2026-01"): 8.0, ("000001", "2026-02"): 10.0, ("000002", "2026-01"): 9.0,
            }
            assert "Fijación — Tornillo 🔩" in report["Producto"].tolist()
            assert "Parts 東京" in report["SupplierName"].tolist()
            assert report["DecimalCost"].iloc[0] == "2.0000"
            assert pd.isna(report.loc[report["SKU"] == "000002", "Active"].iloc[0])
            assert report["Date"].dtype == pd.DatetimeTZDtype(tz="UTC", unit="ns")
            assert str(report["SKU"].dtype) == "string"
            report_columns = list(report.columns)
            assert len(report_columns) == 16
            assert len(report_columns) == len(set(report_columns))

        # Exercise exact financial Decimal preservation in a real persisted Parquet result.
        precision_pipeline_id = str(uuid4())
        save_pipeline({
            "pipeline_id": precision_pipeline_id, "name": "Precisión financiera Parquet",
            "source_ids": [source_ids["Productos"]], "depends_on": [], "operations": [],
        })
        precision_frame = pd.DataFrame({
            "SKU": pd.Series(["000001", "000002"], dtype="string"),
            "Amount": pd.Series([Decimal("1234567890123456.7890"), Decimal("0.1000")], dtype=object),
        })
        precision_publication = projects.publish_pipeline_results(
            project_id, owner_id, company_id,
            [{"pipeline_id": precision_pipeline_id, "dataframe": precision_frame}],
        )
        precision_derived_id = precision_publication[precision_pipeline_id]["source"]["source_id"]

        def persisted_state() -> dict:
            return storage.load_project(project_id, owner_id, company_id)

        def artifact_hashes(snapshot: dict) -> dict[str, str]:
            return {item["source_id"]: item["metadata"]["artifact_sha256"] for item in snapshot["sources"]}

        baseline = persisted_state()
        assert baseline is not None
        baseline_hashes = artifact_hashes(baseline)
        baseline_ids = set(baseline_hashes)
        assert len(baseline_ids) == 10
        by_source_id = {item["source_id"]: item for item in baseline["sources"]}
        assert list(by_source_id[derived_report_id]["dataframe"].columns) == report_columns
        for name, source_id in source_ids.items():
            assert by_source_id[source_id]["metadata"]["semantic_sha256"] == original_fingerprints[name]
            assert storage.semantic_fingerprint(by_source_id[source_id]["dataframe"]) == original_fingerprints[name]
        pd.testing.assert_frame_equal(by_source_id[precision_derived_id]["dataframe"], precision_frame)

        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                "select source_id::text, metadata, artifact from arex_agent.consolidation_sources where project_id=%s",
                (project_id,),
            ).fetchall()
        assert len(rows) == len(baseline_ids)
        for source_id, metadata, artifact in rows:
            payload = bytes(artifact)
            assert hashlib.sha256(payload).hexdigest() == metadata["artifact_sha256"]
            restored = by_source_id[source_id]["dataframe"]
            assert storage.semantic_fingerprint(restored) == metadata["semantic_sha256"]
            if source_id in {sales_derived_id, purchases_derived_id, derived_report_id, precision_derived_id}:
                assert metadata["artifact_format"] == "parquet"
            with pytest.raises(storage.ConsolidationStorageError, match="hash"):
                storage.restore_snapshot(payload + b"synthetic-corruption", metadata)

        # A serialization error after an earlier staged output must roll back the PostgreSQL transaction.
        sales_item = by_source_id[sales_derived_id]
        with pytest.raises(projects.ConsolidationError):
            projects.publish_pipeline_results(
                project_id, owner_id, company_id,
                [
                    {"pipeline_id": sales_pipeline_id, "dataframe": sales_item["dataframe"].copy(deep=True)},
                    {"pipeline_id": target_pipeline_id, "dataframe": pd.DataFrame({"Unsupported": [object()]})},
                ],
            )
        after_atomic_failure = persisted_state()
        assert after_atomic_failure is not None
        assert after_atomic_failure["revision"] == baseline["revision"]
        assert artifact_hashes(after_atomic_failure) == baseline_hashes

        # Force upstream recomputation, then fail the dependent pipeline before publication.
        processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        sales_definition = deepcopy(next(item for item in processing["pipelines"] if item["pipeline_id"] == sales_pipeline_id))
        sales_definition["name"] = "Ventas normalizadas v3"
        save_pipeline(sales_definition)
        processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        target_definition = deepcopy(next(item for item in processing["pipelines"] if item["pipeline_id"] == target_pipeline_id))
        invalid_operations = deepcopy(target_definition["operations"])
        invalid_operations.append(step("trim", {"column": "MISSING_SYNTHETIC_COLUMN"}))
        target_definition["operations"] = invalid_operations
        save_pipeline(target_definition)
        failed_execution = run_pipeline(target_pipeline_id)
        assert failed_execution["status"] == "failed"
        assert failed_execution["error"]["code"] == "execution_failed"
        after_failed_graph = persisted_state()
        assert after_failed_graph is not None
        assert artifact_hashes(after_failed_graph) == baseline_hashes
        failed_pipelines = {item["pipeline_id"]: item for item in after_failed_graph["metadata"]["pipelines"]}
        assert failed_pipelines[sales_pipeline_id]["status"] == "failed"
        assert failed_pipelines[target_pipeline_id]["status"] == "failed"
        assert failed_pipelines[target_pipeline_id]["last_run_source_id"] == derived_report_id

        # Request cancellation from the real coordinator after a completed transform step.
        processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        target_definition = deepcopy(next(item for item in processing["pipelines"] if item["pipeline_id"] == target_pipeline_id))
        target_definition["operations"] = target_operations
        save_pipeline(target_definition)
        submitted = executions.submit(project_id, owner_id, company_id, target_pipeline_id)
        execution_ids.append(submitted["execution_id"])
        original_execute = transforms.execute_pipeline
        cancel_requested = False

        def execute_with_step_cancellation(*args, **kwargs):
            nonlocal cancel_requested
            callback = kwargs.get("progress_callback")

            def progress(*progress_args):
                nonlocal cancel_requested
                if callback:
                    callback(*progress_args)
                if progress_args[-1] is True and not cancel_requested:
                    cancel_requested = True
                    executions.request_cancel(
                        project_id, owner_id, company_id, submitted["execution_id"],
                    )

            kwargs["progress_callback"] = progress
            return original_execute(*args, **kwargs)

        monkeypatch.setattr(transforms, "execute_pipeline", execute_with_step_cancellation)
        executions.run_execution(submitted["execution_id"], load_source)
        monkeypatch.setattr(transforms, "execute_pipeline", original_execute)
        cancelled = executions.get_execution(project_id, owner_id, company_id, submitted["execution_id"])
        assert cancel_requested
        assert cancelled["status"] == "cancelled"
        after_cancel = persisted_state()
        assert after_cancel is not None
        assert artifact_hashes(after_cancel) == baseline_hashes
        cancelled_pipelines = {item["pipeline_id"]: item for item in after_cancel["metadata"]["pipelines"]}
        assert cancelled_pipelines[target_pipeline_id]["last_execution"]["status"] == "cancelled"
        assert cancelled_pipelines[target_pipeline_id]["last_run_source_id"] == derived_report_id

        with projects._lock:
            projects._projects.pop(project_id, None)
        cold = projects.get_project(project_id, owner_id, company_id)
        assert cold["storage_mode"] == "persistent"
        assert cold["version"] == after_cancel["revision"]
        assert projects.get_model_configuration(project_id, owner_id, company_id)["model"] == model
        cold_processing = projects.get_processing_configuration(project_id, owner_id, company_id)
        assert cold_processing["quality_rules"] == quality["quality_rules"]
        assert {item["pipeline_id"]: item["depends_on"] for item in cold_processing["pipelines"]}[target_pipeline_id] == [
            sales_pipeline_id, purchases_pipeline_id,
        ] or set({item["pipeline_id"]: item["depends_on"] for item in cold_processing["pipelines"]}[target_pipeline_id]) == {
            sales_pipeline_id, purchases_pipeline_id,
        }
        assert projects.list_project_relationships(project_id, owner_id, company_id) == relationships
        with postgres_storage.transaction(other_owner, other_company_id) as (db, _):
            assert db.execute(
                "select count(*) from arex_agent.consolidation_projects where id=%s", (project_id,),
            ).fetchone()[0] == 0
            assert db.execute(
                "select count(*) from arex_agent.consolidation_sources where project_id=%s", (project_id,),
            ).fetchone()[0] == 0
        assert storage.load_project(project_id, other_owner, other_company_id) is None
    finally:
        with executions._lock:
            for execution_id in execution_ids:
                job = executions._jobs.pop(execution_id, None)
                if job and job["state"]["status"] in {"pending", "running", "cancellation_requested"}:
                    scope = job["scope"]
                    remaining = executions._active_scopes.get(scope, 1) - 1
                    if remaining > 0:
                        executions._active_scopes[scope] = remaining
                    else:
                        executions._active_scopes.pop(scope, None)
        if project_id:
            with projects._lock:
                projects._projects.pop(project_id, None)
            persisted = storage.load_project(project_id, owner_id, company_id)
            if persisted is not None:
                storage.delete_project(project_id, owner_id, company_id, persisted["revision"])


@pytest.mark.postgres_integration
def test_postgres_semantic_catalog_revision_and_cold_recovery() -> None:
    owner_id, company_id, other_owner, other_company_id = _test_context()
    project_id = None
    try:
        project = projects.create_project(owner_id, company_id, "Fase 5 catálogo analítico", "Persistencia sintética del catálogo")
        project_id = project["project_id"]
        source = projects.add_uploaded_sources(
            project_id, owner_id, company_id,
            [("sales.csv", None, "Ventas", pd.DataFrame({
                "SKU": ["0001", "0002"], "Amount": [Decimal("12.3400"), Decimal("5.6600")],
                "SnapshotDate": pd.to_datetime(["2024-01-31", "2024-01-30"]), "Stock": [4, 3],
            }))],
        )[0]
        assert projects.persist_project(project_id, owner_id, company_id)["storage_mode"] == "persistent"

        current = projects.get_semantic_catalog(project_id, owner_id, company_id)
        catalog = current["catalog"]
        catalog["tables"] = [{
            "source_id": source["source_id"], "name": "Ventas", "classification": "fact", "grain": "Una fila por línea de venta",
        }]
        catalog["dimensions"] = [{
            "dimension_id": "phase5-sku", "name": "Producto", "source_id": source["source_id"],
            "column": "SKU", "key_column": "SKU", "data_type": "string",
        }, {
            "dimension_id": "phase5-snapshot-date", "name": "Fecha de snapshot", "source_id": source["source_id"],
            "column": "SnapshotDate", "data_type": "date",
        }]
        catalog["measures"] = [{
            "measure_id": "phase5-sales", "name": "Ventas netas", "source_id": source["source_id"],
            "expression": "SUM(Amount)", "aggregation_type": "additive", "unit": "USD", "currency": "USD",
            "result_type": "decimal", "format": "currency", "decimals": 4, "null_policy": "ignore", "active": True,
        }, {
            "measure_id": "phase5-stock", "name": "Inventario al cierre", "source_id": source["source_id"],
            "expression": "SUM(Stock)", "aggregation_type": "semi_additive", "unit": "unidades", "currency": "",
            "result_type": "number", "format": "number", "decimals": 0, "null_policy": "ignore", "active": True,
            "semi_additive": {"temporal_dimension_id": "phase5-snapshot-date", "entity_dimension_ids": ["phase5-sku"],
                              "policy": "closing_balance", "snapshot_scope": "until_cutoff", "additive_dimension_ids": ["phase5-sku"],
                              "missing_date_policy": "exclude", "missing_entity_policy": "error", "carry_forward": False},
        }]
        catalog["hierarchies"] = []
        catalog["calendar"] = None
        catalog["saved_queries"] = [{
            "query_id": "phase5-saved-query", "name": "Ventas por producto",
            "query": {"fact_source_id": source["source_id"], "dimension_ids": ["phase5-sku"],
                      "measure_ids": ["phase5-sales"], "filters": [], "offset": 0, "limit": 100},
        }]
        saved = projects.save_semantic_catalog(project_id, owner_id, company_id, catalog, current["revision"])
        assert saved["revision"] > current["revision"]

        query = {"fact_source_id": source["source_id"], "dimension_ids": ["phase5-sku"], "measure_ids": ["phase5-stock"],
                 "filters": [], "time_context": {"dimension_id": "phase5-snapshot-date", "operation": "mtd", "as_of": "2024-01-31"},
                 "offset": 0, "limit": 100}

        def load_source(source_id: str) -> pd.DataFrame:
            with projects.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
                return dataframe.copy(deep=True)

        source_descriptor = [{"source_id": source["source_id"], "logical_name": "Ventas", "columns": ["SKU", "Amount", "SnapshotDate", "Stock"], "rows": 2}]
        first_result = run_query(
            catalog=saved["catalog"], relationships=[], sources=source_descriptor, request=query,
            source_loader=load_source, owner_id=owner_id, company_id=company_id, project_id=project_id,
            revision=saved["revision"], use_cache=False,
        )
        assert first_result["totals"]["Inventario al cierre"] == 7

        with projects._lock:
            projects._projects.pop(project_id, None)
        recovered = projects.get_semantic_catalog(project_id, owner_id, company_id)
        assert recovered["revision"] == saved["revision"]
        assert recovered["catalog"]["measures"] == saved["catalog"]["measures"]
        assert recovered["catalog"]["dimensions"] == saved["catalog"]["dimensions"]
        assert recovered["catalog"]["saved_queries"] == saved["catalog"]["saved_queries"]
        recovered_result = run_query(
            catalog=recovered["catalog"], relationships=[], sources=source_descriptor, request=query,
            source_loader=load_source, owner_id=owner_id, company_id=company_id, project_id=project_id,
            revision=recovered["revision"], use_cache=False,
        )
        assert recovered_result["records"] == first_result["records"]
        assert recovered_result["totals"] == first_result["totals"]
        assert storage.load_project(project_id, other_owner, other_company_id) is None
    finally:
        if project_id:
            with projects._lock:
                projects._projects.pop(project_id, None)
            persisted = storage.load_project(project_id, owner_id, company_id)
            if persisted is not None:
                storage.delete_project(project_id, owner_id, company_id, persisted["revision"])