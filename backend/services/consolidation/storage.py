"""Snapshots binarios y metadatos de proyectos persistentes en PostgreSQL."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import Any
from uuid import UUID

import pandas as pd
from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage as postgres_storage

MIB = 1024 * 1024
MAX_SOURCE_SNAPSHOT_BYTES = 64 * MIB
MAX_PROJECT_SNAPSHOT_BYTES = 128 * MIB
MAX_SNAPSHOT_CELLS = 5_000_000
MAX_PERSISTENT_PROJECTS_PER_USER = 20


class ConsolidationStorageError(ValueError):
    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def enabled() -> bool:
    """Indica si el PostgreSQL privado reutilizable está configurado."""
    try:
        return postgres_storage.enabled()
    except postgres_storage.StorageError as exc:
        raise ConsolidationStorageError(str(exc), exc.status_code) from exc


def _scope(owner_id: str, company_id: str | None) -> str:
    try:
        if company_id:
            return f"company:{UUID(company_id)}"
        return f"user:{UUID(owner_id)}"
    except (ValueError, TypeError) as exc:
        raise ConsolidationStorageError("Identidad o empresa inválida para persistencia.", 403) from exc


def _dtype_manifest(dataframe: pd.DataFrame) -> list[dict[str, str]]:
    manifest = []
    for column in dataframe.columns:
        series = dataframe[column]
        info = {"name": str(column), "dtype": str(series.dtype)}
        # Calamine entrega Timestamp dentro de object. Openpyxl devuelve datetime.
        # Registrar el escalar original mantiene intactas las huellas históricas.
        if series.dtype == object:
            if any(isinstance(value, pd.Timestamp) for value in series.array):
                info["datetime_scalar"] = "timestamp"
            if any(value is pd.NaT for value in series.array):
                info["missing_scalar"] = "NaT"
        manifest.append(info)
    return manifest


def _contains_decimal_values(dataframe: pd.DataFrame) -> bool:
    return any(
        str(dataframe[column].dtype) == "object"
        and any(isinstance(value, Decimal) for value in dataframe[column].array)
        for column in dataframe.columns
    )


def semantic_fingerprint(dataframe: pd.DataFrame) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps({"columns": list(map(str, dataframe.columns)), "dtypes": [str(dataframe[column].dtype) for column in dataframe.columns]}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    for column in dataframe.columns:
        digest.update(b"\x00column\x00")
        for value in dataframe[column].array:
            if isinstance(value, (pd.Timestamp,)):
                value = value.isoformat()
                tag = "timestamp"
            elif isinstance(value, (pd.Timedelta,)):
                value, tag = value.isoformat(), "timedelta"
            elif hasattr(value, "item") and not isinstance(value, (str, bytes)):
                value = value.item()
                tag = type(value).__name__
            else:
                tag = type(value).__name__
            try:
                is_null = bool(pd.isna(value))
            except (TypeError, ValueError):
                is_null = False
            if is_null:
                encoded = b"null"
            elif isinstance(value, float):
                encoded = value.hex().encode("ascii")
            elif isinstance(value, bytes):
                encoded = value.hex().encode("ascii")
            else:
                encoded = str(value).encode("utf-8")
            digest.update(tag.encode("ascii", errors="replace"))
            digest.update(b":")
            digest.update(encoded)
            digest.update(b"\x00")
    return digest.hexdigest()


def _assert_roundtrip(dataframe: pd.DataFrame, restored: pd.DataFrame, manifest: list[dict[str, str]]) -> None:
    if list(map(str, dataframe.columns)) != list(map(str, restored.columns)):
        raise ConsolidationStorageError("El snapshot alteraría los nombres u orden de las columnas.", 422)
    expected_types = {item["name"]: item["dtype"] for item in manifest}
    type_mismatches = [
        f"{column}: {expected_types[str(column)]} → {restored[column].dtype}"
        for column in dataframe.columns
        if str(restored[column].dtype) != expected_types[str(column)]
    ]
    if type_mismatches:
        details = "; ".join(type_mismatches)
        raise ConsolidationStorageError(
            "El snapshot no conserva uno o más tipos de datos; se rechazó una conversión silenciosa. "
            f"Columnas: {details}", 422,
        )
    if semantic_fingerprint(dataframe) != semantic_fingerprint(restored):
        changed = [str(col) for col in dataframe.columns
                   if semantic_fingerprint(dataframe[[col]]) != semantic_fingerprint(restored[[col]])]
        raise ConsolidationStorageError(
            "El snapshot perdería valores o precisión. Revisa las columnas: " + ", ".join(changed[:10]), 422,
        )


def _snapshot_artifact(
    dataframe: pd.DataFrame,
    *,
    prefer_parquet: bool = False,
) -> tuple[bytes, list[dict[str, str]], str]:
    if dataframe.size > MAX_SNAPSHOT_CELLS:
        raise ConsolidationStorageError(
            "La fuente tiene demasiadas celdas para el almacenamiento PostgreSQL actual; reduce su tamaño o usa almacenamiento de objetos.",
            413,
        )
    manifest = _dtype_manifest(dataframe)
    if prefer_parquet:
        try:
            parquet_buffer = BytesIO()
            dataframe.to_parquet(parquet_buffer, index=False, engine="pyarrow")
            payload = parquet_buffer.getvalue()
            if len(payload) <= MAX_SOURCE_SNAPSHOT_BYTES:
                restored = pd.read_parquet(BytesIO(payload), engine="pyarrow")
                restored = _restore_dtypes(restored, manifest)
                _assert_roundtrip(dataframe, restored, manifest)
                return payload, manifest, "parquet"
        except (TypeError, ValueError, OverflowError):
            pass
    export_frame = dataframe.copy(deep=False)
    for column in dataframe.columns:
        dtype = str(dataframe[column].dtype)
        if dtype.startswith("datetime64[") and ", " in dtype:
            export_frame = export_frame.copy(deep=False)
            export_frame[column] = dataframe[column].dt.tz_convert("UTC").dt.tz_localize(None)
    if len(dataframe) > 1_048_575 or len(dataframe.columns) > 16_384:
        raise ConsolidationStorageError("El snapshot XLSX excedería el límite de filas o columnas del formato.", 413)
    if any(
        isinstance(value, str) and len(value) > 32_767
        for column in dataframe.columns for value in dataframe[column].array
    ):
        raise ConsolidationStorageError("Una celda supera el máximo de 32.767 caracteres de XLSX.", 413)
    buffer = BytesIO()
    try:
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            export_frame.to_excel(writer, index=False, sheet_name="AREX_DATA")
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConsolidationStorageError(
            "No se pudo crear el snapshot XLSX de una fuente; revisa fechas, tipos y valores extensos.", 422,
        ) from exc
    payload = buffer.getvalue()
    if len(payload) > MAX_SOURCE_SNAPSHOT_BYTES:
        raise ConsolidationStorageError("El snapshot de una fuente supera el límite persistente de 64 MiB.", 413)
    restored = pd.read_excel(BytesIO(payload), sheet_name="AREX_DATA", dtype=object, engine="openpyxl")
    restored = _restore_dtypes(restored, manifest)
    _assert_roundtrip(dataframe, restored, manifest)
    return payload, manifest, "xlsx"


def _snapshot_bytes(dataframe: pd.DataFrame) -> tuple[bytes, list[dict[str, str]]]:
    payload, manifest, _ = _snapshot_artifact(dataframe)
    return payload, manifest


def _restore_dtypes(dataframe: pd.DataFrame, manifest: list[dict[str, str]]) -> pd.DataFrame:
    for column_info in manifest:
        column = column_info["name"]
        dtype = column_info["dtype"]
        if column not in dataframe.columns:
            continue
        try:
            if dtype == "object" and ("datetime_scalar" in column_info or "missing_scalar" in column_info):
                timestamps = column_info.get("datetime_scalar") == "timestamp"
                nat = column_info.get("missing_scalar") == "NaT"
                dataframe[column] = pd.Series([
                    pd.NaT if nat and pd.api.types.is_scalar(value) and pd.isna(value)
                    else pd.Timestamp(value) if timestamps and isinstance(value, datetime)
                    else value
                    for value in dataframe[column].array
                ], index=dataframe.index, dtype=object)
            elif dtype.startswith("datetime64["):
                values = pd.to_datetime(dataframe[column], errors="coerce", utc=", " in dtype)
                if ", " in dtype:
                    timezone = dtype.split(", ", 1)[1].rstrip("]")
                    if timezone != "UTC":
                        values = values.dt.tz_convert(timezone)
                else:
                    values = values.dt.tz_localize(None)
                dataframe[column] = values
            elif dtype in {"Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64"}:
                dataframe[column] = pd.to_numeric(dataframe[column], errors="coerce").astype(dtype)
            elif dtype in {"int8", "int16", "int32", "int64", "uint8", "uint16", "uint32", "uint64"}:
                numeric = pd.to_numeric(dataframe[column], errors="coerce")
                if not numeric.isna().any():
                    dataframe[column] = numeric.astype(dtype)
            elif dtype in {"float16", "float32", "float64"}:
                dataframe[column] = pd.to_numeric(dataframe[column], errors="coerce").astype(dtype)
            elif dtype in {"Float32", "Float64"}:
                dataframe[column] = pd.to_numeric(dataframe[column], errors="coerce").astype(dtype)
            elif dtype == "boolean":
                dataframe[column] = dataframe[column].astype("boolean")
            elif dtype == "bool" and not dataframe[column].isna().any():
                dataframe[column] = dataframe[column].astype(bool)
            elif dtype == "string":
                dataframe[column] = dataframe[column].astype("string")
            elif dtype == "category":
                dataframe[column] = dataframe[column].astype("category")
        except (TypeError, ValueError, OverflowError):
            # Si el archivo cambió de forma inesperada, conserva lo que Excel pudo leer.
            continue
    return dataframe


def restore_snapshot(payload: bytes, metadata: dict[str, Any]) -> pd.DataFrame:
    expected_artifact_hash = metadata.get("artifact_sha256")
    if expected_artifact_hash and hashlib.sha256(payload).hexdigest() != expected_artifact_hash:
        raise ConsolidationStorageError("El hash del snapshot no coincide; el artefacto puede estar dañado.", 409)
    try:
        if metadata.get("artifact_format", "xlsx") == "parquet":
            dataframe = pd.read_parquet(BytesIO(payload), engine="pyarrow")
        else:
            dataframe = pd.read_excel(BytesIO(payload), sheet_name="AREX_DATA", dtype=object, engine="openpyxl")
    except Exception as exc:
        raise ConsolidationStorageError("El snapshot persistente está dañado o no se puede leer.") from exc
    manifest = metadata.get("dtype_manifest") or []
    dataframe = _restore_dtypes(dataframe, manifest)
    columns = metadata.get("columns") or []
    if len(columns) == len(dataframe.columns):
        dataframe.columns = columns
    expected_semantic_hash = metadata.get("semantic_sha256")
    if expected_semantic_hash and semantic_fingerprint(dataframe) != expected_semantic_hash:
        raise ConsolidationStorageError("El contenido recuperado no coincide con la huella semántica guardada.", 409)
    return dataframe


def _project_values(project) -> tuple[str, str, dict]:
    scope = _scope(project.owner_id, project.company_id)
    metadata = {
        "name": project.name,
        "description": project.description,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "model": getattr(project, "model", {"tables": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}),
        "pipelines": list(getattr(project, "pipelines", {}).values()),
        "quality_rules": getattr(project, "quality_rules", []),
        "semantic_catalog": getattr(project, "semantic_catalog", {
            "tables": [], "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
        }),
    }
    return scope, project.owner_id, metadata


def save_project(project, frames: dict[str, pd.DataFrame], expected_version: int) -> int:
    if not enabled():
        raise ConsolidationStorageError("La persistencia no está configurada. Configura PostgreSQL antes de guardar el proyecto.")
    scope, owner_id, metadata = _project_values(project)
    total_bytes = 0
    artifact_formats: dict[str, str] = {}
    try:
        with postgres_storage.transaction(owner_id, project.company_id, exclusive=True) as (db, _):
            if expected_version == 0:
                existing = db.execute(
                    "select count(*) from arex_agent.consolidation_projects where scope=%s and owner_id=%s",
                    (scope, owner_id),
                ).fetchone()[0]
                if existing >= MAX_PERSISTENT_PROJECTS_PER_USER:
                    raise ConsolidationStorageError("Se alcanzó el límite de proyectos persistentes del usuario.", 429)
                row = db.execute(
                    """insert into arex_agent.consolidation_projects
                       (id, scope, owner_id, company_id, metadata, revision)
                       values (%s, %s, %s, %s, %s, 1)
                       on conflict (id) do nothing returning revision""",
                    (project.project_id, scope, owner_id, project.company_id, Jsonb(metadata)),
                ).fetchone()
                if not row:
                    raise ConsolidationStorageError("El proyecto persistente ya existe o cambió de propietario.", 409)
                revision = row[0]
            else:
                row = db.execute(
                    """update arex_agent.consolidation_projects
                       set metadata=%s, revision=revision+1, updated_at=now()
                       where id=%s and scope=%s and owner_id=%s and revision=%s
                       returning revision""",
                    (Jsonb(metadata), project.project_id, scope, owner_id, expected_version),
                ).fetchone()
                if not row:
                    raise ConsolidationStorageError("El proyecto cambió en otra sesión. Recárgalo antes de guardar.", 409)
                revision = row[0]

            db.execute(
                "delete from arex_agent.consolidation_sources where project_id=%s and scope=%s",
                (project.project_id, scope),
            )
            for source in project.sources.values():
                dataframe = frames.get(source.source_id)
                if dataframe is None:
                    raise ConsolidationStorageError(f"No está disponible la fuente {source.logical_name} para crear el snapshot.", 409)
                try:
                    content, manifest, artifact_format = _snapshot_artifact(
                        dataframe,
                        prefer_parquet=source.source_kind == "derived" or _contains_decimal_values(dataframe),
                    )
                except ConsolidationStorageError as exc:
                    raise ConsolidationStorageError(f"{source.logical_name}: {exc.detail}", exc.status_code) from exc
                artifact_formats[source.source_id] = artifact_format
                total_bytes += len(content)
                if total_bytes > MAX_PROJECT_SNAPSHOT_BYTES:
                    raise ConsolidationStorageError("Los snapshots del proyecto superan el límite persistente de 128 MiB.", 413)
                source_metadata = {
                    "logical_name": source.logical_name,
                    "filename": source.filename,
                    "sheet": source.sheet,
                    "source_kind": source.source_kind,
                    "version": source.version,
                    "rows": source.rows,
                    "columns": list(source.columns),
                    "memory_bytes": source.memory_bytes,
                    "loaded_at": source.loaded_at,
                    "dataset_id": source.dataset_id,
                    "dataset_version": source.dataset_version,
                    "derived_pipeline_id": getattr(source, "derived_pipeline_id", None),
                    "artifact_format": artifact_format,
                    "artifact_sha256": hashlib.sha256(content).hexdigest(),
                    "semantic_sha256": semantic_fingerprint(dataframe),
                    "dtype_manifest": manifest,
                }
                db.execute(
                    """insert into arex_agent.consolidation_sources
                       (source_id, project_id, scope, owner_id, metadata, artifact)
                       values (%s, %s, %s, %s, %s, %s)""",
                    (source.source_id, project.project_id, scope, owner_id, Jsonb(source_metadata), content),
                )
                del content

            db.execute(
                "delete from arex_agent.consolidation_relationships where project_id=%s and scope=%s",
                (project.project_id, scope),
            )
            for relationship in project.relationships.values():
                db.execute(
                    """insert into arex_agent.consolidation_relationships
                       (relationship_id, project_id, scope, owner_id, definition)
                       values (%s, %s, %s, %s, %s)""",
                    (
                        relationship["relationship_id"], project.project_id, scope, owner_id,
                        Jsonb(relationship),
                    ),
                )
            registry_exists = db.execute(
                "select to_regclass('arex_agent.published_models') is not null",
                (),
            ).fetchone()[0]
            if registry_exists:
                db.execute(
                    """update arex_agent.published_models
                       set status='stale', revision=revision+1, updated_at=now()
                       where source_project_id=%s and scope=%s and status in ('published','validated')""",
                    (project.project_id, scope),
                )
        for source_id, artifact_format in artifact_formats.items():
            project_source = project.sources.get(source_id)
            if project_source is not None:
                project_source.snapshot_format = artifact_format
        return int(revision)
    except ConsolidationStorageError:
        raise
    except Exception as exc:
        status_code = getattr(exc, "status_code", 503)
        detail = getattr(exc, "detail", None) or "No se pudo guardar el proyecto en PostgreSQL. Revisa la migración y el acceso multiempresa."
        raise ConsolidationStorageError(detail, status_code) from exc


def update_project_metadata(project, expected_version: int) -> int:
    """Persiste solo la metadata visual/semántica sin volver a serializar snapshots."""
    if not enabled():
        raise ConsolidationStorageError("La persistencia no está configurada. Configura PostgreSQL antes de guardar el modelo.")
    scope, owner_id, metadata = _project_values(project)
    try:
        with postgres_storage.transaction(owner_id, project.company_id, exclusive=True) as (db, _):
            row = db.execute(
                """update arex_agent.consolidation_projects
                   set metadata=%s, revision=revision+1, updated_at=now()
                   where id=%s and scope=%s and owner_id=%s and revision=%s
                   returning revision""",
                (Jsonb(metadata), project.project_id, scope, owner_id, expected_version),
            ).fetchone()
            if not row:
                raise ConsolidationStorageError("El proyecto cambió en otra sesión. Recárgalo antes de guardar el modelo.", 409)
            registry_exists = db.execute(
                "select to_regclass('arex_agent.published_models') is not null",
                (),
            ).fetchone()[0]
            if registry_exists:
                db.execute(
                    """update arex_agent.published_models
                       set status='stale', revision=revision+1, updated_at=now()
                       where source_project_id=%s and scope=%s and status in ('published','validated')""",
                    (project.project_id, scope),
                )
            return int(row[0])
    except ConsolidationStorageError:
        raise
    except Exception as exc:
        status_code = getattr(exc, "status_code", 503)
        detail = getattr(exc, "detail", None) or "No se pudo guardar la configuración del modelo en PostgreSQL."
        raise ConsolidationStorageError(detail, status_code) from exc


def load_project(project_id: str, owner_id: str, company_id: str | None) -> dict | None:
    if not enabled():
        return None
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select metadata, revision from arex_agent.consolidation_projects
                   where id=%s and scope=%s and owner_id=%s""",
                (project_id, scope, owner_id),
            ).fetchone()
            if not row:
                return None
            metadata, revision = row
            source_cursor = db.cursor(name=f"consolidation_sources_{project_id.replace('-', '')}")
            source_cursor.execute(
                """select source_id, metadata, artifact from arex_agent.consolidation_sources
                   where project_id=%s and scope=%s and owner_id=%s order by created_at""",
                (project_id, scope, owner_id),
            )
            sources = []
            while row := source_cursor.fetchone():
                source_id, source_metadata, artifact = row
                dataframe = restore_snapshot(bytes(artifact), source_metadata)
                sources.append({
                    "source_id": str(source_id),
                    "metadata": source_metadata,
                    "dataframe": dataframe,
                })
            source_cursor.close()
            relationship_rows = db.execute(
                """select definition from arex_agent.consolidation_relationships
                   where project_id=%s and scope=%s and owner_id=%s""",
                (project_id, scope, owner_id),
            ).fetchall()
        return {
            "project_id": project_id,
            "owner_id": owner_id,
            "company_id": company_id,
            "metadata": metadata,
            "revision": int(revision),
            "sources": sources,
            "relationships": [definition for (definition,) in relationship_rows],
        }
    except Exception as exc:
        status_code = getattr(exc, "status_code", 503)
        detail = getattr(exc, "detail", None) or "No se pudo recuperar el proyecto desde PostgreSQL."
        raise ConsolidationStorageError(detail, status_code) from exc


def list_projects(owner_id: str, company_id: str | None) -> list[dict]:
    if not enabled():
        return []
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                """select p.id, p.metadata, p.revision,
                          count(s.source_id), coalesce(sum((s.metadata->>'rows')::bigint), 0),
                          coalesce(sum(jsonb_array_length(s.metadata->'columns')), 0)
                   from arex_agent.consolidation_projects p
                   left join arex_agent.consolidation_sources s
                     on s.project_id=p.id and s.scope=p.scope
                   where p.scope=%s and p.owner_id=%s
                   group by p.id, p.metadata, p.revision
                   order by p.updated_at desc""",
                (scope, owner_id),
            ).fetchall()
        return [
            {
                "project_id": str(project_id),
                "name": metadata["name"],
                "description": metadata.get("description", ""),
                "company_id": company_id,
                "state": "draft",
                "storage_mode": "persistent",
                "version": int(revision),
                "source_count": int(source_count),
                "total_rows": int(total_rows),
                "total_columns": int(total_columns),
                "created_at": metadata["created_at"],
                "updated_at": metadata["updated_at"],
                "expires_in_seconds": 0,
            }
            for project_id, metadata, revision, source_count, total_rows, total_columns in rows
        ]
    except Exception as exc:
        status_code = getattr(exc, "status_code", 503)
        detail = getattr(exc, "detail", None) or "No se pudo listar los proyectos persistentes en PostgreSQL."
        raise ConsolidationStorageError(detail, status_code) from exc


def delete_project(project_id: str, owner_id: str, company_id: str, expected_version: int) -> None:
    if not enabled():
        raise ConsolidationStorageError("La persistencia no está configurada.")
    scope = _scope(owner_id, company_id)
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            registry_exists = db.execute(
                "select to_regclass('arex_agent.published_models') is not null",
                (),
            ).fetchone()[0]
            if registry_exists:
                db.execute(
                    """update arex_agent.published_models
                       set status='stale', revision=revision+1, updated_at=now()
                       where source_project_id=%s and scope=%s and status in ('published','validated')""",
                    (project_id, scope),
                )
            row = db.execute(
                """delete from arex_agent.consolidation_projects
                   where id=%s and scope=%s and owner_id=%s and revision=%s returning id""",
                (project_id, scope, owner_id, expected_version),
            ).fetchone()
            if not row:
                raise ConsolidationStorageError("El proyecto cambió o no está disponible.", 409)
    except ConsolidationStorageError:
        raise
    except Exception as exc:
        status_code = getattr(exc, "status_code", 503)
        detail = getattr(exc, "detail", None) or "No se pudo eliminar el proyecto persistente."
        raise ConsolidationStorageError(detail, status_code) from exc