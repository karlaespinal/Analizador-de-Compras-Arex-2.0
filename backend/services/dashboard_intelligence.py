"""Consumo analítico autorizado de snapshots inmutables del Model Registry."""

from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backend.schemas.consolidation_analytics import AnalyticsQueryRequest
from backend.services.arex_agent import storage as postgres_storage
from backend.services.consolidation.analytics import engine as analytics_engine
from backend.services import model_registry


class DashboardIntelligenceError(ValueError):
    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def consumable_model(model_id: str, version: int, owner_id: str, company_id: str | None,
                     expected_snapshot_sha256: str | None = None) -> dict[str, Any]:
    try:
        model = model_registry.get_model(model_id, owner_id, company_id)
        if model["status"] == "archived" or model["current_version"] is None:
            raise DashboardIntelligenceError("El modelo no está disponible para nuevos análisis.", 404)
        if model["status"] not in {"published", "stale"}:
            raise DashboardIntelligenceError("El modelo todavía no tiene una versión publicada utilizable.", 409)
        published = model_registry.get_version(model_id, version, owner_id, company_id)
        if expected_snapshot_sha256 and published["snapshot_sha256"] != expected_snapshot_sha256:
            raise DashboardIntelligenceError("La versión seleccionada cambió; vuelve a cargar el modelo.", 409)
        snapshot = published["snapshot"]
        catalog = snapshot.get("semantic_catalog") or {}
        sources = snapshot.get("sources") or []
        source_ids = {str(item.get("source_id")) for item in sources}
        if not catalog.get("tables"):
            raise DashboardIntelligenceError("La versión publicada no contiene tablas analíticas utilizables.", 409)
        if any(str(item.get("source_id")) not in source_ids for item in catalog.get("tables", [])):
            raise DashboardIntelligenceError("El catálogo publicado referencia fuentes inexistentes.", 409)
        return {
            "model": model,
            "version": version,
            "published": published,
            "snapshot": snapshot,
            "catalog": catalog,
            "sources": sources,
            "relationships": snapshot.get("relationships") or [],
            "source_ids": source_ids,
        }
    except DashboardIntelligenceError:
        raise
    except model_registry.ModelRegistryError as exc:
        raise DashboardIntelligenceError(exc.detail, exc.status_code) from exc


def list_published_models(owner_id: str, company_id: str | None, *, search: str | None = None,
                          category: str | None = None, offset: int = 0, limit: int = 25) -> dict[str, Any]:
    if offset < 0 or offset > 50_000 or not 1 <= limit <= 100:
        raise DashboardIntelligenceError("La paginación solicitada no es válida.", 422)
    try:
        scope = "company:" + str(UUID(company_id)) if company_id else "user:" + str(UUID(owner_id))
        clauses = ["scope=%s", "status in ('published','stale')", "current_version is not null"]
        params: list[Any] = [scope]
        if search and search.strip():
            term = f"%{search.strip()[:120]}%"
            clauses.append("(name ilike %s or description ilike %s or category ilike %s)")
            params.extend((term, term, term))
        if category and category.strip():
            clauses.append("category=%s")
            params.append(category.strip()[:80])
        where = " and ".join(clauses)
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                f"select count(*) from arex_agent.published_models where {where}", tuple(params),
            ).fetchone()[0]
            rows = db.execute(
                f"""select model_id,owner_id,company_id,source_project_id,name,description,category,status,
                           current_version,source_revision,validation,revision,updated_at,
                           (select count(*) from arex_agent.published_model_versions v where v.model_id=m.model_id) as version_count
                    from arex_agent.published_models m where {where}
                    order by updated_at desc,model_id limit %s offset %s""",
                (*params, limit, offset),
            ).fetchall()
        columns = (
            "model_id", "owner_id", "company_id", "source_project_id", "name", "description", "category",
            "status", "current_version", "source_revision", "validation", "revision", "updated_at", "version_count",
        )
        items = [{key: (str(value) if isinstance(value, UUID) else value)
                  for key, value in zip(columns, row)} for row in rows]
        for item in items:
            if item.get("updated_at"):
                item["updated_at"] = item["updated_at"].isoformat()
            validation = item.get("validation") or {}
            item["quality_summary"] = validation.get("quality", {})
            item["warning_count"] = len(validation.get("warnings", []))
        return {"total": total, "offset": offset, "limit": limit, "items": items}
    except DashboardIntelligenceError:
        raise
    except (postgres_storage.StorageError, ValueError, TypeError) as exc:
        status = getattr(exc, "status_code", 422)
        raise DashboardIntelligenceError(str(exc), status) from exc


def published_context(model_id: str, version: int, owner_id: str, company_id: str | None) -> dict[str, Any]:
    resolved = consumable_model(model_id, version, owner_id, company_id)
    published = resolved["published"]
    context = model_registry.get_data_context(model_id, version, owner_id, company_id)
    context["tables"] = deepcopy(resolved["catalog"].get("tables", []))
    context["calendar"] = deepcopy(resolved["catalog"].get("calendar"))
    context["saved_queries"] = deepcopy(resolved["catalog"].get("saved_queries", []))
    return {
        **context,
        "publication": {
            "status": resolved["model"]["status"],
            "current_version": resolved["model"]["current_version"],
            "is_latest": int(resolved["model"]["current_version"]) == version,
            "published_at": published["published_at"],
            "published_by": published["published_by"],
            "validation": published["validation"],
        },
    }


def _source_loader(resolved: dict[str, Any], owner_id: str, company_id: str | None):
    model_id, version = str(resolved["model"]["model_id"]), resolved["version"]

    def load(source_id: str):
        if source_id not in resolved["source_ids"]:
            raise DashboardIntelligenceError("La consulta solicitó una fuente fuera de la versión publicada.", 404)
        try:
            frame, _ = model_registry.get_published_source(model_id, version, source_id, owner_id, company_id)
            return frame
        except model_registry.ModelRegistryError as exc:
            raise DashboardIntelligenceError(exc.detail, exc.status_code) from exc

    return load


def execute_published_query(model_id: str, version: int, owner_id: str, company_id: str | None,
                            expected_snapshot_sha256: str, query: dict[str, Any]) -> dict[str, Any]:
    resolved = consumable_model(model_id, version, owner_id, company_id, expected_snapshot_sha256)
    try:
        with analytics_engine.query_slot():
            result = analytics_engine.run_query(
                catalog=resolved["catalog"], relationships=resolved["relationships"],
                sources=resolved["sources"], request=query,
                source_loader=_source_loader(resolved, owner_id, company_id),
                owner_id=owner_id, company_id=company_id,
                project_id=f"published:{model_id}:{expected_snapshot_sha256}", revision=version,
            )
    except analytics_engine.AnalyticsQueryError:
        raise
    except DashboardIntelligenceError:
        raise
    model = resolved["model"]
    return {
        "model": {"model_id": model_id, "name": model["name"], "category": model["category"],
                  "version": version, "snapshot_sha256": expected_snapshot_sha256,
                  "is_latest": int(model["current_version"]) == version},
        "validation": resolved["published"]["validation"],
        "result": result,
    }


def execute_published_drillthrough(model_id: str, version: int, owner_id: str, company_id: str | None,
                                   expected_snapshot_sha256: str, *, query: dict[str, Any], measure_id: str,
                                   dimension_keys: dict[str, Any], columns: list[str], offset: int, limit: int,
                                   search: str = "") -> dict[str, Any]:
    resolved = consumable_model(model_id, version, owner_id, company_id, expected_snapshot_sha256)
    try:
        with analytics_engine.query_slot():
            result = analytics_engine.run_drillthrough(
                catalog=resolved["catalog"], relationships=resolved["relationships"], sources=resolved["sources"],
                measure_id=measure_id, request=query, dimension_keys=dimension_keys, columns=columns,
                offset=offset, limit=limit, search=search,
                source_loader=_source_loader(resolved, owner_id, company_id),
            )
    except analytics_engine.AnalyticsQueryError:
        raise
    return {
        "model_id": model_id, "version": version, "snapshot_sha256": expected_snapshot_sha256,
        "detail": result,
    }


def _validated_definition(model_id: str, version: int, owner_id: str, company_id: str | None,
                          snapshot_sha256: str, definition: dict[str, Any]) -> dict[str, Any]:
    resolved = consumable_model(model_id, version, owner_id, company_id, snapshot_sha256)
    try:
        normalized = deepcopy(definition)
        shared_filters = normalized.get("shared_filters", [])
        for widget in normalized["widgets"]:
            query = AnalyticsQueryRequest.model_validate(widget["query"]).model_dump(mode="json")
            effective_filters = list(query.get("filters", []))
            existing = {
                (item.get("dimension_id"), item.get("operator"), repr(item.get("value")))
                for item in effective_filters
            }
            for item in shared_filters:
                key = (item.get("dimension_id"), item.get("operator"), repr(item.get("value")))
                if key not in existing:
                    effective_filters.append(item)
                    existing.add(key)
            query["filters"] = effective_filters
            analytics_engine.build_query_plan(
                resolved["catalog"], resolved["relationships"], resolved["sources"], query,
            )
            widget["query"] = AnalyticsQueryRequest.model_validate(widget["query"]).model_dump(mode="json")
        return normalized
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, analytics_engine.AnalyticsQueryError):
            raise DashboardIntelligenceError(exc.detail, exc.status_code) from exc
        raise DashboardIntelligenceError(f"La configuración del dashboard no es válida: {exc}", 422) from exc


def _scope(owner_id: str, company_id: str | None) -> str:
    try:
        return f"company:{UUID(company_id)}" if company_id else f"user:{UUID(owner_id)}"
    except (ValueError, TypeError) as exc:
        raise DashboardIntelligenceError("La identidad o empresa no es válida.", 403) from exc


def _ensure_model_active(db, model_id: str, scope: str, model_owner_id: str) -> None:
    row = db.execute(
        """select status from arex_agent.published_models
           where model_id=%s and scope=%s and owner_id=%s""",
        (model_id, scope, model_owner_id),
    ).fetchone()
    if not row or row[0] not in {"published", "stale"}:
        raise DashboardIntelligenceError("El modelo fue archivado y no admite nuevas configuraciones.", 409)


def _saved_payload(row: tuple) -> dict[str, Any]:
    return {
        "dashboard_id": str(row[0]), "owner_id": str(row[1]), "model_id": str(row[2]),
        "model_version": int(row[3]), "snapshot_sha256": row[4], "name": row[5],
        "definition": row[6], "revision": int(row[7]),
        "created_at": row[8].isoformat(), "updated_at": row[9].isoformat(),
    }


def list_saved_dashboards(owner_id: str, company_id: str | None, *, model_id: str | None = None,
                          version: int | None = None, offset: int = 0, limit: int = 25) -> dict[str, Any]:
    if not 1 <= limit <= 100 or not 0 <= offset <= 50_000:
        raise DashboardIntelligenceError("La paginación solicitada no es válida.", 422)
    scope = _scope(owner_id, company_id)
    clauses, params = ["scope=%s"], [scope]
    if model_id:
        clauses.append("model_id=%s")
        params.append(model_id)
    if version:
        clauses.append("model_version=%s")
        params.append(version)
    where = " and ".join(clauses)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(f"select count(*) from arex_agent.dashboard_saved_definitions where {where}", tuple(params)).fetchone()[0]
            rows = db.execute(
                f"""select dashboard_id,owner_id,model_id,model_version,snapshot_sha256,name,definition,revision,
                           created_at,updated_at from arex_agent.dashboard_saved_definitions
                    where {where} order by updated_at desc,dashboard_id limit %s offset %s""",
                (*params, limit, offset),
            ).fetchall()
        return {"total": total, "offset": offset, "limit": limit, "items": [_saved_payload(row) for row in rows]}
    except postgres_storage.StorageError as exc:
        raise DashboardIntelligenceError(str(exc), exc.status_code) from exc


def _insert_saved(db, scope, owner_id, company_id, model, name, version, expected_snapshot_sha256, definition):
    """Inserta una definición validada. El llamador controla la transacción y el recibo."""
    dashboard_id = str(uuid4())
    model_id = model["model_id"]
    access = db.execute("select arex_agent.access_level()").fetchone()[0]
    if access not in {"personal", "admin_empresa", "analista"}:
        raise DashboardIntelligenceError("Tu rol no permite guardar dashboards.", 403)
    _ensure_model_active(db, model_id, scope, str(model["owner_id"]))
    row = db.execute(
        """insert into arex_agent.dashboard_saved_definitions
           (dashboard_id,scope,owner_id,company_id,model_id,model_owner_id,model_version,snapshot_sha256,name,definition)
           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           returning dashboard_id,owner_id,model_id,model_version,snapshot_sha256,name,definition,revision,created_at,updated_at""",
        (dashboard_id, scope, owner_id, company_id, model_id, model["owner_id"], version,
         expected_snapshot_sha256, name.strip(), Jsonb(definition)),
    ).fetchone()
    return _saved_payload(row)


def create_saved_dashboard(owner_id: str, company_id: str | None, *, name: str, model_id: str,
                           version: int, expected_snapshot_sha256: str,
                           definition: dict[str, Any]) -> dict[str, Any]:
    definition = _validated_definition(model_id, version, owner_id, company_id, expected_snapshot_sha256, definition)
    model = model_registry.get_model(model_id, owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            return _insert_saved(db, scope, owner_id, company_id, model, name, version,
                                 expected_snapshot_sha256, definition)
    except DashboardIntelligenceError:
        raise
    except postgres_storage.StorageError as exc:
        raise DashboardIntelligenceError(str(exc), exc.status_code) from exc


def get_saved_dashboard(dashboard_id: str, owner_id: str, company_id: str | None) -> dict[str, Any]:
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select dashboard_id,owner_id,model_id,model_version,snapshot_sha256,name,definition,revision,
                           created_at,updated_at from arex_agent.dashboard_saved_definitions
                    where dashboard_id=%s and scope=%s""", (dashboard_id, scope),
            ).fetchone()
        if not row:
            raise DashboardIntelligenceError("Dashboard guardado no disponible.", 404)
        return _saved_payload(row)
    except DashboardIntelligenceError:
        raise
    except postgres_storage.StorageError as exc:
        raise DashboardIntelligenceError(str(exc), exc.status_code) from exc


def update_saved_dashboard(dashboard_id: str, owner_id: str, company_id: str | None, *,
                           expected_revision: int, name: str, model_id: str, version: int,
                           expected_snapshot_sha256: str, definition: dict[str, Any]) -> dict[str, Any]:
    definition = _validated_definition(model_id, version, owner_id, company_id, expected_snapshot_sha256, definition)
    model = model_registry.get_model(model_id, owner_id, company_id)
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            row = db.execute(
                "select owner_id,revision from arex_agent.dashboard_saved_definitions where dashboard_id=%s and scope=%s for update",
                (dashboard_id, scope),
            ).fetchone()
            if not row:
                raise DashboardIntelligenceError("Dashboard guardado no disponible.", 404)
            access = db.execute("select arex_agent.access_level()").fetchone()[0]
            if str(row[0]) != owner_id and access != "admin_empresa":
                raise DashboardIntelligenceError("Solo el propietario o un administrador puede modificar este dashboard.", 403)
            if int(row[1]) != expected_revision:
                raise DashboardIntelligenceError("El dashboard cambió en otra sesión; recarga antes de guardar.", 409)
            _ensure_model_active(db, model_id, scope, str(model["owner_id"]))
            updated = db.execute(
                """update arex_agent.dashboard_saved_definitions set model_id=%s,model_owner_id=%s,model_version=%s,
                   snapshot_sha256=%s,name=%s,definition=%s,revision=revision+1,updated_at=now()
                   where dashboard_id=%s and scope=%s and revision=%s
                   returning dashboard_id,owner_id,model_id,model_version,snapshot_sha256,name,definition,revision,created_at,updated_at""",
                (model_id, model["owner_id"], version, expected_snapshot_sha256, name.strip(), Jsonb(definition),
                 dashboard_id, scope, expected_revision),
            ).fetchone()
            if not updated:
                raise DashboardIntelligenceError("El dashboard cambió durante la operación.", 409)
        return _saved_payload(updated)
    except DashboardIntelligenceError:
        raise
    except postgres_storage.StorageError as exc:
        raise DashboardIntelligenceError(str(exc), exc.status_code) from exc


def delete_saved_dashboard(dashboard_id: str, owner_id: str, company_id: str | None,
                           expected_revision: int) -> None:
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            row = db.execute(
                "select owner_id,revision from arex_agent.dashboard_saved_definitions where dashboard_id=%s and scope=%s for update",
                (dashboard_id, scope),
            ).fetchone()
            if not row:
                raise DashboardIntelligenceError("Dashboard guardado no disponible.", 404)
            access = db.execute("select arex_agent.access_level()").fetchone()[0]
            if str(row[0]) != owner_id and access != "admin_empresa":
                raise DashboardIntelligenceError("Solo el propietario o un administrador puede eliminar este dashboard.", 403)
            if int(row[1]) != expected_revision:
                raise DashboardIntelligenceError("El dashboard cambió en otra sesión; recarga antes de eliminar.", 409)
            db.execute("delete from arex_agent.dashboard_saved_definitions where dashboard_id=%s and scope=%s", (dashboard_id, scope))
    except DashboardIntelligenceError:
        raise
    except postgres_storage.StorageError as exc:
        raise DashboardIntelligenceError(str(exc), exc.status_code) from exc