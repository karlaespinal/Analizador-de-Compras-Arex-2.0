"""Contrato y conciliación del Dashboard F5. Sin acceso a bases de datos."""
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.schemas.arex import DashboardApproval, ProjectPreviewContext
from backend.services.arex_agent import project_preview, project_runs, run_dashboards as service
from backend.tests.test_arex_project_preview import qa, sample, setup_project
from backend.tests.test_arex_sales_analysis import transactions


def build(user, frames):
    ref = ProjectPreviewContext(**setup_project(user, None, *frames))
    report = project_preview.read_project(ref, "Indicadores de ventas", user, None)
    assert report.status == "ready"
    result = report.model_dump(mode="json")
    return dict(id=str(uuid4()), project_id=ref.project_id, revision=ref.revision, result=result,
                result_hash=project_runs.digest(result), status="completed")


@pytest.mark.parametrize("cost", [False, True])
def test_projection_is_reproducible_and_minimal(qa, cost):
    user, _ = qa
    owner = user["id"]
    task = build(owner, transactions() if cost else sample())
    before = deepcopy(task)
    p = service._compose(task, owner, None)
    service._preview_queries(p)
    assert task == before and p.plan["audience"] == "personal"
    assert len(p.definition["widgets"]) == 4
    assert set(p.frame.columns) == {"family", "article", "lines", "net"} | ({"expense"} if cost else set())
    assert not p.frame.duplicated(["family", "article"]).any()
    assert ("margin" in {m["measure_id"] for m in p.catalog["measures"]}) == cost
    assert "DATO_PRIVADO" not in str(p.frame) and "Cliente" not in str(p.definition)
    repeat = service._compose({**task, "id": str(uuid4())}, owner, None)
    assert repeat.model_id == p.model_id and repeat.plan != p.plan
    assert service._compose(task, owner, str(uuid4())).model_id != p.model_id
    assert service._compose({**task, "revision": 2}, owner, None).model_id != p.model_id


@pytest.mark.parametrize("widget", ["summary", "sales", "families", "products"])
def test_verify_every_widget(qa, widget, monkeypatch):
    user, _ = qa
    task = build(user["id"], transactions())
    p = service._compose(task, user["id"], None)
    original = service.engine.run_query
    target = next(w for w in p.definition["widgets"] if w["widget_id"] == widget)

    def changed(**kw):
        result = original(**kw)
        if kw["request"] is target["query"]:
            result["records"][0]["Ventas"] = "0.01"
        return result

    monkeypatch.setattr(service.engine, "run_query", changed)
    with pytest.raises(project_runs.RunError):
        service._preview_queries(p)


def test_zero_base_is_unavailable(qa):
    user, _ = qa
    sales, articles = transactions()
    sales["Venta_Neta"] = 0
    task = build(user["id"], (sales, articles))
    assert task["result"]["analysis"]["total"]["margin_pct"] is None
    service._preview_queries(service._compose(task, user["id"], None))


def test_no_truncated_dashboard_or_duplicate_grain(qa):
    user, _ = qa
    task = build(user["id"], transactions())
    articles = task["result"]["analysis"]["articles"]
    articles.append(articles[0])
    with pytest.raises(project_runs.RunError):
        service._compose(task, user["id"], None)
    articles.extend(articles * 50)
    with pytest.raises(project_runs.RunError) as err:
        service._compose(task, user["id"], None)
    assert err.value.status_code == 422


def test_no_implicit_approval_or_free_form_query(qa, monkeypatch):
    _, api = qa
    body = dict(company_id=None, audience="personal", revision=1, version=1, model_id=str(uuid4()),
                decision=str(uuid4()), plan_hash="a"*64, approve_model=True, approve_dashboard=True)
    for change in [{"approve_model": 1}, {"approve_dashboard": False}, {"version": 2},
                   {"definition": {}}, {"code": "x"}, {"query": {}}]:
        with pytest.raises(ValidationError):
            DashboardApproval(**{**body, **change})
    monkeypatch.delenv("AREX_F5_LOCAL", raising=False)
    base = "/api/v1/arex/project-runs/" + str(uuid4()) + "/dashboard"
    assert api.post(base+"-preview").status_code == 404
    assert api.post(base, json=body).status_code == 404
