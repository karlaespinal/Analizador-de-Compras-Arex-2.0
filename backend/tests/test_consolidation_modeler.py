from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services.consolidation.modeler import _graph_shape


def _client_for(owner_id: str) -> TestClient:
    app.dependency_overrides[get_current_user] = lambda: {"id": owner_id, "email": f"{owner_id}@example.com"}
    return TestClient(app)


def _project(client: TestClient) -> str:
    response = client.post("/api/v1/consolidation/projects", json={"name": "Modelador"})
    assert response.status_code == 201, response.text
    return response.json()["project_id"]


def test_model_layout_is_validated_persisted_in_project_and_revisioned() -> None:
    client = _client_for("modeler-layout-owner")
    project_id = None
    try:
        project_id = _project(client)
        initial = client.get(f"/api/v1/consolidation/projects/{project_id}/model")
        assert initial.status_code == 200
        assert initial.json()["revision"] == 0
        assert initial.json()["model"] == {"tables": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}

        source_id = "00000000-0000-4000-8000-000000000123"
        payload = {
            "expected_revision": 0,
            "tables": [{
                "source_id": source_id,
                "x": 420,
                "y": 180,
                "expanded": False,
                "classification": "dimension",
            }],
            "viewport": {"x": 25, "y": 40, "zoom": 0.8},
        }
        rejected_unknown = client.put(f"/api/v1/consolidation/projects/{project_id}/model", json=payload)
        assert rejected_unknown.status_code == 422

        selection = [{"file_index": 0, "logical_name": "Articulos", "header_row": 1}]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("articulos.csv", b"SKU,Nombre\nA,Uno\n", "text/csv"))],
            data={"selections": json.dumps(selection)},
        )
        assert uploaded.status_code == 201, uploaded.text
        payload["tables"][0]["source_id"] = uploaded.json()["sources"][0]["source_id"]
        stale_before_source = client.put(f"/api/v1/consolidation/projects/{project_id}/model", json=payload)
        assert stale_before_source.status_code == 409
        current_revision = client.get(f"/api/v1/consolidation/projects/{project_id}/model").json()["revision"]
        payload["expected_revision"] = current_revision
        saved = client.put(f"/api/v1/consolidation/projects/{project_id}/model", json=payload)
        assert saved.status_code == 200, saved.text
        assert saved.json()["revision"] == current_revision + 1
        assert saved.json()["model"]["tables"][0]["x"] == 420

        stale = client.put(f"/api/v1/consolidation/projects/{project_id}/model", json=payload)
        assert stale.status_code == 409
        recovered = client.get(f"/api/v1/consolidation/projects/{project_id}/model")
        assert recovered.json()["model"] == saved.json()["model"]
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_automatic_model_builder_populates_an_empty_canvas_from_confirmed_project_sources() -> None:
    client = _client_for("modeler-auto-build-owner")
    project_id = None
    try:
        project_id = _project(client)
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"SKU,Importe\nA,10\nA,15\nB,5\n", "text/csv")),
                ("files", ("productos.csv", b"SKU,Familia\nA,Filtros\nB,Aceites\n", "text/csv")),
            ],
            data={"selections": json.dumps([
                {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
                {"file_index": 1, "logical_name": "Productos", "header_row": 1},
            ])},
        )
        assert uploaded.status_code == 201, uploaded.text
        sales, products = uploaded.json()["sources"]
        relation = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships",
            json={
                "source_id": sales["source_id"], "source_columns": ["SKU"],
                "target_id": products["source_id"], "target_columns": ["SKU"],
                "cardinality": "N:1", "filter_direction": "single",
            },
        )
        assert relation.status_code == 201, relation.text
        relation_id = relation.json()["relationship_id"]
        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relation_id}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 200, confirmed.text

        built = client.post(f"/api/v1/consolidation/projects/{project_id}/model/auto-build")
        assert built.status_code == 200, built.text
        payload = built.json()
        assert payload["status"] == "built"
        assert payload["model"]["auto_generated"] is True
        assert {table["source_id"] for table in payload["model"]["tables"]} == {
            sales["source_id"], products["source_id"],
        }
        assert relation_id in payload["diagnostics"]["usable_relationship_ids"]

        revision = payload["revision"]
        repeated = client.post(f"/api/v1/consolidation/projects/{project_id}/model/auto-build")
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["status"] == "unchanged"
        assert repeated.json()["revision"] == revision

        third_source = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[("files", ("clientes.csv", b"Cliente_ID,Nombre\n1,A\n", "text/csv"))],
            data={"selections": json.dumps([{"file_index": 0, "logical_name": "Clientes", "header_row": 1}])},
        )
        assert third_source.status_code == 201, third_source.text
        extended = client.post(f"/api/v1/consolidation/projects/{project_id}/model/auto-build")
        assert extended.status_code == 200, extended.text
        assert extended.json()["status"] == "built"
        assert extended.json()["added_source_count"] == 1
        assert len(extended.json()["model"]["tables"]) == 3
        revision = extended.json()["revision"]

        manually_cleared = client.put(
            f"/api/v1/consolidation/projects/{project_id}/model",
            json={"expected_revision": revision, "tables": [],
                  "viewport": {"x": 0, "y": 0, "zoom": 1}, "auto_generated": False},
        )
        assert manually_cleared.status_code == 200, manually_cleared.text
        preserved = client.post(f"/api/v1/consolidation/projects/{project_id}/model/auto-build")
        assert preserved.status_code == 200, preserved.text
        assert preserved.json()["status"] == "manual_model_preserved"
        assert preserved.json()["model"]["tables"] == []
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_model_diagnostics_reuse_validated_relationships_and_classify_deterministically() -> None:
    client = _client_for("modeler-diagnostics-owner")
    project_id = None
    try:
        project_id = _project(client)
        selections = [
            {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
            {"file_index": 1, "logical_name": "Productos", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"SKU,Importe\nA,10\nA,15\nB,5\n", "text/csv")),
                ("files", ("productos.csv", b"SKU,Nombre\nA,Filtro\nB,Aceite\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text
        sales, products = uploaded.json()["sources"]
        relationship = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships",
            json={
                "source_id": sales["source_id"],
                "source_columns": ["SKU"],
                "target_id": products["source_id"],
                "target_columns": ["SKU"],
                "cardinality": "N:1",
                "filter_direction": "single",
            },
        )
        assert relationship.status_code == 201, relationship.text
        relation_id = relationship.json()["relationship_id"]
        confirmed = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relation_id}/decision",
            json={"decision": "confirm"},
        )
        assert confirmed.status_code == 200, confirmed.text
        invalid_edit = client.patch(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relation_id}",
            json={
                "source_columns": ["SKU"],
                "target_columns": ["Nombre"],
                "cardinality": "N:1",
                "filter_direction": "single",
            },
        )
        assert invalid_edit.status_code == 422
        updated = client.patch(
            f"/api/v1/consolidation/projects/{project_id}/relationships/{relation_id}",
            json={"filter_direction": "none"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["filter_direction"] == "none"
        current_revision = client.get(f"/api/v1/consolidation/projects/{project_id}/model").json()["revision"]
        layout = client.put(
            f"/api/v1/consolidation/projects/{project_id}/model",
            json={
                "expected_revision": current_revision,
                "tables": [
                    {"source_id": source["source_id"], "x": index * 350, "y": 0, "expanded": True, "classification": "unclassified"}
                    for index, source in enumerate((sales, products))
                ],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            },
        )
        assert layout.status_code == 200, layout.text
        assert layout.json()["revision"] == current_revision + 1

        diagnostics = client.post(f"/api/v1/consolidation/projects/{project_id}/model/validate")
        assert diagnostics.status_code == 200, diagnostics.text
        result = diagnostics.json()
        assert result["counts"]["tables"] == 2
        assert result["counts"]["confirmed_relationships"] == 1
        assert result["counts"]["disconnected_tables"] == 0
        assert result["model_pattern"] == "star"
        assert {item["suggested_classification"] for item in result["table_suggestions"]} == {"fact", "dimension"}
        assert result["filtering_note"].startswith("La dirección es declarativa")
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_model_diagnostics_identify_pending_many_to_many_relationships() -> None:
    client = _client_for("modeler-many-to-many-owner")
    project_id = None
    try:
        project_id = _project(client)
        selections = [
            {"file_index": 0, "logical_name": "Ventas", "header_row": 1},
            {"file_index": 1, "logical_name": "Inventario", "header_row": 1},
        ]
        uploaded = client.post(
            f"/api/v1/consolidation/projects/{project_id}/sources",
            files=[
                ("files", ("ventas.csv", b"tienda,importe\nW1,10\nW1,15\nW2,5\n", "text/csv")),
                ("files", ("inventario.csv", b"bodega,stock\nW1,20\nW1,30\nW2,10\n", "text/csv")),
            ],
            data={"selections": json.dumps(selections)},
        )
        assert uploaded.status_code == 201, uploaded.text
        sales, inventory = uploaded.json()["sources"]
        relation = client.post(
            f"/api/v1/consolidation/projects/{project_id}/relationships",
            json={
                "source_id": sales["source_id"],
                "source_columns": ["tienda"],
                "target_id": inventory["source_id"],
                "target_columns": ["bodega"],
                "cardinality": "N:N",
                "filter_direction": "single",
            },
        )
        assert relation.status_code == 201, relation.text
        assert relation.json()["status"] == "proposed"

        revision = client.get(f"/api/v1/consolidation/projects/{project_id}/model").json()["revision"]
        layout = client.put(
            f"/api/v1/consolidation/projects/{project_id}/model",
            json={
                "expected_revision": revision,
                "tables": [
                    {"source_id": source["source_id"], "x": index * 350, "y": 0, "expanded": True, "classification": "unclassified"}
                    for index, source in enumerate((sales, inventory))
                ],
                "viewport": {"x": 0, "y": 0, "zoom": 1},
            },
        )
        assert layout.status_code == 200, layout.text

        diagnostics = client.post(f"/api/v1/consolidation/projects/{project_id}/model/validate")
        assert diagnostics.status_code == 200, diagnostics.text
        result = diagnostics.json()
        codes = {item["code"] for item in result["findings"]}
        assert "relationship_pending" in codes
        assert "many_to_many" in codes
        assert result["counts"]["pending_relationships"] == 1
    finally:
        if project_id:
            client.delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_model_routes_keep_other_project_owners_isolated() -> None:
    owner_client = _client_for("modeler-owner-a")
    project_id = None
    try:
        project_id = _project(owner_client)
        _client_for("modeler-owner-b")
        response = TestClient(app).get(f"/api/v1/consolidation/projects/{project_id}/model")
        assert response.status_code == 404
    finally:
        app.dependency_overrides[get_current_user] = lambda: {"id": "modeler-owner-a", "email": "owner-a@example.com"}
        if project_id:
            TestClient(app).delete(f"/api/v1/consolidation/projects/{project_id}")
        app.dependency_overrides.pop(get_current_user, None)


def test_graph_diagnostics_distinguish_structural_cycles_from_filter_cycles_and_ambiguity() -> None:
    ids = ["a", "b", "c", "d"]
    def relation(left: str, right: str, direction: str = "single") -> dict:
        return {"source_id": left, "target_id": right, "status": "confirmed", "cardinality": "1:1", "filter_direction": direction}

    structural_cycle, filter_cycle, details = _graph_shape(ids[:3], [
        relation("a", "b", "none"), relation("b", "c", "none"), relation("c", "a", "none"),
    ])
    assert structural_cycle is True
    assert filter_cycle is False
    assert not details

    structural_cycle, filter_cycle, details = _graph_shape(ids, [
        relation("a", "b"), relation("a", "c"), relation("b", "d"), relation("c", "d"),
    ])
    assert structural_cycle is True
    assert filter_cycle is False
    assert "d" in details

    structural_cycle, filter_cycle, _ = _graph_shape(ids[:3], [
        relation("a", "b"), relation("b", "c"), relation("c", "a"),
    ])
    assert structural_cycle is True
    assert filter_cycle is True