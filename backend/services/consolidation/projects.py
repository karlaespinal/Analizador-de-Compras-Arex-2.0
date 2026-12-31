"""Proyectos temporales y referencias a fuentes autenticadas."""

from __future__ import annotations

import ast
from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from typing import Iterator
from uuid import uuid4

import pandas as pd

from backend.services.consolidation.analytics import semantic as business_semantics
from backend.services.data_sessions import (
    DataSessionError,
    access_data_session,
    get_data_session,
    list_data_sessions,
)

MIB = 1024 * 1024
PROJECT_TTL_SECONDS = 30 * 60
MAX_PROJECTS = 24
MAX_PROJECTS_PER_USER = 4
MAX_SOURCES_PER_PROJECT = 40
MAX_PROJECT_MEMORY_BYTES = 256 * MIB
MAX_TOTAL_MEMORY_BYTES = 768 * MIB
MAX_DATAFRAME_MEMORY_BYTES = 96 * MIB


class ConsolidationError(ValueError):
    """Error controlado para proyectos y fuentes de consolidación."""

    def __init__(self, detail: str, status_code: int = 404) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class ConsolidationSource:
    source_id: str
    logical_name: str
    filename: str
    sheet: str | None
    source_kind: str
    version: str | None
    rows: int
    columns: list[str]
    memory_bytes: int
    loaded_at: str
    dataframe: pd.DataFrame | None = None
    dataset_id: str | None = None
    dataset_version: int | None = None
    derived_pipeline_id: str | None = None
    snapshot_format: str | None = None
    durable: bool = False
    numeric_column_candidates: list[str] | None = None


@dataclass
class ConsolidationProject:
    project_id: str
    owner_id: str
    company_id: str | None
    name: str
    description: str
    created_at: str
    updated_at: str
    expires_at: float
    sources: OrderedDict[str, ConsolidationSource] = field(default_factory=OrderedDict)
    relationships: OrderedDict[str, dict] = field(default_factory=OrderedDict)
    storage_mode: str = "temporary"
    version: int = 0
    model_revision: int = 0
    working_plan_id: str | None = None
    active_readers: int = 0
    model: dict = field(default_factory=lambda: {"tables": [], "viewport": {"x": 0, "y": 0, "zoom": 1}})
    pipelines: OrderedDict[str, dict] = field(default_factory=OrderedDict)
    quality_rules: list[dict] = field(default_factory=list)
    semantic_catalog: dict = field(default_factory=lambda: {
        "tables": [], "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
    })


_projects: OrderedDict[str, ConsolidationProject] = OrderedDict()
_lock = RLock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _memory(dataframe: pd.DataFrame) -> int:
    return int(dataframe.memory_usage(index=True, deep=True).sum())


def _project_memory(project: ConsolidationProject) -> int:
    return sum(
        source.memory_bytes
        for source in project.sources.values()
        if source.dataframe is not None
    )


def _remove_expired(now: float) -> int:
    expired = [
        key for key, project in _projects.items()
        if project.expires_at <= now and not project.active_readers
        and (project.storage_mode == "temporary" or (
            project.version > 0 and not any(
                (item.get("last_execution") or {}).get("status") in {"pending", "running", "cancellation_requested"}
                for item in project.pipelines.values()
            )
        ))
    ]
    for key in expired:
        _projects.pop(key, None)
    return len(expired)


def purge_expired_projects() -> int:
    with _lock:
        return _remove_expired(monotonic())


def _get_project_locked(project_id: str, owner_id: str, company_id: str | None) -> ConsolidationProject:
    _remove_expired(monotonic())
    project = _projects.get(project_id)
    if project is None:
        project = _load_persistent_project(project_id, owner_id, company_id)
        if project is not None:
            _projects[project_id] = project
    if not project or project.owner_id != owner_id or project.company_id != company_id:
        raise ConsolidationError("Proyecto no disponible.")
    # Mutations commit or roll back synchronously under _lock. Eviction only drops the cache.
    project.expires_at = monotonic() + PROJECT_TTL_SECONDS
    _projects.move_to_end(project_id)
    return project


def _project_payload(project: ConsolidationProject) -> dict:
    return {
        "project_id": project.project_id,
        "name": project.name,
        "description": project.description,
        "company_id": project.company_id,
        "state": "draft",
        "storage_mode": project.storage_mode,
        "version": project.version,
        "source_count": len(project.sources),
        "total_rows": sum(source.rows for source in project.sources.values()),
        "total_columns": sum(len(source.columns) for source in project.sources.values()),
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "expires_in_seconds": (
            max(0, int(project.expires_at - monotonic()))
            if project.storage_mode == "temporary" else 0
        ),
    }


def _source_payload(source: ConsolidationSource) -> dict:
    if source.numeric_column_candidates is None and source.dataframe is not None:
        source.numeric_column_candidates = business_semantics.numeric_columns(source.dataframe)
    return {
        "source_id": source.source_id,
        "logical_name": source.logical_name,
        "filename": source.filename,
        "sheet": source.sheet,
        "source_kind": source.source_kind,
        "version": source.version,
        "rows": source.rows,
        "columns": list(source.columns),
        "numeric_columns": list(source.numeric_column_candidates or []),
        "memory_bytes": source.memory_bytes,
        "loaded_at": source.loaded_at,
        "derived_pipeline_id": source.derived_pipeline_id,
        "snapshot_format": source.snapshot_format,
        "durable": source.durable,
    }


def _load_persistent_project(project_id: str, owner_id: str, company_id: str | None) -> ConsolidationProject | None:
    from backend.services.consolidation import storage

    try:
        saved = storage.load_project(project_id, owner_id, company_id)
    except storage.ConsolidationStorageError as exc:
        raise ConsolidationError(exc.detail, exc.status_code) from exc
    if saved is None:
        return None
    metadata = saved["metadata"]
    project = ConsolidationProject(
        project_id=project_id,
        owner_id=owner_id,
        company_id=company_id,
        name=metadata["name"],
        description=metadata.get("description", ""),
        created_at=metadata["created_at"],
        updated_at=metadata["updated_at"],
        expires_at=monotonic() + PROJECT_TTL_SECONDS,
        storage_mode="persistent",
        version=saved["revision"],
        model_revision=saved["revision"],
        model=deepcopy(metadata.get("model") or {"tables": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}),
        pipelines=OrderedDict((str(item["pipeline_id"]), item) for item in metadata.get("pipelines", [])),
        quality_rules=deepcopy(metadata.get("quality_rules", [])),
        semantic_catalog=deepcopy(metadata.get("semantic_catalog") or {
            "tables": [], "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": [],
        }),
    )
    for saved_source in saved["sources"]:
        source_id = saved_source["source_id"]
        source_data = saved_source["metadata"]
        dataframe = saved_source["dataframe"]
        memory_bytes = _memory(dataframe)
        if memory_bytes > MAX_DATAFRAME_MEMORY_BYTES:
            raise ConsolidationError("El snapshot excede el límite de memoria por fuente.", 413)
        source = ConsolidationSource(
            source_id=source_id,
            logical_name=source_data["logical_name"],
            filename=source_data["filename"],
            sheet=source_data.get("sheet"),
            source_kind=source_data["source_kind"],
            version=source_data.get("version"),
            rows=len(dataframe),
            columns=[str(column) for column in dataframe.columns],
            memory_bytes=memory_bytes,
            loaded_at=source_data["loaded_at"],
            dataframe=dataframe,
            dataset_id=source_data.get("dataset_id"),
            dataset_version=source_data.get("dataset_version"),
            derived_pipeline_id=source_data.get("derived_pipeline_id"),
            snapshot_format=source_data.get("artifact_format"),
            durable=True,
            numeric_column_candidates=business_semantics.numeric_columns(dataframe),
        )
        project.sources[source_id] = source
    for relationship in saved["relationships"]:
        project.relationships[relationship["relationship_id"]] = relationship
    total_memory = _project_memory(project)
    if total_memory > MAX_PROJECT_MEMORY_BYTES:
        raise ConsolidationError("Las fuentes persistentes superan el presupuesto de memoria de este proyecto.", 413)
    if sum(_project_memory(item) for item in _projects.values()) + total_memory > MAX_TOTAL_MEMORY_BYTES:
        raise ConsolidationError("No hay memoria disponible para recuperar el proyecto; libera otras fuentes e inténtalo de nuevo.", 503)
    return project


def _persist_mutation(project: ConsolidationProject) -> None:
    if project.storage_mode != "persistent":
        project.model_revision += 1
        return
    from backend.services.consolidation import storage

    frames = {
        source.source_id: source.dataframe
        for source in project.sources.values()
        if source.dataframe is not None
    }
    try:
        project.version = storage.save_project(project, frames, project.version)
    except storage.ConsolidationStorageError as exc:
        raise ConsolidationError(exc.detail, exc.status_code) from exc


def persist_project(project_id: str, owner_id: str, company_id: str | None) -> dict:
    """Guarda una copia recuperable; las fuentes enlazadas se convierten en snapshots propios."""
    from backend.services.consolidation import storage

    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if project.storage_mode == "persistent":
            return _project_payload(project)
        frames = {}
        for source in project.sources.values():
            try:
                with access_source(project_id, source.source_id, owner_id, company_id) as (_, dataframe):
                    frames[source.source_id] = dataframe
            except ConsolidationError:
                raise
        try:
            revision = storage.save_project(project, frames, expected_version=0)
        except storage.ConsolidationStorageError as exc:
            raise ConsolidationError(exc.detail, exc.status_code) from exc
        for source in project.sources.values():
            source.dataframe = frames[source.source_id]
            source.numeric_column_candidates = business_semantics.numeric_columns(source.dataframe)
            source.durable = True
        project.storage_mode = "persistent"
        project.version = revision
        project.model_revision = revision
        project.expires_at = monotonic() + PROJECT_TTL_SECONDS
        return _project_payload(project)


def open_working_copy(
    project_id: str, owner_id: str, company_id: str | None, expected_revision: int,
    storage_mode: str, plan_id: str, frames: dict[str, pd.DataFrame],
    relationships: list[dict], rules: list[dict], pipelines: list[dict],
) -> dict:
    """Registra de una vez un borrador independiente con los resultados ya validados."""
    stamp = _now_iso()
    copied_ids = {sid: str(uuid4()) for sid in frames}
    sizes = {sid: _memory(frame) for sid, frame in frames.items()}
    if any(n > MAX_DATAFRAME_MEMORY_BYTES for n in sizes.values()):
        raise ConsolidationError("Una copia excedería el límite de memoria por fuente.", 413)
    with _lock:
        base = _get_project_locked(project_id, owner_id, company_id)
        revision = base.version if base.storage_mode == "persistent" else base.model_revision
        if (revision != expected_revision or base.storage_mode != storage_mode
                or not set(frames).issubset(base.sources)):
            raise ConsolidationError("Actualiza el proyecto antes de preparar la copia.", 409)
        for item in _projects.values():
            if item.owner_id == owner_id and item.company_id == company_id and item.working_plan_id == plan_id:
                return _project_payload(item)
        _check_project_capacity(owner_id)
        draft = ConsolidationProject(
            project_id=str(uuid4()), owner_id=owner_id, company_id=company_id,
            name=f"Copia IA · {base.name}"[:120],
            description=f"Origen {project_id}, revisión {revision}. Plan F2 {plan_id}.",
            created_at=stamp, updated_at=stamp, expires_at=monotonic() + PROJECT_TTL_SECONDS,
            model_revision=1, working_plan_id=plan_id,
        )
        copies = []
        for index, (sid, frame) in enumerate(frames.items()):
            source = base.sources[sid]
            copies.append(ConsolidationSource(
                source_id=copied_ids[sid], logical_name=source.logical_name, filename=source.filename,
                sheet=source.sheet, source_kind="derived", version=None, dataframe=frame,
                columns=list(source.columns), rows=len(frame), memory_bytes=sizes[sid], loaded_at=stamp,
            ))
            role = "dimension" if index else "fact"
            draft.model["tables"].append(dict(source_id=copied_ids[sid], classification=role, expanded=True,
                                               x=500 if index else 100, y=100 + max(0, index - 1) * 550))
            draft.semantic_catalog["tables"].append(dict(source_id=copied_ids[sid], name=source.logical_name,
                                                           classification=role, grain=""))
        _check_new_sources(draft, copies)
        draft.sources.update((source.source_id, source) for source in copies)
        for rel in relationships:
            rid = str(uuid4())
            draft.relationships[rid] = dict(rel, relationship_id=rid, source_id=copied_ids[rel["source_id"]],
                                             target_id=copied_ids[rel["target_id"]], status="confirmed")
        for rule in rules:
            copy = dict(rule, rule_id=str(uuid4()), source_id=copied_ids[rule["source_id"]])
            if rule.get("target_source_id"):
                copy["target_source_id"] = copied_ids[rule["target_source_id"]]
            draft.quality_rules.append(copy)
        for recipe in pipelines:
            pid = str(uuid4())
            draft.pipelines[pid] = dict(recipe, pipeline_id=pid, schema_version=1, revision=1,
                                        source_ids=[copied_ids[recipe["source_ids"][0]]],
                                        status="pending", updated_at=stamp, last_execution=None)
        _projects[draft.project_id] = draft
        return _project_payload(draft)


def _check_project_capacity(owner_id: str) -> None:
    owned = sum(p.owner_id == owner_id and p.storage_mode == "temporary" for p in _projects.values())
    temporary = sum(p.storage_mode == "temporary" for p in _projects.values())
    if temporary >= MAX_PROJECTS or owned >= MAX_PROJECTS_PER_USER:
        raise ConsolidationError("Se alcanzó el límite de proyectos temporales. Elimina uno e inténtalo de nuevo.", 503)


def create_project(owner_id: str, company_id: str | None, name: str, description: str = "") -> dict:
    now = monotonic()
    with _lock:
        _remove_expired(now)
        _check_project_capacity(owner_id)
        timestamp = _now_iso()
        project = ConsolidationProject(
            project_id=str(uuid4()), owner_id=owner_id, company_id=company_id,
            name=name.strip(), description=description.strip(), created_at=timestamp,
            updated_at=timestamp, expires_at=now + PROJECT_TTL_SECONDS,
        )
        _projects[project.project_id] = project
        return _project_payload(project)


def list_projects(owner_id: str, company_id: str | None) -> list[dict]:
    from backend.services.consolidation import storage

    with _lock:
        _remove_expired(monotonic())
        projects = [
            _project_payload(project)
            for project in reversed(_projects.values())
            if project.owner_id == owner_id and project.company_id == company_id
        ]
    try:
        persisted = storage.list_projects(owner_id, company_id)
    except storage.ConsolidationStorageError as exc:
        raise ConsolidationError(exc.detail, exc.status_code) from exc
    by_id = {project["project_id"]: project for project in persisted}
    by_id.update({project["project_id"]: project for project in projects})
    return list(by_id.values())


def get_project(project_id: str, owner_id: str, company_id: str | None) -> dict:
    with _lock:
        return _project_payload(_get_project_locked(project_id, owner_id, company_id))


def publish_master_data_source(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    *,
    source_id: str | None,
    logical_name: str,
    dataframe: pd.DataFrame,
    version: str,
) -> dict:
    """Publica/reemplaza una fuente derivada MDM sin modificar sus entradas originales."""
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if project.storage_mode != "persistent":
            raise ConsolidationError("Publica el proyecto como persistente antes de publicar un maestro de datos.", 409)
        if len(dataframe) > 100_000:
            raise ConsolidationError("El dataset maestro supera el límite de publicación de 100.000 filas.", 413)
        memory_bytes = _memory(dataframe)
        if memory_bytes > MAX_DATAFRAME_MEMORY_BYTES:
            raise ConsolidationError("El dataset maestro supera el límite de memoria por fuente.", 413)
        source_id = source_id or str(uuid4())
        existing = project.sources.get(source_id)
        if existing and existing.source_kind != "derived":
            raise ConsolidationError("El identificador de publicación apunta a una fuente original protegida.", 409)
        if not existing and len(project.sources) >= MAX_SOURCES_PER_PROJECT:
            raise ConsolidationError("El proyecto alcanzó el límite de fuentes persistentes.", 429)
        name = logical_name.strip()
        if not name or any(item.logical_name.casefold() == name.casefold() for item in project.sources.values() if item.source_id != source_id):
            raise ConsolidationError("El nombre del dataset maestro está vacío o ya existe en el proyecto.", 409)
        previous = existing
        old_updated_at = project.updated_at
        source = ConsolidationSource(
            source_id=source_id,
            logical_name=name,
            filename=f"{name}.parquet",
            sheet=None,
            source_kind="derived",
            version=version,
            rows=len(dataframe),
            columns=[str(column) for column in dataframe.columns],
            memory_bytes=memory_bytes,
            loaded_at=_now_iso(),
            dataframe=dataframe.copy(deep=True),
            dataset_id=f"mdm:{source_id}",
            dataset_version=existing.dataset_version + 1 if existing and existing.dataset_version else 1,
            derived_pipeline_id=None,
            durable=True,
        )
        project.sources[source_id] = source
        total_project_memory = _project_memory(project)
        other_projects_memory = sum(_project_memory(item) for item in _projects.values() if item.project_id != project_id)
        if total_project_memory > MAX_PROJECT_MEMORY_BYTES or other_projects_memory + total_project_memory > MAX_TOTAL_MEMORY_BYTES:
            if previous is None:
                project.sources.pop(source_id, None)
            else:
                project.sources[source_id] = previous
            raise ConsolidationError("No hay memoria disponible para publicar el dataset maestro.", 503)
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            if previous is None:
                project.sources.pop(source_id, None)
            else:
                project.sources[source_id] = previous
            project.updated_at = old_updated_at
            raise
        return _source_payload(source)


def remove_master_data_source(project_id: str, owner_id: str, company_id: str | None,
                              source_id: str, expected_dataset_version: int) -> bool:
    """Compensa una publicación MDM no confirmada sin tocar fuentes originales."""
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        source = project.sources.get(source_id)
        if (source is None or source.source_kind != "derived" or source.dataset_id != f"mdm:{source_id}"
                or source.dataset_version != expected_dataset_version):
            return False
        old_updated_at = project.updated_at
        project.sources.pop(source_id)
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.sources[source_id] = source
            project.updated_at = old_updated_at
            raise
        return True


def get_model_configuration(project_id: str, owner_id: str, company_id: str | None) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        return {
            "project_id": project.project_id,
            "revision": project.version if project.storage_mode == "persistent" else project.model_revision,
            "model": deepcopy(project.model),
        }


def get_model_registry_project_snapshot(project_id: str, owner_id: str, company_id: str | None) -> dict:
    """Copia la configuración y las revisiones en memoria para validar una publicación."""
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        return {
            "project_id": project.project_id,
            "owner_id": project.owner_id,
            "company_id": project.company_id,
            "name": project.name,
            "description": project.description,
            "storage_mode": project.storage_mode,
            "revision": project.version if project.storage_mode == "persistent" else project.model_revision,
            "created_at": project.created_at,
            "updated_at": project.updated_at,
            "model": deepcopy(project.model),
            "sources": [_source_payload(source) for source in project.sources.values()],
            "relationships": deepcopy(list(project.relationships.values())),
            "pipelines": deepcopy(list(project.pipelines.values())),
            "quality_rules": deepcopy(project.quality_rules),
            "semantic_catalog": deepcopy(project.semantic_catalog),
        }


def update_model_configuration(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    model: dict,
    expected_revision: int,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if expected_revision != current_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de guardar el modelo.", 409)
        previous_model, previous_updated_at, previous_version = (
            deepcopy(project.model), project.updated_at, project.version,
        )
        project.model = deepcopy(model)
        project.updated_at = _now_iso()
        if project.storage_mode == "persistent":
            from backend.services.consolidation import storage

            try:
                project.version = storage.update_project_metadata(project, expected_version=expected_revision)
                project.model_revision = project.version
            except storage.ConsolidationStorageError as exc:
                project.model, project.updated_at, project.version = previous_model, previous_updated_at, previous_version
                raise ConsolidationError(exc.detail, exc.status_code) from exc
        else:
            project.model_revision += 1
        return {
            "project_id": project.project_id,
            "revision": project.version if project.storage_mode == "persistent" else project.model_revision,
            "model": deepcopy(project.model),
        }


def update_project(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    *,
    name: str | None = None,
    description: str | None = None,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        previous_name, previous_description, previous_updated_at = project.name, project.description, project.updated_at
        if name is not None:
            project.name = name.strip()
        if description is not None:
            project.description = description.strip()
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.name, project.description, project.updated_at = previous_name, previous_description, previous_updated_at
            raise
        return _project_payload(project)


def delete_project(project_id: str, owner_id: str, company_id: str | None) -> None:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if project.storage_mode == "persistent":
            from backend.services.consolidation import storage

            try:
                storage.delete_project(project.project_id, owner_id, company_id, project.version)
            except storage.ConsolidationStorageError as exc:
                raise ConsolidationError(exc.detail, exc.status_code) from exc
        _projects.pop(project.project_id, None)


def list_data_lineal_sources(owner_id: str, company_id: str | None) -> list[dict]:
    sources = []
    for metadata in list_data_sessions(owner_id):
        try:
            with access_data_session(metadata["dataset_id"], owner_id, company_id=company_id) as session:
                if (session.provenance or {}).get("google_data") or (session.provenance or {}).get("drive"):
                    continue
                dataframe = session.dataframe
                sources.append({
                    "dataset_id": session.dataset_id,
                    "filename": session.filename,
                    "rows": len(dataframe),
                    "columns": [str(column) for column in dataframe.columns],
                    "version": session.edit_version,
                    "has_original": session.original_dataframe is not None,
                    "memory_bytes": session.memory_bytes,
                })
        except DataSessionError:
            continue
    return sources


def add_data_lineal_source(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    dataset_id: str,
    logical_name: str,
    version: str,
) -> dict:
    try:
        session = get_data_session(dataset_id, owner_id)
    except DataSessionError as exc:
        raise ConsolidationError(exc.detail, exc.status_code) from exc
    if session.company_id != company_id:
        raise ConsolidationError("La fuente no está disponible en este contexto empresarial.")
    if (session.provenance or {}).get("google_data") or (session.provenance or {}).get("drive"):
        raise ConsolidationError("Esta fuente de Google requiere trazabilidad antes de incorporarla a Consolidación.",403)
    dataframe = session.dataframe
    if version == "original" and session.original_dataframe is not None:
        dataframe = session.original_dataframe
    memory_bytes = _memory(dataframe)
    source = ConsolidationSource(
        source_id=str(uuid4()), logical_name=logical_name.strip(), filename=session.filename,
        sheet=None, source_kind="data-lineal", version=version,
        rows=len(dataframe), columns=[str(column) for column in dataframe.columns],
        memory_bytes=memory_bytes, loaded_at=_now_iso(), dataset_id=session.dataset_id,
        dataset_version=session.edit_version, numeric_column_candidates=business_semantics.numeric_columns(dataframe),
    )
    if memory_bytes > MAX_DATAFRAME_MEMORY_BYTES:
        raise ConsolidationError("La fuente supera el límite de tamaño permitido.", 413)
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        _check_new_sources(project, [source])
        previous_updated_at = project.updated_at
        project.sources[source.source_id] = source
        project.updated_at = _now_iso()
        if project.storage_mode == "persistent":
            source.dataframe = dataframe
            source.numeric_column_candidates = business_semantics.numeric_columns(dataframe)
            source.durable = True
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.sources.pop(source.source_id, None)
            project.updated_at = previous_updated_at
            raise
        return _source_payload(source)


def _check_new_sources(project: ConsolidationProject, sources: list[ConsolidationSource]) -> None:
    if len(project.sources) + len(sources) > MAX_SOURCES_PER_PROJECT:
        raise ConsolidationError(f"Cada proyecto admite hasta {MAX_SOURCES_PER_PROJECT} fuentes y hojas.", 413)
    names = [source.logical_name.casefold() for source in project.sources.values()]
    names.extend(source.logical_name.casefold() for source in sources)
    if len(names) != len(set(names)):
        raise ConsolidationError("Los nombres lógicos deben ser únicos dentro del proyecto.", 422)
    added_memory = sum(source.memory_bytes for source in sources if source.dataframe is not None)
    project_memory = _project_memory(project) + added_memory
    total_memory = sum(_project_memory(item) for item in _projects.values()) + added_memory
    if project_memory > MAX_PROJECT_MEMORY_BYTES or total_memory > MAX_TOTAL_MEMORY_BYTES:
        raise ConsolidationError("La carga superaría el presupuesto de memoria de Consolidación.", 413)


def add_uploaded_sources(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    entries: list[tuple[str, str | None, str, pd.DataFrame]],
) -> list[dict]:
    prepared = []
    for filename, sheet, logical_name, dataframe in entries:
        memory_bytes = _memory(dataframe)
        if memory_bytes > MAX_DATAFRAME_MEMORY_BYTES:
            raise ConsolidationError("Una fuente supera el límite de 96 MiB en memoria.", 413)
        prepared.append(ConsolidationSource(
            source_id=str(uuid4()), logical_name=logical_name.strip(), filename=filename,
            sheet=sheet, source_kind="upload", version=None,
            rows=len(dataframe), columns=[str(column) for column in dataframe.columns],
            memory_bytes=memory_bytes, loaded_at=_now_iso(), dataframe=dataframe,
        ))
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        _check_new_sources(project, prepared)
        previous_updated_at = project.updated_at
        project.sources.update((source.source_id, source) for source in prepared)
        project.updated_at = _now_iso()
        if project.storage_mode == "persistent":
            for source in prepared:
                source.durable = True
        try:
            _persist_mutation(project)
        except ConsolidationError:
            for source in prepared:
                project.sources.pop(source.source_id, None)
            project.updated_at = previous_updated_at
            raise
        return [_source_payload(source) for source in prepared]


def list_project_sources(project_id: str, owner_id: str, company_id: str | None) -> list[dict]:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        return [_source_payload(source) for source in project.sources.values()]


def delete_source(project_id: str, source_id: str, owner_id: str, company_id: str | None) -> None:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if source_id not in project.sources:
            raise ConsolidationError("Fuente no disponible.")
        previous_updated_at = project.updated_at
        previous_semantic_catalog = deepcopy(project.semantic_catalog)
        previous_pipelines = deepcopy(project.pipelines)
        source = project.sources.pop(source_id)
        catalog = project.semantic_catalog
        removed_dimensions = {
            item["dimension_id"] for item in catalog.get("dimensions", []) if item.get("source_id") == source_id
        }
        catalog["dimensions"] = [item for item in catalog.get("dimensions", []) if item.get("source_id") != source_id]
        catalog["tables"] = [item for item in catalog.get("tables", []) if item.get("source_id") != source_id]
        removed_measures = {
            item["measure_id"] for item in catalog.get("measures", []) if item.get("source_id") == source_id
        }
        changed = True
        while changed:
            changed = False
            for item in catalog.get("measures", []):
                if item.get("measure_id") not in removed_measures and removed_measures.intersection(item.get("dependencies", [])):
                    removed_measures.add(item["measure_id"])
                    changed = True
        catalog["measures"] = [item for item in catalog.get("measures", []) if item.get("measure_id") not in removed_measures]
        catalog["hierarchies"] = [
            item for item in catalog.get("hierarchies", []) if not removed_dimensions.intersection(item.get("levels", []))
        ]
        if (catalog.get("calendar") or {}).get("source_id") == source_id:
            catalog["calendar"] = None
        catalog["saved_queries"] = [
            item for item in catalog.get("saved_queries", [])
            if not removed_measures.intersection(item.get("query", {}).get("measure_ids", []))
            and not removed_dimensions.intersection(item.get("query", {}).get("dimension_ids", []))
            and not removed_dimensions.intersection(
                filter_item.get("dimension_id") for filter_item in (item.get("query", {}).get("filters", []) or [])
            )
        ]
        affected = {
            key: relationship for key, relationship in project.relationships.items()
            if source_id in {relationship["source_id"], relationship["target_id"]}
        }
        for key in affected:
            project.relationships.pop(key, None)
        invalidated_pipelines = {
            pipeline_id for pipeline_id, pipeline in project.pipelines.items()
            if source_id in pipeline.get("source_ids", [])
        }
        if source.derived_pipeline_id in project.pipelines:
            invalidated_pipelines.add(source.derived_pipeline_id)
        pending = list(invalidated_pipelines)
        while pending:
            changed_id = pending.pop()
            for pipeline_id, pipeline in project.pipelines.items():
                if changed_id in pipeline.get("depends_on", []) and pipeline_id not in invalidated_pipelines:
                    invalidated_pipelines.add(pipeline_id)
                    pending.append(pipeline_id)
        for pipeline_id in invalidated_pipelines:
            pipeline = project.pipelines[pipeline_id]
            if pipeline.get("last_run_source_id") == source_id:
                for key in ("last_run_source_id", "last_run_rows", "last_run_columns", "last_run_at", "last_run_revision"):
                    pipeline.pop(key, None)
            if pipeline.get("status") not in {"running", "cancellation_requested"}:
                pipeline["status"] = "stale" if pipeline.get("last_run_source_id") else "pending"
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.sources[source_id] = source
            project.semantic_catalog = previous_semantic_catalog
            project.relationships.update(affected)
            project.pipelines = previous_pipelines
            project.updated_at = previous_updated_at
            raise


@contextmanager
def access_source(
    project_id: str,
    source_id: str,
    owner_id: str,
    company_id: str | None,
) -> Iterator[tuple[ConsolidationSource, pd.DataFrame]]:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        source = project.sources.get(source_id)
        if source is None:
            raise ConsolidationError("Fuente no disponible.")
        project.active_readers += 1
    try:
        if source.dataframe is not None:
            yield source, source.dataframe
        elif source.source_kind == "data-lineal":
            try:
                with access_data_session(source.dataset_id or "", owner_id, company_id=company_id) as session:
                    if session.edit_version != source.dataset_version:
                        raise ConsolidationError(
                            "La fuente de Datos Lineal cambió desde que se importó. Vuelve a agregarla para actualizarla.", 409,
                        )
                    dataframe = session.dataframe
                    if source.version == "original" and session.original_dataframe is not None:
                        dataframe = session.original_dataframe
                    yield source, dataframe
            except DataSessionError as exc:
                raise ConsolidationError(exc.detail, exc.status_code) from exc
        else:
            raise ConsolidationError("La fuente temporal ya no está disponible.")
    finally:
        with _lock:
            project.active_readers -= 1
            project.expires_at = monotonic() + PROJECT_TTL_SECONDS


def store_relationships(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    relationships: list[dict],
) -> list[dict]:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        original = project.relationships.copy()
        for relationship in relationships:
            same_manual = next((
                current for current in project.relationships.values()
                if current["created_by"] == "manual"
                and current["source_id"] == relationship["source_id"]
                and current["source_columns"] == relationship["source_columns"]
                and current["target_id"] == relationship["target_id"]
                and current["target_columns"] == relationship["target_columns"]
            ), None)
            if same_manual:
                continue
            current = project.relationships.get(relationship["relationship_id"])
            if current:
                if current["created_by"] == "manual":
                    continue
                relationship = {**relationship, "status": current["status"],
                                "filter_direction": current["filter_direction"]}
            project.relationships[relationship["relationship_id"]] = relationship
        previous_updated_at = project.updated_at
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.relationships = original
            project.updated_at = previous_updated_at
            raise
        return list(project.relationships.values())


def create_relationship(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    relationship: dict,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if relationship["source_id"] not in project.sources or relationship["target_id"] not in project.sources:
            raise ConsolidationError("Una de las fuentes de la relación ya no está disponible.")
        if relationship["relationship_id"] in project.relationships:
            raise ConsolidationError("La relación ya existe en este proyecto.", 409)
        if any(
            current["source_id"] == relationship["source_id"]
            and current["source_columns"] == relationship["source_columns"]
            and current["target_id"] == relationship["target_id"]
            and current["target_columns"] == relationship["target_columns"]
            for current in project.relationships.values()
        ):
            raise ConsolidationError("Ya existe una relación con las mismas claves y dirección.", 409)
        previous_updated_at = project.updated_at
        project.relationships[relationship["relationship_id"]] = relationship
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.relationships.pop(relationship["relationship_id"], None)
            project.updated_at = previous_updated_at
            raise
        return relationship


def update_relationship_status(
    project_id: str,
    relationship_id: str,
    owner_id: str,
    company_id: str | None,
    status: str,
    validation: dict | None = None,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        relationship = project.relationships.get(relationship_id)
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        if status == "confirmed":
            if relationship["validation_state"] != "full":
                raise ConsolidationError("La sugerencia procede de una muestra; valida todas las filas antes de confirmarla.", 409)
            if not validation or not validation["valid"]:
                raise ConsolidationError("La relación no supera la validación de claves y cardinalidad.", 409)
            if relationship["created_by"] == "automatic" and relationship["confidence"] < 50:
                raise ConsolidationError("La confianza es inferior al umbral de recomendación; crea y valida la relación manualmente si existe contexto adicional.", 409)
            if relationship["created_by"] == "automatic" and relationship["evidence"].get("semantic_compatibility", 0) <= 0:
                raise ConsolidationError("El significado semántico es contradictorio; la sugerencia automática no puede confirmarse.", 409)
        previous = relationship.copy()
        previous_updated_at = project.updated_at
        relationship.update(validation or {})
        if validation:
            relationship["validation_state"] = "full"
        relationship["status"] = status
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.relationships[relationship_id] = previous
            project.updated_at = previous_updated_at
            raise
        return relationship


def update_relationship_filter_direction(
    project_id: str,
    relationship_id: str,
    owner_id: str,
    company_id: str | None,
    filter_direction: str,
    updates: dict | None = None,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        relationship = project.relationships.get(relationship_id)
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        next_definition = {**relationship, **(updates or {}), "filter_direction": filter_direction}
        if any(other_id != relationship_id and all(
            other[key] == next_definition[key] for key in ("source_id", "source_columns", "target_id", "target_columns")
        ) for other_id, other in project.relationships.items()):
            raise ConsolidationError("Ya existe una relación con las mismas claves y dirección.", 409)
        if filter_direction == "both" and next_definition.get("cardinality") != "1:1":
            raise ConsolidationError(
                "El filtrado bidireccional solo se declara en relaciones 1:1 en esta fase; la propagación no está implementada.",
                422,
            )
        previous = relationship.copy()
        previous_updated_at = project.updated_at
        relationship.update(next_definition)
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.relationships[relationship_id] = previous
            project.updated_at = previous_updated_at
            raise
        return relationship


def remove_relationship(
    project_id: str,
    relationship_id: str,
    owner_id: str,
    company_id: str | None,
) -> None:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        relationship = project.relationships.pop(relationship_id, None)
        if relationship is None:
            raise ConsolidationError("Relación no disponible.")
        previous_updated_at = project.updated_at
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.relationships[relationship_id] = relationship
            project.updated_at = previous_updated_at
            raise


def list_project_relationships(project_id: str, owner_id: str, company_id: str | None) -> list[dict]:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        return list(project.relationships.values())


def get_processing_configuration(project_id: str, owner_id: str, company_id: str | None) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        return {
            "project_id": project.project_id,
            "revision": project.version if project.storage_mode == "persistent" else project.model_revision,
            "pipelines": deepcopy(list(project.pipelines.values())),
            "quality_rules": deepcopy(project.quality_rules),
        }


def get_semantic_catalog(project_id: str, owner_id: str, company_id: str | None) -> dict:
    from backend.services.consolidation.analytics.catalog import catalogue_payload

    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        sources = [_source_payload(source) for source in project.sources.values()]
        return {
            "project_id": project.project_id,
            "revision": project.version if project.storage_mode == "persistent" else project.model_revision,
            "catalog": catalogue_payload(project.semantic_catalog, sources),
        }


def save_semantic_catalog(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    catalog: dict,
    expected_revision: int,
    allow_governance_updates: bool = False,
) -> dict:
    from backend.services.consolidation.analytics.catalog import AnalyticsCatalogError, validate_catalog

    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        sources = [_source_payload(source) for source in project.sources.values()]
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if expected_revision != current_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de guardar el catálogo.", 409)
        if not allow_governance_updates:
            _assert_governed_measures_unchanged(project, sources, catalog)
        try:
            validated = validate_catalog(catalog, sources)
        except AnalyticsCatalogError as exc:
            raise ConsolidationError(str(exc), 422) from exc
        previous, previous_updated_at = deepcopy(project.semantic_catalog), project.updated_at
        project.semantic_catalog = validated
        project.updated_at = _now_iso()
        try:
            revision = _persist_processing_metadata(project, expected_revision)
        except ConsolidationError:
            project.semantic_catalog, project.updated_at = previous, previous_updated_at
            raise
        return {"revision": revision, "catalog": deepcopy(validated)}


def _assert_governed_measures_unchanged(project: ConsolidationProject, sources: list[dict], catalog: dict) -> None:
    from backend.services.consolidation.analytics.catalog import catalogue_payload

    protected = {
        item["measure_id"]: item for item in catalogue_payload(project.semantic_catalog, sources)["measures"]
        if item.get("governance") is not None
    }
    proposed = {str(item.get("measure_id")): item for item in catalog.get("measures", [])
                if isinstance(item, dict) and item.get("governance") is not None}
    protected_fields = (
        "name", "description", "expression", "source_id", "unit", "currency",
        "aggregation_type", "active", "governance",
    )
    if any(
        identifier not in proposed or any(
            proposed[identifier].get(field) != existing.get(field) for field in protected_fields
        )
        for identifier, existing in protected.items()
    ) or any(identifier not in protected for identifier in proposed):
        raise ConsolidationError(
            "Las medidas AREX aprobadas solo se pueden cambiar mediante sus operaciones versionadas.", 409,
        )


def validate_semantic_catalog_governance(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    catalog: dict,
    expected_revision: int,
) -> None:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if expected_revision != current_revision:
            raise ConsolidationError("El catálogo cambió; recarga antes de guardar.", 409)
        _assert_governed_measures_unchanged(
            project, [_source_payload(source) for source in project.sources.values()], catalog,
        )


def _approved_expression(expression: str, identifiers: dict[str, str]) -> str:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ConsolidationError("La expresión declarativa de la medida no es válida.", 422) from exc

    class MeasureReferenceMapper(ast.NodeTransformer):
        def visit_Call(self, node):
            self.generic_visit(node)
            if (isinstance(node.func, ast.Name) and node.func.id.upper() == "MEASURE"
                    and len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                node.args[0].value = identifiers.get(node.args[0].value, node.args[0].value)
            return node

    return ast.unparse(MeasureReferenceMapper().visit(tree))


def _measure_version_snapshot(measure: dict, governance: dict) -> dict:
    return {
        "version": governance["version"],
        "name": measure["name"],
        "description": measure.get("description", ""),
        "business_definition": governance["business_definition"],
        "expression": measure["expression"],
        "source_id": measure["source_id"],
        "unit": measure.get("unit", ""),
        "currency": measure.get("currency", ""),
        "aggregation_type": measure.get("aggregation_type", "additive"),
        "semi_additive": deepcopy(measure.get("semi_additive")),
        "approved_by": governance["approved_by"],
        "approved_at": governance["approved_at"],
        "model_revision": governance["model_revision"],
        "source_versions": deepcopy(governance.get("source_versions", {})),
    }


def _measure_source_versions(source: ConsolidationSource) -> dict[str, str]:
    return {
        source.source_id: "|".join((source.version or "", str(source.dataset_version or ""), source.loaded_at)),
    }


def approve_semantic_measures(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    measures: list[dict],
    expected_revision: int,
) -> dict:
    """Persist explicitly approved AREX measure definitions with stable ids and version history."""
    from backend.services.consolidation.analytics.catalog import catalogue_payload

    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if expected_revision != current_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de aprobar medidas.", 409)
        sources = [_source_payload(source) for source in project.sources.values()]
        catalog = catalogue_payload(project.semantic_catalog, sources)
        by_id = {item["measure_id"]: item for item in catalog["measures"]}
        source_by_id = {source.source_id: source for source in project.sources.values()}
        temporary_ids = [item.get("temporary_measure_id") for item in measures if item.get("temporary_measure_id")]
        if len(temporary_ids) != len(set(temporary_ids)):
            raise ConsolidationError("La solicitud repite una medida temporal.", 422)
        if len({item.get("measure_id") for item in measures if item.get("measure_id")}) != sum(
            item.get("measure_id") is not None for item in measures
        ):
            raise ConsolidationError("La solicitud repite una medida persistente.", 422)
        stable_ids = {temporary_id: uuid4().hex for temporary_id in temporary_ids}
        approved_at = _now_iso()
        updated_items = []

        for item in measures:
            source = source_by_id.get(item["source_id"])
            if source is None:
                raise ConsolidationError("La medida referencia una fuente que no pertenece a este proyecto.", 422)
            measure_id = stable_ids.get(item.get("temporary_measure_id"), item.get("measure_id"))
            existing = by_id.get(measure_id)
            if item.get("measure_id"):
                if (existing is None or existing.get("governance") is None
                        or existing["governance"]["lifecycle_status"] != "active"):
                    raise ConsolidationError("Solo se pueden versionar medidas AREX aprobadas y activas.", 409)
                governance = existing["governance"]
                if item["expected_measure_version"] != governance["version"]:
                    raise ConsolidationError("La medida cambió en otra sesión; recarga antes de versionarla.", 409)
                history = [*governance.get("history", []), _measure_version_snapshot(existing, governance)][-20:]
                version = governance["version"] + 1
            else:
                history = []
                version = 1

            expression = _approved_expression(item["expression"], stable_ids)
            next_measure = {
                "measure_id": measure_id,
                "name": item["name"],
                "description": item["description"],
                "category": "AREX aprobado",
                "expression": expression,
                "source_id": item["source_id"],
                "result_type": "number",
                "aggregation_type": item["aggregation_type"],
                "unit": item["unit"],
                "currency": item["currency"].upper(),
                "semi_additive": item.get("semi_additive"),
                "format": "number",
                "decimals": 2,
                "null_policy": "ignore",
                "active": True,
                "governance": {
                    "approval_status": "approved",
                    "lifecycle_status": "active",
                    "version": version,
                    "business_definition": item["business_definition"],
                    "approved_by": owner_id,
                    "approved_at": approved_at,
                    "model_revision": expected_revision,
                    "source_versions": _measure_source_versions(source),
                    "reconciliation_status": "not_reconciled",
                    "certification_status": "not_certified",
                    "history": history,
                },
            }
            updated_items.append(next_measure)
            by_id[measure_id] = next_measure

        remaining = [item for item in catalog["measures"] if item["measure_id"] not in by_id or
                     not any(updated["measure_id"] == item["measure_id"] for updated in updated_items)]
        catalog["measures"] = [*remaining, *updated_items]
        return save_semantic_catalog(
            project_id, owner_id, company_id, catalog, expected_revision, allow_governance_updates=True,
        )


def archive_approved_semantic_measure(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    measure_id: str,
    expected_measure_version: int,
    expected_revision: int,
) -> dict:
    from backend.services.consolidation.analytics.catalog import catalogue_payload

    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if expected_revision != current_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de archivar medidas.", 409)
        sources = [_source_payload(source) for source in project.sources.values()]
        catalog = catalogue_payload(project.semantic_catalog, sources)
        target = next((item for item in catalog["measures"] if item["measure_id"] == measure_id), None)
        if target is None or target.get("governance") is None:
            raise ConsolidationError("Solo se pueden archivar medidas AREX aprobadas.", 404)
        governance = target["governance"]
        if governance["lifecycle_status"] != "active":
            raise ConsolidationError("La medida ya está archivada.", 409)
        if governance["version"] != expected_measure_version:
            raise ConsolidationError("La medida cambió en otra sesión; recarga antes de archivarla.", 409)
        query_dependents = []
        for saved_query in catalog.get("saved_queries", []):
            query = saved_query.get("query", {})
            visualization = query.get("visualization") or {}
            matrix = query.get("matrix") or {}
            referenced_ids = set(query.get("measure_ids", []))
            if query.get("share_measure_id"):
                referenced_ids.add(query["share_measure_id"])
            if visualization.get("measure_id"):
                referenced_ids.add(visualization["measure_id"])
            if matrix.get("measure_id"):
                referenced_ids.add(matrix["measure_id"])
            if measure_id in referenced_ids:
                query_dependents.append(saved_query.get("name", "consulta guardada"))
        if query_dependents:
            names = ", ".join(query_dependents[:5])
            raise ConsolidationError(f"No se puede archivar: las consultas guardadas dependen de la medida ({names}).", 409)
        target["active"] = False
        target["governance"] = {
            **governance,
            "lifecycle_status": "archived",
            "archived_by": owner_id,
            "archived_at": _now_iso(),
            "version": governance["version"] + 1,
            "history": [*governance.get("history", []), _measure_version_snapshot(target, governance)][-20:],
        }
        try:
            return save_semantic_catalog(
                project_id, owner_id, company_id, catalog, expected_revision, allow_governance_updates=True,
            )
        except ConsolidationError as exc:
            if exc.status_code == 422:
                raise ConsolidationError(
                    "No se puede archivar la medida mientras existan medidas activas que dependan de ella.", 409,
                ) from exc
            raise


def _persist_processing_metadata(project: ConsolidationProject, expected_revision: int) -> int:
    current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
    if current_revision != expected_revision:
        raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de guardar la configuración.", 409)
    if project.storage_mode == "persistent":
        from backend.services.consolidation import storage

        try:
            project.version = storage.update_project_metadata(project, expected_version=expected_revision)
            project.model_revision = project.version
        except storage.ConsolidationStorageError as exc:
            raise ConsolidationError(exc.detail, exc.status_code) from exc
        return project.version
    project.model_revision += 1
    return project.model_revision


def save_pipeline_definition(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline: dict,
    expected_revision: int,
) -> dict:
    from backend.services.consolidation.transforms import TransformationError, validate_pipeline_graph

    pipeline = deepcopy(pipeline)
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        source_ids = set(project.sources)
        if any(source_id not in source_ids for source_id in pipeline.get("source_ids", [])):
            raise ConsolidationError("Una fuente de entrada no está disponible en este proyecto.")
        pipeline_id = str(pipeline["pipeline_id"])
        existing = project.pipelines.get(pipeline_id)
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if current_revision != expected_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de guardar la configuración.", 409)
        if existing is None and len(project.pipelines) >= 50:
            raise ConsolidationError("Cada proyecto admite hasta 50 pipelines.", 413)
        if any(
            item["pipeline_id"] != pipeline_id and item["name"].casefold() == pipeline["name"].casefold()
            for item in project.pipelines.values()
        ):
            raise ConsolidationError("El nombre del pipeline ya está en uso en este proyecto.", 409)
        for operation in pipeline.get("operations", []):
            params = operation.get("parameters", {})
            referenced = []
            if operation.get("type") == "join":
                referenced.append(params.get("right_source_id"))
            if operation.get("type") == "append":
                referenced.extend(params.get("source_ids", []))
            if any(not identifier or identifier not in source_ids for identifier in referenced):
                raise ConsolidationError("Un paso referencia una fuente que no pertenece a este proyecto.")
            if any(identifier not in pipeline.get("source_ids", []) for identifier in referenced):
                raise ConsolidationError("Declara todas las fuentes utilizadas por los pasos en las entradas del pipeline.")
        inferred_dependencies = {
            project.sources[source_id].derived_pipeline_id
            for source_id in pipeline.get("source_ids", [])
            if project.sources[source_id].derived_pipeline_id
        }
        for operation in pipeline.get("operations", []):
            params = operation.get("parameters", {})
            referenced = []
            if operation.get("type") == "join":
                referenced.append(params.get("right_source_id"))
            elif operation.get("type") == "append":
                referenced.extend(params.get("source_ids", []))
            inferred_dependencies.update(
                project.sources[source_id].derived_pipeline_id
                for source_id in referenced
                if source_id in project.sources and project.sources[source_id].derived_pipeline_id
            )
        pipeline["depends_on"] = list(dict.fromkeys([*pipeline.get("depends_on", []), *sorted(inferred_dependencies)]))
        if any(dependency not in project.pipelines for dependency in pipeline["depends_on"]):
            raise ConsolidationError("Una dependencia hace referencia a un pipeline no disponible.", 422)
        if existing and all(existing.get(key) == pipeline.get(key) for key in ("name", "source_ids", "depends_on", "operations")):
            return {"pipeline": deepcopy(existing), "revision": current_revision}
        existing_run = existing.get("last_execution") if existing else None
        if existing_run and existing_run.get("status") in {"pending", "running", "cancellation_requested"}:
            raise ConsolidationError("No se puede editar un pipeline mientras se está ejecutando.", 409)
        previous = deepcopy(project.pipelines)
        previous_updated_at = project.updated_at
        saved = deepcopy(pipeline)
        saved["schema_version"] = 1
        saved["updated_at"] = _now_iso()
        saved["revision"] = (existing or {}).get("revision", 0) + 1
        saved["status"] = "stale" if existing and existing.get("last_run_source_id") else "pending"
        if existing:
            for key in ("last_run_source_id", "last_run_at", "last_run_rows", "last_run_columns", "last_run_revision"):
                if key in existing:
                    saved[key] = existing[key]
            if "last_execution" in existing:
                saved["last_execution"] = deepcopy(existing["last_execution"])
        project.pipelines[pipeline_id] = saved
        try:
            validate_pipeline_graph(project.pipelines)
            pending = [pipeline_id]
            visited = set()
            while pending:
                changed_id = pending.pop()
                if changed_id in visited:
                    continue
                visited.add(changed_id)
                for dependent_id, dependent in project.pipelines.items():
                    if changed_id in dependent.get("depends_on", []) and dependent_id not in visited:
                        if dependent.get("status") not in {"running", "cancellation_requested"}:
                            dependent["status"] = "stale"
                        pending.append(dependent_id)
            project.updated_at = saved["updated_at"]
            _persist_processing_metadata(project, expected_revision)
        except TransformationError as exc:
            project.pipelines = previous
            project.updated_at = previous_updated_at
            raise ConsolidationError(str(exc), 422) from exc
        except ConsolidationError:
            project.pipelines = previous
            project.updated_at = previous_updated_at
            raise
        return {"pipeline": deepcopy(saved), "revision": project.version if project.storage_mode == "persistent" else project.model_revision}


def delete_pipeline_definition(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
    expected_revision: int,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        pipeline = project.pipelines.get(pipeline_id)
        if pipeline is None:
            raise ConsolidationError("Pipeline no disponible.")
        active_run = pipeline.get("last_execution") or {}
        if active_run.get("status") in {"pending", "running", "cancellation_requested"}:
            raise ConsolidationError("No se puede eliminar un pipeline mientras se está ejecutando.", 409)
        if any(pipeline_id in item.get("depends_on", []) for key, item in project.pipelines.items() if key != pipeline_id):
            raise ConsolidationError("No se puede eliminar un pipeline mientras otro dependa de él.", 409)
        previous_pipelines, previous_updated_at = deepcopy(project.pipelines), project.updated_at
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        if current_revision != expected_revision:
            raise ConsolidationError("El proyecto cambió en otra sesión. Recárgalo antes de eliminar el pipeline.", 409)
        pipeline = project.pipelines.pop(pipeline_id)
        result_id = pipeline.get("last_run_source_id")
        result_source = project.sources.get(result_id) if result_id else None
        if result_source and result_source.derived_pipeline_id == pipeline_id:
            result_source.derived_pipeline_id = None
        project.updated_at = _now_iso()
        try:
            _persist_mutation(project)
        except ConsolidationError:
            project.pipelines = previous_pipelines
            if result_source:
                result_source.derived_pipeline_id = pipeline_id
            project.updated_at = previous_updated_at
            raise
        return {"revision": project.version if project.storage_mode == "persistent" else project.model_revision}


def save_quality_rules(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    rules: list[dict],
    expected_revision: int,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        source_ids = set(project.sources)
        for rule in rules:
            if rule["source_id"] not in source_ids:
                raise ConsolidationError("La regla referencia una fuente que no pertenece a este proyecto.")
            missing_columns = [
                column for column in rule["columns"]
                if column not in project.sources[rule["source_id"]].columns
            ]
            if missing_columns:
                raise ConsolidationError("Una columna de la regla no existe en la fuente seleccionada.", 422)
            target_id = rule.get("target_source_id")
            if target_id and target_id not in source_ids:
                raise ConsolidationError("La regla referencial apunta a una fuente no disponible en este proyecto.")
            targets = rule.get("target_columns") or [rule.get("target_column")]
            if target_id and any(col not in project.sources[target_id].columns for col in targets):
                raise ConsolidationError("La columna de referencia no existe en la fuente destino.", 422)
        previous, previous_updated_at = deepcopy(project.quality_rules), project.updated_at
        project.quality_rules = deepcopy(rules)
        project.updated_at = _now_iso()
        try:
            revision = _persist_processing_metadata(project, expected_revision)
        except ConsolidationError:
            project.quality_rules, project.updated_at = previous, previous_updated_at
            raise
        return {"revision": revision, "quality_rules": deepcopy(project.quality_rules)}


def pipeline_execution_snapshot(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        pipeline = project.pipelines.get(pipeline_id)
        if pipeline is None:
            raise ConsolidationError("Pipeline no disponible.")
        source_ids = set(pipeline.get("source_ids", []))
        for operation in pipeline.get("operations", []):
            params = operation.get("parameters", {})
            if operation.get("type") == "join":
                source_ids.add(params.get("right_source_id"))
            elif operation.get("type") == "append":
                source_ids.update(params.get("source_ids", []))
        sources = []
        for source_id in sorted(source_ids - {None}):
            source = project.sources.get(source_id)
            if source is None:
                raise ConsolidationError("Una fuente de entrada dejó de estar disponible.", 409)
            if source.derived_pipeline_id:
                producer = project.pipelines.get(source.derived_pipeline_id)
                if producer is None:
                    raise ConsolidationError("El pipeline productor del dataset ya no está disponible.", 409)
                sources.append((source_id, "derived", source.derived_pipeline_id, producer.get("revision", 0)))
            else:
                sources.append((source_id, "source", source.loaded_at, source.rows, tuple(source.columns)))
        return {
            "pipeline_revision": pipeline.get("revision", 0),
            "dependencies": tuple(sorted(
                (dependency, project.pipelines[dependency].get("revision", 0))
                for dependency in pipeline.get("depends_on", []) if dependency in project.pipelines
            )),
            "sources": tuple(sources),
        }


def begin_pipeline_execution(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
    execution: dict,
    pipeline_ids: list[str] | None = None,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        pipeline = project.pipelines.get(pipeline_id)
        if pipeline is None:
            raise ConsolidationError("Pipeline no disponible.")
        affected = list(dict.fromkeys(pipeline_ids or [pipeline_id]))
        if pipeline_id not in affected or any(identifier not in project.pipelines for identifier in affected):
            raise ConsolidationError("El plan de ejecución contiene un pipeline no disponible.", 409)
        if any(
            (project.pipelines[identifier].get("last_execution") or {}).get("status")
            in {"pending", "running", "cancellation_requested"}
            for identifier in affected
        ):
            raise ConsolidationError("Ya hay una ejecución activa en este pipeline o en sus dependencias.", 409)
        previous, previous_updated_at = deepcopy(project.pipelines), project.updated_at
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        for identifier in affected:
            current = project.pipelines[identifier]
            current["status"] = "pending"
            current["last_execution"] = {**deepcopy(execution), "executed_pipeline_id": identifier}
        project.updated_at = _now_iso()
        try:
            _persist_processing_metadata(project, current_revision)
        except ConsolidationError:
            project.pipelines = previous
            project.updated_at = previous_updated_at
            raise
        return deepcopy(project.pipelines[pipeline_id]["last_execution"])


def update_pipeline_execution(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
    execution_id: str,
    status: str,
    *,
    error: dict | None = None,
    finished_at: str | None = None,
    fields: dict | None = None,
) -> dict:
    if status not in {"running", "cancellation_requested", "cancelled", "failed"}:
        raise ConsolidationError("Estado de ejecución no permitido.", 422)
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        pipeline = project.pipelines.get(pipeline_id)
        execution = pipeline.get("last_execution") if pipeline else None
        if pipeline is None or not execution or execution.get("execution_id") != execution_id:
            raise ConsolidationError("Ejecución no disponible.")
        current_status = execution.get("status")
        allowed_transitions = {
            "running": {"pending", "running"},
            "cancellation_requested": {"pending", "running"},
            "cancelled": {"pending", "running", "cancellation_requested"},
            "failed": {"pending", "running", "cancellation_requested"},
        }
        if current_status not in allowed_transitions[status]:
            raise ConsolidationError("La ejecución ya alcanzó un estado terminal.", 409)
        previous, previous_updated_at = deepcopy(pipeline), project.updated_at
        current_revision = project.version if project.storage_mode == "persistent" else project.model_revision
        execution["status"] = status
        if fields:
            execution.update(deepcopy(fields))
        if error is not None:
            execution["error"] = deepcopy(error)
        if finished_at:
            execution["finished_at"] = finished_at
        pipeline["status"] = status
        project.updated_at = _now_iso()
        try:
            _persist_processing_metadata(project, current_revision)
        except ConsolidationError:
            project.pipelines[pipeline_id] = previous
            project.updated_at = previous_updated_at
            raise
        return deepcopy(execution)


def get_pipeline_execution(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    execution_id: str,
) -> dict:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        for pipeline in project.pipelines.values():
            execution = pipeline.get("last_execution")
            if (
                execution and execution.get("execution_id") == execution_id
                and execution.get("pipeline_id") == pipeline.get("pipeline_id")
            ):
                return deepcopy(execution)
        raise ConsolidationError("Ejecución no disponible.")


def publish_pipeline_results(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    results: list[dict],
    *,
    execution_id: str | None = None,
) -> dict[str, dict]:
    with _lock:
        project = _get_project_locked(project_id, owner_id, company_id)
        if not results:
            raise ConsolidationError("No hay resultados completos para publicar.", 422)
        identifiers = [str(item.get("pipeline_id", "")) for item in results]
        if not all(identifiers) or len(set(identifiers)) != len(identifiers):
            raise ConsolidationError("La publicación contiene pipelines vacíos o duplicados.", 422)
        prepared = []
        projected_project_memory = _project_memory(project)
        projected_total_memory = sum(_project_memory(item) for item in _projects.values())
        projected_source_count = len(project.sources)
        for item, pipeline_id in zip(results, identifiers):
            pipeline = project.pipelines.get(pipeline_id)
            dataframe = item.get("dataframe")
            if pipeline is None or not isinstance(dataframe, pd.DataFrame):
                raise ConsolidationError("Un resultado o pipeline no está disponible para publicar.", 409)
            if execution_id and (
                not pipeline.get("last_execution")
                or pipeline["last_execution"].get("execution_id") != execution_id
                or pipeline.get("status") not in {"running", "cancellation_requested"}
            ):
                raise ConsolidationError("La ejecución dejó de ser la versión activa del pipeline.", 409)
            expected_snapshot = item.get("expected_snapshot")
            if expected_snapshot is not None and pipeline_execution_snapshot(
                project_id, owner_id, company_id, pipeline_id,
            ) != expected_snapshot:
                raise ConsolidationError("Cambió una fuente o la definición durante la ejecución; no se publicó el resultado.", 409)
            memory_bytes = _memory(dataframe)
            if memory_bytes > MAX_DATAFRAME_MEMORY_BYTES:
                raise ConsolidationError("El resultado supera el límite de memoria por fuente (96 MiB).", 413)
            old_source_id = pipeline.get("last_run_source_id")
            old_source = project.sources.get(old_source_id) if old_source_id else None
            replacing = bool(old_source and old_source.derived_pipeline_id == pipeline_id)
            if replacing:
                projected_project_memory -= old_source.memory_bytes
                projected_total_memory -= old_source.memory_bytes
            else:
                projected_source_count += 1
            projected_project_memory += memory_bytes
            projected_total_memory += memory_bytes
            prepared.append((pipeline_id, pipeline, dataframe, memory_bytes, old_source_id if replacing else None))
        if projected_source_count > MAX_SOURCES_PER_PROJECT:
            raise ConsolidationError("El proyecto alcanzaría el límite de fuentes al materializar estos resultados.", 413)
        if projected_project_memory > MAX_PROJECT_MEMORY_BYTES or projected_total_memory > MAX_TOTAL_MEMORY_BYTES:
            raise ConsolidationError("La materialización superaría el presupuesto de memoria de Consolidación.", 413)

        previous_sources = project.sources.copy()
        previous_relationships = deepcopy(project.relationships)
        previous_pipelines = deepcopy(project.pipelines)
        previous_updated_at = project.updated_at
        previous_version, previous_model_revision = project.version, project.model_revision
        published_sources = {}
        completed_ids = set(identifiers)
        finished_at = _now_iso()
        try:
            for pipeline_id, pipeline, dataframe, memory_bytes, reusable_source_id in prepared:
                source = ConsolidationSource(
                    source_id=reusable_source_id or str(uuid4()),
                    logical_name=f"{pipeline['name']} · Resultado", filename=f"{pipeline['name']}.derived",
                    sheet=None, source_kind="derived", version=None,
                    rows=len(dataframe), columns=[str(column) for column in dataframe.columns],
                    memory_bytes=memory_bytes, loaded_at=finished_at, dataframe=dataframe.copy(deep=True),
                    derived_pipeline_id=pipeline_id, durable=project.storage_mode == "persistent",
                )
                project.sources[source.source_id] = source
                pipeline.update({
                    "last_run_source_id": source.source_id, "last_run_at": source.loaded_at,
                    "last_run_rows": source.rows, "last_run_columns": len(source.columns),
                    "last_run_revision": pipeline.get("revision", 1), "status": "completed",
                })
                if execution_id:
                    pipeline["last_execution"].update({
                        "status": "completed", "finished_at": finished_at, "current_step": None,
                        "result_source_id": source.source_id, "error": None,
                    })
                published_sources[pipeline_id] = source
                project.updated_at = source.loaded_at
            for pipeline_id in identifiers:
                pending = [pipeline_id]
                visited = set()
                while pending:
                    changed_id = pending.pop()
                    if changed_id in visited:
                        continue
                    visited.add(changed_id)
                    for dependent_id, dependent in project.pipelines.items():
                        if changed_id in dependent.get("depends_on", []) and dependent_id not in visited:
                            if dependent_id not in completed_ids and dependent.get("status") not in {"running", "cancellation_requested"}:
                                dependent["status"] = "stale"
                            pending.append(dependent_id)
            _persist_mutation(project)
        except Exception:
            project.sources = previous_sources
            project.relationships = previous_relationships
            project.pipelines = previous_pipelines
            project.updated_at = previous_updated_at
            project.version, project.model_revision = previous_version, previous_model_revision
            raise
        revision = project.version if project.storage_mode == "persistent" else project.model_revision
        return {pipeline_id: {"source": _source_payload(source), "revision": revision} for pipeline_id, source in published_sources.items()}


def publish_pipeline_result(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
    dataframe: pd.DataFrame,
    *,
    execution_id: str | None = None,
    expected_snapshot: dict | None = None,
) -> dict:
    published = publish_pipeline_results(
        project_id, owner_id, company_id,
        [{"pipeline_id": pipeline_id, "dataframe": dataframe, "expected_snapshot": expected_snapshot}],
        execution_id=execution_id,
    )
    return published[pipeline_id]


def get_total_memory_bytes() -> int:
    with _lock:
        _remove_expired(monotonic())
        return sum(_project_memory(project) for project in _projects.values())
