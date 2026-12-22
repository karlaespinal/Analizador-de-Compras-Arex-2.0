"""Ediciones del asistente desde el plan hasta la consulta y la exportación."""
from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.main import app
from backend.security import get_current_user
from backend.services.arex_agent.context import Context
from backend.services.arex_agent.orchestrator import Plan
from backend.services.data_sessions import get_data_session, delete_data_session
from backend.services.projected_sessions import get_projected_result, delete_projected_result
from backend.services.related_tables import register_test_engine, delete_connection
from backend.tests.test_projected import _request, _source


@pytest.fixture(params=["xlsx", "sql"])
def detail(request, monkeypatch):
    user = {"id": "detail-owner"}
    owner = user["id"]
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    df = _source()
    with TestClient(app) as client:
        if request.param == "xlsx":
            book = BytesIO()
            df.to_excel(book, index=False)
            source = client.post("/api/v1/data/preview", files={"file": ("test.xlsx", book.getvalue())}).json()
            params = _request(source["dataset_id"])
            original = get_data_session(source["dataset_id"], owner).dataframe.copy()
        else:
            engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                                   poolclass=StaticPool)
            df.to_sql("inventory", engine, index=False)
            connection = register_test_engine(owner, engine)
            params = _request(None)
            params.update(source_type="sql", connection_id=connection, table="inventory")
        calc = client.post("/api/v1/projected/calculate", json=params)
        assert calc.status_code == 200, calc.text
        result_id = calc.json()["result_id"]
        try:
            yield Detail(client, user, result_id, params.get("dataset_id"))
            if request.param == "xlsx":
                pd.testing.assert_frame_equal(original, get_data_session(source["dataset_id"], owner).dataframe)
            else:
                pd.testing.assert_frame_equal(df, pd.read_sql_table("inventory", engine))
        finally:
            delete_projected_result(result_id, owner)
            if request.param == "xlsx":
                delete_data_session(source["dataset_id"], owner)
            else:
                delete_connection(connection, owner)


class Detail:
    def __init__(self, client, user, rid, dataset):
        self.client, self.user, self.rid, self.dataset = client, user, rid, dataset
        self.path = "/api/v1/projected/results/" + rid
        self.version = 0

    def query(self):
        response = self.client.post(self.path + "/query", json={"page": 1, "page_size": 100})
        assert response.status_code == 200, response.text
        return response.json()

    def preview(self, *operations):
        return self.client.post("/api/v1/arex/projected/preview", json={
            "result_id": self.rid, "version": self.version, "operaciones": operations,
        })

    def apply(self, proposal):
        return self.client.post("/api/v1/arex/actions/" + proposal["proposal_id"] + "/apply",
                                json={"confirmation": proposal["proposal_id"]})

    def change(self, *operations):
        ctx = Context(self.user["id"], self.dataset, None, section="proyectado",
                      result_id=self.rid, result_version=self.version)
        before = self.query()
        plan = Plan(ctx)
        plan.run("proponer_cambios_proyectado", {"operaciones": list(operations)})
        assert self.query() == before
        response = self.apply(plan.events[0]["action"])
        assert response.status_code == 200, response.text
        self.version = response.json()["version"]
        return self.query()

    def undo(self):
        response = self.client.post("/api/v1/arex/projected/undo", json={
            "result_id": self.rid, "version": self.version, "selected": True,
        })
        assert response.status_code == 200
        self.version = response.json()["version"]
        return self.query()


one = dict(where_column="Código", where_value="A-1")


def test_live_formulas_layout_export_history(detail):
    q = detail.change(dict(op="add_formula_column", column="Doble", formula='col("Stock actual") * 2'),
                      dict(op="add_formula_column", column="Triple", formula='col("Doble") + col("Stock actual")'),
                      dict(op="add_value_column", column="Nota", value="pendiente"))
    assert q["records"][0]["Triple"] == 0
    q = detail.change(dict(op="update_row", column="Stock", value=100, **one),
                      dict(op="update_rows", column="Nota", filters=[dict(column="Stock", operator="gt", value=3)], value="ok"))
    row = q["records"][0]
    assert row["Stock actual"] == row["Triple"] / 3 == 100
    assert row["Sugerido de compra"] == 0 and row["Nota"] == "ok"
    assert detail.preview(dict(op="delete_column", column="Doble")).status_code == 422
    assert detail.preview(dict(op="update_formula", column="Doble", formula='col("Triple")')).status_code == 422
    assert detail.preview(dict(op="update_formula", column="Doble", formula="__import__('os')")).status_code == 422
    q = detail.change(dict(op="rename_column", column="Doble", new_name="Pedido"),
                      dict(op="move_column", column="Pedido", position=1),
                      dict(op="update_formula", column="Pedido", formula='col("Stock") * 5'),
                      dict(op="hide_column", column="Stock"), dict(op="delete_column", column="Nota"))
    assert q["columns"][0] == "Pedido" and q["records"][0]["Triple"] == 600
    assert q["hidden_columns"] == ["Stock"] and "Nota" not in q["columns"]
    response = detail.client.post(detail.path + "/export", json={"format": "xlsx", "expected_version": detail.version})
    sheet = load_workbook(BytesIO(response.content)).active
    assert [c.value for c in sheet[1]] == q["columns"] and sheet["A2"].value == 500
    assert detail.change(dict(op="show_column", column="Stock"))["hidden_columns"] == []
    assert detail.undo()["hidden_columns"] == ["Stock"]
    assert "Nota" in detail.undo()["columns"]
    assert detail.undo()["records"][0]["Triple"] == 0
    assert detail.undo()["undo_steps"] == 0


def test_articles_and_rollback(detail):
    q = detail.change(dict(op="add_row", values={"Código": "D-4", "Descripción": "Nuevo", "Stock": 21, "M.1": 12}))
    assert q["records"][-1]["Stock actual"] == 21 and q["records"][-1]["Venta promedio mensual"] == 1
    assert detail.preview(dict(op="add_row", values={"Código": "D-4"})).status_code == 422
    assert detail.preview(dict(op="update_row", column="Código", value="D-4", **one)).status_code == 422
    q = detail.change(dict(op="update_row", column="Descripción", value="Pieza", **one))
    assert q["records"][0]["Descripción"] == "Pieza"
    q = detail.change(dict(op="delete_rows", **one))
    assert len(q["records"]) == 3
    q = detail.change(dict(op="add_row", code="A-1"))
    assert q["records"][-1]["Descripción"] == "Pieza"
    assert detail.change(dict(op="recalculate_rows"))["records"][-1]["Descripción"] == "Pieza"
    assert detail.preview(dict(op="delete_rows", filters=[dict(column="Stock", operator="gte", value=0)])).status_code == 422


def test_template_version_and_scope(detail):
    op = dict(op="add_value_column", column="Nota", value="vigente")
    first = detail.preview(op).json()
    second = detail.preview(op).json()
    detail.user["id"] = "other"
    assert detail.apply(first).status_code == 409
    assert detail.preview(op).status_code == 404
    detail.user["id"] = "detail-owner"
    assert detail.apply(first).status_code == 200
    assert detail.apply(second).status_code == 409
    assert detail.apply(first).status_code == 409
    detail.version = 1
    q = detail.change(dict(op="clear_value", column="Nota", **one))
    assert q["records"][0]["Nota"] is None
    assert detail.preview(dict(op="update_row", column="Stock", value=-1, **one)).status_code == 422
    assert detail.preview(dict(op="delete_column", column="Código")).status_code == 422
    assert get_projected_result(detail.rid, detail.user["id"]).edit_version == 2
    cleared = detail.change(dict(op="clear_value", column="Stock actual", where_column="Código", where_value="B-2"))
    row = next(r for r in cleared["records"] if r["Código"] == "B-2")
    assert row["Stock"] is None and row["Stock actual"] is None and row["Stock considerado"] == 0
    headers = {"X-AREX-Company": "different"}
    assert detail.client.post(detail.path + "/query", headers=headers, json={}).status_code == 404
    assert detail.client.post(detail.path + "/export", headers=headers, json={}).status_code == 404
    assert detail.client.delete(detail.path, headers=headers).status_code == 404
    assert detail.query()["total_rows"] == 3


def test_chat_offers_projection_tools_even_without_dataset(detail, monkeypatch):
    from backend.tests.test_arex_agent import fake_gemini
    import json

    fake_gemini(monkeypatch, [("proponer_cambios_proyectado", {"operaciones": [
        {"op": "add_row", "values": json.dumps({"Código": "Chat", "Stock": 8})},
    ]})])
    response = detail.client.post("/api/v1/arex/chat/stream", json={
        "message": "Añade el artículo Chat", "section": "proyectado", "conversation_id": "test",
        "dataset_id": detail.dataset, "result_id": detail.rid, "result_version": 0, "data_enabled": True,
    })
    assert response.status_code == 200, response.text
    events = [json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:")]
    proposals = [event["action"] for event in events if "action" in event]
    assert len(proposals) == 1, response.text
    assert detail.query()["total_rows"] == 3
    assert detail.apply(proposals[0]).status_code == 200
    assert detail.query()["records"][-1]["Código"] == "Chat"
