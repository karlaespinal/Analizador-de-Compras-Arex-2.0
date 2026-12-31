"""Pruebas aisladas de la preparación asistida. Ninguna conexión externa."""
from uuid import uuid4

import pandas as pd
import pytest

from backend.api.routes import arex
from backend.services.arex_agent import policy
from backend.services.consolidation import projects, transforms
from backend.services.consolidation.analytics.engine import AnalyticsQueryError, _unique_path
from backend.services.consolidation.relationships import validate_key_relationship
from backend.services.consolidation.storage import semantic_fingerprint
from backend.services.projected_settings import ProjectedSettingsError
from backend.tests.test_arex_project_preview import project_browser, qa, read, send, setup_project, sample


def composite():
    fact = pd.DataFrame({
        "Venta_ID": [1, 2, 3, 4], "Articulo_ID": [" 0001 ", "0001", "0001", "0002"],
        "Almacen_ID": ["N", "N", "S", "N"], "Venta_Neta": [10.25, -2, 15, 19.75],
        "Moneda": ["USD", "USD", "DOP", "DOP"],
    })
    master = pd.DataFrame({"SKU": ["0001", "0001", "0002"], "Bodega": ["N", "S", "N"],
                           "Familia": ["Accesorios", "Filtros", "Aceites"]})
    return fact, master


def preview(client, ref, company=None):
    return read(send(client, ref, "Preparar modelo de ventas", company=company))


def approve(client, plan, company=None, **changes):
    body = dict(project=plan["context"], plan_id=plan["plan_id"], approve_copy=True, company_id=company)
    body.update(changes)
    return client.post("/api/v1/arex/project-drafts", json=body,
                       headers={"X-AREX-Company": company} if company else {})


@pytest.mark.parametrize("compound", [True, False])
def test_approved_draft_is_reproducible_editable_and_detached(qa, compound):
    user, client = qa
    owner = user["id"]
    data = composite() if compound else sample()
    old = [semantic_fingerprint(df) for df in data]
    ref = setup_project(owner, None, *data)
    origin = ref["project_id"]
    inputs = projects.get_model_registry_project_snapshot(origin, owner, None)
    plan = preview(client, ref)["draft"]
    assert plan and plan == preview(client, ref)["draft"]
    assert len(projects._projects) == 1
    assert plan["totals"] == ({"USD": "8.25", "DOP": "34.75"} if compound else {"DOP": "8227200.00"})
    assert len(plan["relationships"]) == 1
    edge = plan["relationships"][0]
    assert edge["source_columns"] == (["Articulo_ID", "Almacen_ID"] if compound else ["Articulo_ID"])
    assert edge["status"] == "proposed" and not edge["sample_matches"]
    response = approve(client, plan)
    assert response.status_code == 200, response.text
    copy_id = response.json()["project_id"]
    assert origin != copy_id and response.json()["storage_mode"] == "temporary"
    assert approve(client, plan).json()["project_id"] == copy_id
    assert len(projects._projects) == 2
    prefix = f"/api/v1/consolidation/projects/{copy_id}"
    model = client.get(prefix + "/model").json()
    tables = model["model"]["tables"]
    assert [t["classification"] for t in tables] == ["fact", "dimension"]
    ids = [t["source_id"] for t in tables]
    assert set(ids).isdisjoint(ref["source_ids"])
    diagnostic = client.post(prefix + "/model/validate").json()["counts"]
    assert diagnostic["error"] == 0 and diagnostic["confirmed_relationships"] == 1
    assert client.get(prefix + "/relationships").json()["relationships"][0]["status"] == "confirmed"
    rules = client.get(prefix + "/quality/rules").json()["rules"]
    assert len(rules) == len(plan["quality_rules"])
    for sid in ids:
        result = client.post(prefix + "/quality/run", json={"source_id": sid})
        assert result.status_code == 200, result.text
        assert result.json()["rules_failed"] == 0
    draft = projects._projects[copy_id]
    copies = [item.dataframe for item in draft.sources.values()]
    assert [semantic_fingerprint(frame) for frame in copies] == [item["output_sha256"] for item in plan["tables"]]
    if compound:
        assert copies[0].iloc[0]["Articulo_ID"] == "0001"
        assert plan["tables"][0]["trimmed"] == {"Articulo_ID": 1}
        assert client.get(prefix + "/pipelines").json()["pipelines"][0]["operations"][0]["type"] == "trim"
        # Mismos valores sueltos, combinación ausente. El control debe verificar la tupla.
        wrong = copies[0].copy()
        wrong.loc[3, "Almacen_ID"] = "S"
        referential = [r for r in rules if r["type"] == "exists_in_table"]
        assert transforms.analyze_quality(wrong, referential, lambda _: copies[1])["rule_violations"] == 1
        duplicate = pd.concat([copies[1], copies[1].iloc[[0]]], ignore_index=True)
        unique = [r for r in rules if r["type"] == "unique" and r["source_id"] == ids[1]]
        assert transforms.analyze_quality(duplicate, unique, lambda _: None)["rule_violations"] == 2
    tables[0]["x"] = 420
    assert client.put(prefix + "/model", json={**model["model"], "expected_revision": model["revision"]}).status_code == 200
    assert client.get(prefix + "/model").json()["model"]["tables"][0]["x"] == 420
    copies[0].iloc[0, 0] = 777
    assert [semantic_fingerprint(frame) for frame in data] == old
    assert projects.get_model_registry_project_snapshot(origin, owner, None) == inputs


@pytest.mark.parametrize("case", ["N:N", "orphan", "null", "ambiguous", "line", "conflicting", "types", "one", "quota"])
def test_unsafe_inputs_leave_no_copy(qa, case, monkeypatch):
    user, client = qa
    sales, master = composite()
    if case == "N:N":
        master = pd.concat([master, master.iloc[[0]]], ignore_index=True)
    if case == "orphan":
        sales.loc[3, "Almacen_ID"] = "S"
    if case == "null":
        master.loc[0, "SKU"] = None
    if case == "ambiguous":
        master["Articulo_ID"] = master["SKU"]
    if case == "line":
        sales.loc[2, "Venta_ID"] = 1
    if case == "types":
        master["SKU"] = [1, 1, 2]
    if case == "one":
        sales = sales.drop(index=0)
    if case == "quota":
        monkeypatch.setattr(transforms, "MAX_PIPELINE_GRAPH_MEMORY_BYTES", 10)
    ref = setup_project(user["id"], None, sales, master)
    if case == "conflicting":
        projects._projects[ref["project_id"]].relationships["r"] = dict(
            source_id=ref["source_ids"][0], target_id=ref["source_ids"][1], status="rejected", filter_direction="single")
    data = preview(client, ref)
    assert data["status"] in {"blocked", "clarification"} and data["draft"] is None
    if case == "N:N":
        assert "N:N" in data["summary"]
    assert len(projects._projects) == 1


def test_action_requires_approval_current_version_capabilities_and_memory(qa, monkeypatch):
    user, client = qa
    ref = setup_project(user["id"], None)
    plan = preview(client, ref)["draft"]
    assert approve(client, plan, approve_copy=False).status_code == 422
    assert approve(client, plan, relationships=[]).status_code == 422
    assert approve(client, plan, plan_id="0"*64).status_code == 409
    with monkeypatch.context() as patch:
        patch.setattr(policy, "settings", lambda *_: policy.Capabilities(add=False))
        assert approve(client, plan).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(projects, "MAX_TOTAL_MEMORY_BYTES", 1)
        assert approve(client, plan).status_code == 413
    source = projects._projects[ref["project_id"]]
    source.sources[ref["source_ids"][0]].dataframe.loc[0, "Cliente"] = "Cambio en la entrada"
    assert approve(client, plan).status_code == 409
    source.model_revision += 1
    assert approve(client, plan).status_code == 409
    assert len(projects._projects) == 1


def test_company_owner_and_revocation_on_approval(qa, monkeypatch):
    user, client = qa
    company = str(uuid4())
    monkeypatch.setattr(arex, "verify_projected_company", lambda *_: None)
    ref = setup_project(user["id"], company)
    plan = preview(client, ref, company)["draft"]
    calls = []

    def write_check(actor, scope):
        calls.append(scope)
        if len(calls) == 2:
            raise ProjectedSettingsError("Permiso revocado", 403)

    monkeypatch.setattr(arex, "verify_projected_company_write", write_check)
    assert approve(client, plan, company).status_code == 403
    assert calls == [company, company]
    assert approve(client, plan, str(uuid4())).status_code == 404
    user["id"] = str(uuid4())
    assert approve(client, plan, company).status_code == 404
    assert len(projects._projects) == 1


def test_direction_single_one_to_one_and_repetitions():
    rel = dict(source_id="master", target_id="fact", cardinality="1:1", status="confirmed",
               source_columns=["id"], target_columns=["id"], filter_direction="single")
    tables = {"master": {"classification": "dimension"}, "fact": {"classification": "dimension"}}
    assert _unique_path("fact", "master", [rel], tables)
    with pytest.raises(AnalyticsQueryError):
        _unique_path("master", "fact", [rel], tables)
    assert _unique_path("master", "fact", [dict(rel, filter_direction="both")], tables)
    one = pd.DataFrame({"id": ["A", "B"]})
    many = pd.DataFrame({"id": ["A", "A", "B"]})
    for a, b, expected in ((one, many, "1:N"), (many, one, "N:1")):
        metrics = validate_key_relationship(a, ["id"], b, ["id"], expected)
        assert metrics["valid"] and not metrics["risk_of_multiplication"] and not metrics["warnings"]


def test_browser_approval_opens_editable_model(qa):
    user, client = qa
    origin = setup_project(user["id"], None, *composite())
    with project_browser(qa, allow_copy=True) as (page, requests):
        # Opening the project builds its initial model before any assistant action.
        baseline = projects.get_model_registry_project_snapshot(origin["project_id"], user["id"], None)
        assert baseline["revision"] == origin["revision"] + 1
        page.get_by_role("button", name="Analizar con AREX").click()
        page.get_by_role("button", name="Preparar modelo de ventas").click()
        page.get_by_role("button", name="Ver plan y resultado").click()
        page.locator(".arex-draft-link").wait_for()
        assert "Almacen_ID" in page.locator(".arex-draft-link").inner_text()
        assert "Quitar espacios" in page.locator(".arex-draft").inner_text()
        assert len(projects._projects) == 1
        page.get_by_role("button", name="Aprobar y abrir copia editable").click()
        page.locator(".modeler-table-card").first.wait_for()
        assert page.locator(".modeler-table-card").count() == 2
        assert requests[-1]["approve_copy"] is True
        selector = page.get_by_label("Proyecto de consolidación")
        copy = selector.input_value()
        assert copy != origin["project_id"]
        page.get_by_label("Minimizar tabla").first.click()
        page.get_by_role("button", name="Guardar modelo", exact=True).click()
        page.get_by_text("Modelo guardado en el borrador temporal", exact=False).wait_for()
        assert not projects._projects[copy].model["tables"][0]["expanded"]
        # Both projects have cards. Verify the old DOM was replaced and the original reopened.
        copied_card = page.locator(".modeler-table-card").first.element_handle()
        with page.expect_response(f"**/projects/{origin['project_id']}/sources") as sources:
            selector.select_option(origin["project_id"])
        assert sources.value.ok
        page.wait_for_function("card => !card.isConnected", arg=copied_card)
        assert selector.input_value() == origin["project_id"]
        assert projects.get_model_registry_project_snapshot(origin["project_id"], user["id"], None) == baseline
