"""Registro versionado de modelos empresariales publicados."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

import pandas as pd
from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage as postgres_storage
from backend.services.consolidation import mdm_storage, modeler, projects, storage as consolidation_storage
from backend.services.consolidation.analytics.catalog import AnalyticsCatalogError, catalogue_payload, validate_catalog
from backend.services.consolidation.transforms import TransformationError, analyze_quality

MAX_MODEL_ARTIFACT_BYTES = 64 * 1024 * 1024
MAX_MODEL_TOTAL_ARTIFACT_BYTES = 128 * 1024 * 1024
MAX_MODEL_SOURCES = 40


class ModelRegistryError(ValueError):
    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _scope(owner_id: str, company_id: str | None) -> str:
    try:
        return f"company:{UUID(company_id)}" if company_id else f"user:{UUID(owner_id)}"
    except (TypeError, ValueError) as exc:
        raise ModelRegistryError("La identidad o empresa no es válida.", 403) from exc


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_value(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if hasattr(value, "item"):
        try:
            return _json_value(value.item())
        except (ValueError, TypeError):
            pass
    return value


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            _json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ModelRegistryError("El modelo contiene metadata que no puede versionarse de forma reproducible.", 422) from exc


def _record(row: tuple, columns: tuple[str, ...]) -> dict[str, Any]:
    return {key: _json_value(value) for key, value in zip(columns, row)}


def _check_actor(row: dict[str, Any], actor_id: str, access_level: str | None, *, write: bool = False) -> None:
    if access_level is None:
        raise ModelRegistryError("No tienes acceso a esta empresa.", 403)
    if write and access_level not in {"personal", "admin_empresa", "analista"}:
        raise ModelRegistryError("Tu rol no permite modificar el registro de modelos.", 403)
    if write and str(row["owner_id"]) != actor_id and access_level != "admin_empresa":
        raise ModelRegistryError("Solo el publicador o un administrador empresarial puede modificar este modelo.", 403)


def _model_row(db, model_id: str) -> dict[str, Any] | None:
    row = db.execute(
        """select model_id, scope, owner_id, company_id, source_project_id, name, description, category,
                  status, current_version, source_revision, validation, revision, created_by, created_at,
                  updated_at, archived_at
           from arex_agent.published_models where model_id=%s""",
        (model_id,),
    ).fetchone()
    if not row:
        return None
    return _record(row, (
        "model_id", "scope", "owner_id", "company_id", "source_project_id", "name", "description", "category",
        "status", "current_version", "source_revision", "validation", "revision", "created_by", "created_at",
        "updated_at", "archived_at",
    ))


def _recover_abandoned_validations(db, scope: str) -> None:
    db.execute(
        """update arex_agent.published_models set
             status=case when current_version is null then 'draft' else 'stale' end,
             validation=validation || jsonb_build_object(
                 'recovery_notice','La validación fue interrumpida por el reinicio del servidor.'
             ), revision=revision+1, updated_at=now()
           where scope=%s and status='in_validation' and updated_at < now() - interval '2 minutes'""",
        (scope,),
    )


def get_model(model_id: str, owner_id: str, company_id: str | None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            _recover_abandoned_validations(db, _scope(owner_id, company_id))
            model = _model_row(db, model_id)
            if model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            return model
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def list_models(
    owner_id: str,
    company_id: str | None,
    *,
    search: str | None = None,
    category: str | None = None,
    status: str | None = None,
    published_after: datetime | None = None,
    published_before: datetime | None = None,
    offset: int = 0,
    limit: int = 25,
) -> dict[str, Any]:
    if offset < 0 or offset > 50_000 or not 1 <= limit <= 100:
        raise ModelRegistryError("La paginación solicitada no es válida.", 422)
    if status and status not in {"draft", "in_validation", "validated", "published", "stale", "archived"}:
        raise ModelRegistryError("El filtro de estado no está permitido.", 422)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            _recover_abandoned_validations(db, _scope(owner_id, company_id))
            clauses = ["scope=%s"]
            params: list[Any] = [_scope(owner_id, company_id)]
            if search:
                clauses.append("(name ilike %s or category ilike %s or description ilike %s)")
                term = f"%{search.strip()[:120]}%"
                params.extend((term, term, term))
            if category:
                clauses.append("category=%s")
                params.append(category[:80])
            if status:
                clauses.append("status=%s")
                params.append(status)
            if published_after:
                clauses.append("exists (select 1 from arex_agent.published_model_versions v where v.model_id=m.model_id and v.published_at >= %s)")
                params.append(published_after)
            if published_before:
                clauses.append("exists (select 1 from arex_agent.published_model_versions v where v.model_id=m.model_id and v.published_at < %s)")
                params.append(published_before)
            where = " and ".join(clauses)
            total = db.execute(f"select count(*) from arex_agent.published_models m where {where}", tuple(params)).fetchone()[0]
            rows = db.execute(
                f"""select m.model_id, m.owner_id, m.company_id, m.source_project_id, m.name, m.description,
                           m.category, m.status, m.current_version, m.source_revision, m.validation, m.revision,
                           m.created_by, m.created_at, m.updated_at,
                           (select count(*) from arex_agent.published_model_versions v where v.model_id=m.model_id) as version_count
                    from arex_agent.published_models m where {where}
                    order by m.updated_at desc, m.model_id limit %s offset %s""",
                (*params, limit, offset),
            ).fetchall()
            columns = (
                "model_id", "owner_id", "company_id", "source_project_id", "name", "description", "category",
                "status", "current_version", "source_revision", "validation", "revision", "created_by",
                "created_at", "updated_at", "version_count",
            )
        return {"total": total, "offset": offset, "limit": limit, "items": [_record(row, columns) for row in rows]}
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def create_draft(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    actor_id: str,
    *,
    expected_project_revision: int,
    name: str,
    description: str,
    category: str,
) -> dict[str, Any]:
    snapshot = projects.get_model_registry_project_snapshot(project_id, owner_id, company_id)
    if snapshot["storage_mode"] != "persistent":
        raise ModelRegistryError("Publica únicamente proyectos guardados de forma persistente.", 409)
    if int(snapshot["revision"]) != expected_project_revision:
        raise ModelRegistryError("El proyecto cambió en otra sesión. Recárgalo antes de crear el borrador.", 409)
    if not snapshot["sources"]:
        raise ModelRegistryError("Agrega al menos una fuente antes de preparar el modelo empresarial.", 422)
    model_id = str(uuid4())
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            project = db.execute(
                "select revision from arex_agent.consolidation_projects where id=%s and scope=%s and owner_id=%s for update",
                (project_id, scope, owner_id),
            ).fetchone()
            if not project:
                raise ModelRegistryError("El proyecto persistente no está disponible.", 404)
            if int(project[0]) != expected_project_revision:
                raise ModelRegistryError("El proyecto cambió en otra sesión. Recárgalo antes de crear el borrador.", 409)
            db.execute(
                """insert into arex_agent.published_models
                   (model_id,scope,owner_id,company_id,source_project_id,name,description,category,status,
                    source_revision,created_by)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,'draft',%s,%s)""",
                (model_id, scope, owner_id, company_id, project_id, name, description, category,
                 expected_project_revision, actor_id),
            )
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc
    return get_model(model_id, owner_id, company_id)


def _quality_results(snapshot: dict[str, Any], owner_id: str, company_id: str | None) -> dict[str, Any]:
    rules_by_source: dict[str, list[dict[str, Any]]] = {}
    for rule in snapshot["quality_rules"]:
        if rule.get("active", True) is not False and rule.get("source_id"):
            rules_by_source.setdefault(str(rule["source_id"]), []).append(rule)
    source_results: list[dict[str, Any]] = []
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for source_id, rules in rules_by_source.items():
        try:
            with projects.access_source(snapshot["project_id"], source_id, owner_id, company_id) as (_, frame):
                result = analyze_quality(frame, rules, lambda target_id: _source_frame(
                    snapshot["project_id"], str(target_id), owner_id, company_id,
                ), offset=0, limit=1)
        except (projects.ConsolidationError, TransformationError, KeyError, TypeError) as exc:
            blockers.append({"code": "quality_source_unavailable", "source_id": source_id, "message": str(exc)})
            continue
        failed_rules = [item for item in result["rules"] if not item["passed"]]
        for item in failed_rules:
            finding = {
                "code": "quality_rule_failed", "source_id": source_id,
                "rule_id": item.get("rule_id"), "name": item.get("name"), "failed_rows": item["failed_rows"],
                "severity": item.get("severity", "warning"),
            }
            if item.get("severity") == "blocking":
                blockers.append(finding)
            else:
                warnings.append(finding)
        source_results.append({
            "source_id": source_id, "analysis_mode": result["analysis_mode"], "rows": result["rows"],
            "rules_total": result["rules_total"], "rules_passed": result["rules_passed"],
            "rules_failed": result["rules_failed"], "rules": [
                {key: value for key, value in item.items() if key != "examples"} for item in result["rules"]
            ],
        })
    return {"sources": source_results, "blockers": blockers, "warnings": warnings}


def _source_frame(project_id: str, source_id: str, owner_id: str, company_id: str | None) -> pd.DataFrame:
    with projects.access_source(project_id, source_id, owner_id, company_id) as (_, frame):
        return frame


def build_validation(
    project_id: str,
    owner_id: str,
    company_id: str | None,
) -> dict[str, Any]:
    try:
        snapshot = projects.get_model_registry_project_snapshot(project_id, owner_id, company_id)
    except projects.ConsolidationError as exc:
        raise ModelRegistryError(exc.detail, exc.status_code) from exc
    if snapshot["storage_mode"] != "persistent":
        raise ModelRegistryError("El proyecto debe seguir siendo persistente para publicarse.", 409)

    source_by_id = {item["source_id"]: item for item in snapshot["sources"]}
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not source_by_id:
        blockers.append({"code": "no_sources", "message": "El proyecto no contiene fuentes disponibles."})
    model_tables = snapshot["model"].get("tables", [])
    model_source_ids = [str(item.get("source_id", "")) for item in model_tables]
    if not model_source_ids:
        blockers.append({"code": "model_empty", "message": "Agrega al menos una fuente al Modelador de Datos."})
    if len(model_source_ids) != len(set(model_source_ids)):
        blockers.append({"code": "duplicate_model_table", "message": "El modelo visual repite una misma fuente."})
    for source_id in model_source_ids:
        source = source_by_id.get(source_id)
        if source is None or not source.get("durable", False):
            blockers.append({
                "code": "source_unavailable", "source_id": source_id,
                "message": "La fuente vinculada no existe o no tiene snapshot persistente.",
            })

    try:
        model_report = modeler.validate_model(project_id, owner_id, company_id)
    except (projects.ConsolidationError, ValueError, TypeError) as exc:
        blockers.append({"code": "model_validation_failed", "message": str(exc)})
        model_report = {"findings": [], "summary": {}}
    for finding in model_report.get("findings", []):
        if finding.get("code") == "many_to_many":
            blockers.append({**finding, "message": finding.get("message", "N:N no se admite en publicación.")})
        elif finding.get("code") == "relationship_pending":
            blockers.append({**finding, "severity": "error"})
        elif finding.get("severity") == "error":
            blockers.append(finding)
        elif finding.get("severity") == "warning":
            warnings.append(finding)

    for pipeline in snapshot["pipelines"]:
        if pipeline.get("active", True) is False or not pipeline.get("operations"):
            continue
        if pipeline.get("status") != "completed":
            blockers.append({
                "code": "pipeline_not_completed", "pipeline_id": pipeline.get("pipeline_id"),
                "status": pipeline.get("status", "pending"),
                "message": "Hay una transformación activa sin resultado completado y vigente.",
            })
        execution = pipeline.get("last_execution") or {}
        output_id = execution.get("result_source_id")
        if pipeline.get("status") == "completed" and (
            execution.get("status") != "completed" or not output_id or str(output_id) not in source_by_id
        ):
            blockers.append({
                "code": "pipeline_output_unavailable", "pipeline_id": pipeline.get("pipeline_id"),
                "message": "El resultado de una transformación completada no está disponible en el proyecto.",
            })

    catalog = snapshot["semantic_catalog"]
    try:
        semantic = validate_catalog(catalogue_payload(catalog, snapshot["sources"]), snapshot["sources"])
    except (AnalyticsCatalogError, TypeError, ValueError) as exc:
        blockers.append({"code": "semantic_catalog_invalid", "message": str(exc)})
        semantic = {"tables": [], "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": []}
    if not semantic.get("measures"):
        warnings.append({"code": "no_measures", "message": "El catálogo no declara medidas analíticas."})
    if not semantic.get("dimensions"):
        warnings.append({"code": "no_dimensions", "message": "El catálogo no declara dimensiones analíticas."})

    quality = _quality_results(snapshot, owner_id, company_id)
    blockers.extend(quality["blockers"])
    warnings.extend(quality["warnings"])

    mdm_references: list[dict[str, Any]] = []
    try:
        domains = mdm_storage.list_domains(project_id, owner_id, company_id)
        published_sources = {
            str(item.get("source_id")): item["source_id"]
            for item in snapshot["sources"] if str(item.get("dataset_id", "")).startswith("mdm:")
        }
        for domain in domains:
            publication = mdm_storage.get_publication(project_id, str(domain["domain_id"]), owner_id, company_id)
            if publication and publication.get("source_id") in published_sources:
                reference = {
                    "domain_id": str(domain["domain_id"]), "domain_revision": domain["revision"],
                    "publication_revision": publication["revision"], "source_id": publication["source_id"],
                    "is_current": publication["is_current"],
                }
                mdm_references.append(reference)
                if not publication["is_current"] or publication["domain_revision"] != domain["revision"]:
                    blockers.append({
                        "code": "mdm_publication_stale", "domain_id": reference["domain_id"],
                        "message": "La referencia a datos maestros no corresponde a una publicación vigente.",
                    })
    except mdm_storage.MdmStorageError as exc:
        blockers.append({"code": "mdm_reference_check_failed", "message": exc.detail})

    report = {
        "valid": not blockers,
        "validated_at": _now(),
        "project_id": project_id,
        "project_revision": int(snapshot["revision"]),
        "summary": {
            "sources": len(snapshot["sources"]), "model_tables": len(model_source_ids),
            "relationships": len(snapshot["relationships"]), "pipelines": len(snapshot["pipelines"]),
            "measures": len(semantic.get("measures", [])), "dimensions": len(semantic.get("dimensions", [])),
            "blockers": len(blockers), "warnings": len(warnings),
        },
        "blockers": blockers,
        "warnings": warnings,
        "model_diagnostics": model_report,
        "quality": {key: value for key, value in quality.items() if key not in {"blockers", "warnings"}},
        "mdm_references": mdm_references,
        "module_contracts": ["datos_lineal", "dashboard", "proyectado", "forecasting", "arex_ia"],
    }
    return _json_value(report)


def begin_validation(model_id: str, owner_id: str, company_id: str | None,
                     actor_id: str, expected_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            model = _model_row(db, model_id)
            if model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            access_level = db.execute("select arex_agent.access_level()").fetchone()[0]
            _check_actor(model, actor_id, access_level, write=True)
            if str(model["owner_id"]) != actor_id:
                raise ModelRegistryError("Solo el propietario del proyecto puede validar y publicar sus modelos.", 403)
            if model["validation"].get("origin") == "arex_sales_aggregate":
                raise ModelRegistryError("Este modelo agregado requiere una nueva ejecución aprobada.", 409)
            if int(model["revision"]) != expected_revision:
                raise ModelRegistryError("El borrador cambió en otra sesión; recarga antes de validar.", 409)
            if model["status"] == "archived":
                raise ModelRegistryError("Un modelo archivado no se puede volver a validar.", 409)
            row = db.execute(
                """update arex_agent.published_models set status='in_validation',revision=revision+1,updated_at=now()
                   where model_id=%s and revision=%s returning revision""",
                (model_id, expected_revision),
            ).fetchone()
            if not row:
                raise ModelRegistryError("El modelo cambió antes de iniciar la validación.", 409)
            return {"source_project_id": model["source_project_id"], "previous_status": model["status"],
                    "source_revision": int(model["source_revision"]), "revision": int(row[0]),
                    "current_version": model["current_version"]}
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def finish_validation(model_id: str, owner_id: str, company_id: str | None,
                      *, validation: dict[str, Any], expected_revision: int,
                      previous_status: str, expected_project_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            project = db.execute(
                "select revision from arex_agent.consolidation_projects where id=%s and scope=%s and owner_id=%s",
                (validation["project_id"], _scope(owner_id, company_id), owner_id),
            ).fetchone()
            current_project_revision = int(project[0]) if project else -1
            report = deepcopy(validation)
            if current_project_revision != expected_project_revision:
                report["valid"] = False
                report["blockers"].append({
                    "code": "project_changed_during_validation",
                    "message": "El proyecto cambió durante la validación; vuelve a ejecutarla.",
                })
                report["summary"]["blockers"] = len(report["blockers"])
            status = "validated" if report["valid"] else (
                "stale" if previous_status in {"published", "stale", "validated"} else "draft"
            )
            if status == "stale" and current_project_revision != expected_project_revision:
                report["valid"] = False
            row = db.execute(
                """update arex_agent.published_models set status=%s,source_revision=%s,validation=%s,
                   revision=revision+1,updated_at=now()
                   where model_id=%s and revision=%s and status='in_validation'
                   returning revision,status,source_revision""",
                (status, current_project_revision if current_project_revision >= 0 else expected_project_revision,
                 Jsonb(_json_value(report)), model_id, expected_revision),
            ).fetchone()
            if not row:
                raise ModelRegistryError("El registro cambió durante la validación; recarga el estado.", 409)
            return {"model_id": model_id, "revision": int(row[0]), "status": row[1],
                    "source_revision": int(row[2]), "validation": report}
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def reset_validation(model_id: str, owner_id: str, company_id: str | None,
                     expected_revision: int, previous_status: str) -> None:
    safe_status = previous_status if previous_status in {"draft", "published", "stale", "validated"} else "draft"
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            db.execute(
                """update arex_agent.published_models set status=%s,revision=revision+1,updated_at=now()
                   where model_id=%s and revision=%s and status='in_validation'""",
                (safe_status, model_id, expected_revision),
            )
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def _project_manifest(project_id: str, owner_id: str, company_id: str | None,
                      snapshot: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, bytes, dict[str, Any]]]]:
    from backend.services.consolidation.storage import _snapshot_artifact, semantic_fingerprint

    if len(snapshot["sources"]) > MAX_MODEL_SOURCES:
        raise ModelRegistryError(f"El modelo supera el límite de {MAX_MODEL_SOURCES} fuentes publicables.", 413)
    sources: list[dict[str, Any]] = []
    artifacts: list[tuple[str, bytes, dict[str, Any]]] = []
    total_artifact_bytes = 0
    for source in snapshot["sources"]:
        source_id = str(source["source_id"])
        try:
            with projects.access_source(project_id, source_id, owner_id, company_id) as (source_model, frame):
                artifact, manifest, artifact_format = _snapshot_artifact(frame, prefer_parquet=True)
                if len(artifact) > MAX_MODEL_ARTIFACT_BYTES:
                    raise ModelRegistryError("Una fuente supera el máximo de 64 MiB por artefacto publicado.", 413)
                total_artifact_bytes += len(artifact)
                if total_artifact_bytes > MAX_MODEL_TOTAL_ARTIFACT_BYTES:
                    raise ModelRegistryError("El modelo supera 128 MiB de snapshots; reduzca las fuentes antes de publicar.", 413)
                digest = hashlib.sha256(artifact).hexdigest()
                source_metadata = {
                    "source_id": source_id, "logical_name": source_model.logical_name,
                    "filename": source_model.filename, "source_kind": source_model.source_kind,
                    "version": source_model.version, "rows": len(frame),
                    "columns": [str(column) for column in frame.columns],
                    "project_revision": int(snapshot["revision"]),
                    "dataset_id": source_model.dataset_id, "dataset_version": source_model.dataset_version,
                    "dataset_sha256": digest, "artifact_sha256": digest,
                    "artifact_format": artifact_format, "dtype_manifest": manifest,
                    "semantic_sha256": semantic_fingerprint(frame),
                    "snapshot_created_at": _now(),
                }
                sources.append(source_metadata)
                artifacts.append((digest, artifact, source_metadata))
        except (projects.ConsolidationError, consolidation_storage.ConsolidationStorageError) as exc:
            raise ModelRegistryError(getattr(exc, "detail", str(exc)), getattr(exc, "status_code", 409)) from exc
    semantic = catalogue_payload(snapshot["semantic_catalog"], snapshot["sources"])
    body = {
        "schema_version": 1,
        "project": {
            "project_id": snapshot["project_id"], "name": snapshot["name"],
            "description": snapshot["description"], "revision": snapshot["revision"],
            "created_at": snapshot["created_at"], "updated_at": snapshot["updated_at"],
        },
        "model": snapshot["model"],
        "sources": sources,
        "relationships": snapshot["relationships"],
        "pipelines": snapshot["pipelines"],
        "quality_rules": snapshot["quality_rules"],
        "semantic_catalog": semantic,
        "validation": snapshot.get("validation"),
    }
    return _json_value(body), artifacts


def _store_version(db, scope, *, model_id, owner_id, actor_id, project_id, project_revision,
                   version_id, snapshot, snapshot_hash, validation, artifacts, expected_revision,
                   accept_warnings):
    """Escritura del registro dentro de la transacción que ya comprobó el origen."""
    for digest, artifact, metadata in artifacts:
        db.execute(
            """insert into arex_agent.published_model_artifacts
               (scope,artifact_sha256,created_by,artifact,artifact_metadata)
               values (%s,%s,%s,%s,%s) on conflict (scope,artifact_sha256) do nothing""",
            (scope, digest, actor_id, artifact, Jsonb(_json_value(metadata))),
        )
    db.execute(
        """insert into arex_agent.published_model_versions
           (model_id,version,scope,owner_id,source_project_id,source_revision,snapshot,validation,
            snapshot_sha256,published_by)
           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (model_id, version_id, scope, owner_id, project_id,
         project_revision, Jsonb(_json_value(snapshot)), Jsonb(_json_value(validation)), snapshot_hash, actor_id),
    )
    for source in snapshot["sources"]:
        db.execute(
            """insert into arex_agent.published_model_sources
               (model_id,version,scope,owner_id,source_id,artifact_sha256,source_metadata)
               values (%s,%s,%s,%s,%s,%s,%s)""",
            (model_id, version_id, scope, owner_id, source["source_id"],
             source["artifact_sha256"], Jsonb(_json_value(source))),
        )
    row = db.execute(
        """update arex_agent.published_models set status='published',current_version=%s,
           revision=revision+1,validation=%s,updated_at=now()
           where model_id=%s and revision=%s returning revision""",
        (version_id, Jsonb({**_json_value(validation), "warnings_accepted": bool(accept_warnings)}),
         model_id, expected_revision),
    ).fetchone()
    if not row:
        raise ModelRegistryError("El modelo cambió durante la publicación; no se publicó la versión.", 409)
    return {"model_id": model_id, "version": version_id, "revision": int(row[0]),
            "status": "published", "snapshot_sha256": snapshot_hash, "published_at": _now()}


def publish_model(model_id: str, owner_id: str, company_id: str | None, actor_id: str,
                  *, expected_revision: int, accept_warnings: bool) -> dict[str, Any]:
    model = get_model(model_id, owner_id, company_id)
    if model["status"] != "validated":
        raise ModelRegistryError("El modelo debe superar la validación antes de publicarse.", 409)
    validation = model["validation"]
    if validation.get("warnings") and not accept_warnings:
        raise ModelRegistryError("La validación contiene advertencias; revisa y confirma su aceptación.", 409)
    if int(model["revision"]) != expected_revision:
        raise ModelRegistryError("El modelo cambió en otra sesión. Recarga antes de publicar.", 409)
    project_snapshot = projects.get_model_registry_project_snapshot(
        str(model["source_project_id"]), owner_id, company_id,
    )
    if project_snapshot["storage_mode"] != "persistent" or int(project_snapshot["revision"]) != int(model["source_revision"]):
        raise ModelRegistryError("El proyecto de origen cambió; valida nuevamente antes de publicar.", 409)
    if int(validation.get("project_revision", -1)) != int(model["source_revision"]):
        raise ModelRegistryError("La validación corresponde a otra revisión del proyecto.", 409)
    snapshot, artifacts = _project_manifest(
        str(model["source_project_id"]), owner_id, company_id, project_snapshot,
    )
    new_version = int(model["current_version"] or 0) + 1
    snapshot.update({
        "model_registry": {
            "model_id": model_id, "name": model["name"], "description": model["description"],
            "category": model["category"], "version": new_version,
            "published_at": _now(), "published_by": actor_id,
        },
        "validation": validation,
    })
    snapshot_hash = hashlib.sha256(_canonical_json(snapshot)).hexdigest()
    version_id = new_version
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            current_model = _model_row(db, model_id)
            if current_model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            access_level = db.execute("select arex_agent.access_level()").fetchone()[0]
            _check_actor(current_model, actor_id, access_level, write=True)
            if str(current_model["owner_id"]) != actor_id:
                raise ModelRegistryError("Solo el propietario del proyecto puede publicar una nueva versión.", 403)
            if int(current_model["revision"]) != expected_revision or current_model["status"] != "validated":
                raise ModelRegistryError("El borrador cambió o dejó de estar validado; recarga antes de publicar.", 409)
            project = db.execute(
                "select revision from arex_agent.consolidation_projects where id=%s and scope=%s and owner_id=%s for update",
                (model["source_project_id"], scope, owner_id),
            ).fetchone()
            if not project or int(project[0]) != int(model["source_revision"]):
                raise ModelRegistryError("El proyecto cambió durante la publicación; valida nuevamente.", 409)
            if int(current_model["source_revision"]) != int(project[0]):
                raise ModelRegistryError("La revisión validada del proyecto ya no es vigente.", 409)
            for reference in validation.get("mdm_references", []):
                mdm_state = db.execute(
                    """select d.revision,p.revision,p.is_current,p.source_id::text
                       from arex_agent.mdm_domains d
                       join arex_agent.mdm_publications p
                         on p.project_id=d.project_id and p.domain_id=d.domain_id
                       where d.project_id=%s and d.domain_id=%s""",
                    (model["source_project_id"], reference["domain_id"]),
                ).fetchone()
                if (not mdm_state or int(mdm_state[0]) != int(reference["domain_revision"])
                        or int(mdm_state[1]) != int(reference["publication_revision"])
                        or not mdm_state[2] or mdm_state[3] != reference["source_id"]):
                    raise ModelRegistryError("Una referencia MDM cambió desde la validación; vuelve a validar el modelo.", 409)
            return _store_version(
                db, scope, model_id=model_id, owner_id=current_model["owner_id"], actor_id=actor_id,
                project_id=model["source_project_id"], project_revision=project[0], version_id=version_id,
                snapshot=snapshot, snapshot_hash=snapshot_hash, validation=validation, artifacts=artifacts,
                expected_revision=expected_revision, accept_warnings=accept_warnings,
            )
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def list_versions(model_id: str, owner_id: str, company_id: str | None) -> list[dict[str, Any]]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            if _model_row(db, model_id) is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            rows = db.execute(
                """select version,source_revision,snapshot_sha256,published_by,published_at,validation
                   from arex_agent.published_model_versions where model_id=%s order by version desc""",
                (model_id,),
            ).fetchall()
        return [{"version": row[0], "source_revision": row[1], "snapshot_sha256": row[2],
                 "published_by": str(row[3]), "published_at": row[4].isoformat(), "validation": row[5]}
                for row in rows]
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def get_version(model_id: str, version: int, owner_id: str, company_id: str | None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            model = _model_row(db, model_id)
            if model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            row = db.execute(
                """select snapshot,validation,snapshot_sha256,published_by,published_at
                   from arex_agent.published_model_versions where model_id=%s and version=%s""",
                (model_id, version),
            ).fetchone()
            if not row:
                raise ModelRegistryError("La versión solicitada no está disponible.", 404)
        snapshot, validation, snapshot_sha256, published_by, published_at = row
        if hashlib.sha256(_canonical_json(snapshot)).hexdigest() != snapshot_sha256:
            raise ModelRegistryError("El snapshot publicado no supera la verificación SHA-256.", 409)
        return {"model": model, "version": version, "snapshot": snapshot, "validation": validation,
                "snapshot_sha256": snapshot_sha256, "published_by": str(published_by),
                "published_at": published_at.isoformat()}
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def get_data_context(model_id: str, version: int, owner_id: str, company_id: str | None) -> dict[str, Any]:
    published = get_version(model_id, version, owner_id, company_id)
    snapshot = published["snapshot"]
    semantic = snapshot.get("semantic_catalog", {})
    return {
        "company_id": str(company_id) if company_id else None,
        "authorized_user_id": owner_id,
        "model": {
            "model_id": model_id, "name": published["model"]["name"],
            "category": published["model"]["category"], "version": version,
            "snapshot_sha256": published["snapshot_sha256"],
            "source_project_id": published["model"]["source_project_id"],
            "source_revision": snapshot["project"]["revision"],
        },
        "sources": [
            {key: item.get(key) for key in (
                "source_id", "logical_name", "source_kind", "rows", "columns", "artifact_format",
                "artifact_sha256", "dataset_id", "dataset_version",
            )}
            for item in snapshot.get("sources", [])
        ],
        "relationships": snapshot.get("relationships", []),
        "dimensions": semantic.get("dimensions", []),
        "hierarchies": semantic.get("hierarchies", []),
        "measures": semantic.get("measures", []),
        "access_restrictions": {
            "requires_active_company_membership": bool(company_id),
            "row_access": "server-authorized; source data is not included in this context",
            "max_preview_rows": 100,
        },
    }


def archive_model(model_id: str, owner_id: str, company_id: str | None,
                  actor_id: str, expected_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            model = _model_row(db, model_id)
            if model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            access_level = db.execute("select arex_agent.access_level()").fetchone()[0]
            _check_actor(model, actor_id, access_level, write=True)
            if int(model["revision"]) != expected_revision:
                raise ModelRegistryError("El modelo cambió en otra sesión; recarga antes de archivarlo.", 409)
            if model["status"] == "in_validation":
                raise ModelRegistryError("Espera que termine la validación antes de archivar.", 409)
            row = db.execute(
                """update arex_agent.published_models set status='archived',archived_at=now(),
                   revision=revision+1,updated_at=now() where model_id=%s and revision=%s
                   returning revision,status,archived_at""",
                (model_id, expected_revision),
            ).fetchone()
            if not row:
                raise ModelRegistryError("El modelo cambió durante el archivo.", 409)
        return {"model_id": model_id, "revision": int(row[0]), "status": row[1], "archived_at": row[2].isoformat()}
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc


def get_published_source(model_id: str, version: int, source_id: str,
                         owner_id: str, company_id: str | None) -> tuple[pd.DataFrame, dict[str, Any]]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            model = _model_row(db, model_id)
            if model is None or model["status"] == "archived":
                raise ModelRegistryError("Modelo empresarial no disponible para nuevos consumos.", 404)
            row = db.execute(
                """select s.source_metadata,a.artifact,a.artifact_sha256,a.artifact_metadata
                   from arex_agent.published_model_sources s
                   join arex_agent.published_model_artifacts a
                     on a.scope=s.scope and a.artifact_sha256=s.artifact_sha256
                   where s.model_id=%s and s.version=%s and s.source_id=%s""",
                (model_id, version, source_id),
            ).fetchone()
            if not row:
                raise ModelRegistryError("La fuente no forma parte de esa versión publicada.", 404)
        metadata, artifact, artifact_hash, artifact_metadata = row
        payload = bytes(artifact)
        if hashlib.sha256(payload).hexdigest() != artifact_hash or metadata.get("artifact_sha256") != artifact_hash:
            raise ModelRegistryError("El artefacto publicado no supera la verificación SHA-256.", 409)
        dataframe = consolidation_storage.restore_snapshot(payload, artifact_metadata)
        provenance = {
            "model_id": model_id, "model_name": model["name"], "model_version": version,
            "source_id": source_id, "source_name": metadata.get("logical_name"),
            "source_revision": metadata.get("version"), "project_id": model["source_project_id"],
            "project_revision": metadata.get("project_revision"), "snapshot_sha256": artifact_hash,
            "read_only_origin": True,
        }
        return dataframe, provenance
    except ModelRegistryError:
        raise
    except (postgres_storage.StorageError, consolidation_storage.ConsolidationStorageError) as exc:
        raise ModelRegistryError(getattr(exc, "detail", str(exc)), getattr(exc, "status_code", 503)) from exc


def list_version_sources(model_id: str, version: int, owner_id: str, company_id: str | None) -> list[dict[str, Any]]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            model = _model_row(db, model_id)
            if model is None:
                raise ModelRegistryError("Modelo empresarial no disponible.", 404)
            rows = db.execute(
                """select source_id,source_metadata from arex_agent.published_model_sources
                   where model_id=%s and version=%s order by source_id""",
                (model_id, version),
            ).fetchall()
        return [{"source_id": str(source_id), **metadata} for source_id, metadata in rows]
    except ModelRegistryError:
        raise
    except postgres_storage.StorageError as exc:
        raise ModelRegistryError(str(exc), exc.status_code) from exc
