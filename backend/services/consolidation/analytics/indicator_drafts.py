"""Persistencia de definiciones de KPIs temporales como borradores privados."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage as postgres_storage

MAX_DRAFTS_PER_PROJECT = 25


class IndicatorDraftError(ValueError):
    def __init__(self, detail: str, status_code: int = 503) -> None:
        self.detail = detail
        self.status_code = status_code
        super().__init__(detail)


def _scope(owner_id: str, company_id: str | None) -> str:
    try:
        actor = str(UUID(owner_id))
        return f"company:{UUID(company_id)}" if company_id else f"user:{actor}"
    except (ValueError, TypeError) as exc:
        raise IndicatorDraftError("La identidad o empresa no es válida para los borradores.", 403) from exc


def _project_id(project_id: str) -> str:
    try:
        return str(UUID(project_id))
    except (ValueError, TypeError) as exc:
        raise IndicatorDraftError("El proyecto del borrador no es válido.", 422) from exc


def _payload(row: tuple, current_project_revision: int | None = None) -> dict[str, Any]:
    project_revision = int(row[4])
    return {
        "draft_id": str(row[0]),
        "project_id": str(row[1]),
        "name": row[2],
        "project_revision": project_revision,
        "definition": row[3],
        "revision": int(row[5]),
        "status": "draft",
        "stale": current_project_revision is not None and project_revision != current_project_revision,
        "created_at": row[6].isoformat(),
        "updated_at": row[7].isoformat(),
    }


_RETURNING = "draft_id,project_id,name,definition,project_revision,revision,created_at,updated_at"


def _require_project(db, project_id: str, scope: str, owner_id: str, company_id: str | None) -> None:
    exists = db.execute(
        """select 1 from arex_agent.consolidation_projects
           where id=%s and scope=%s and owner_id=%s and company_id is not distinct from %s""",
        (project_id, scope, owner_id, company_id),
    ).fetchone()
    if not exists:
        raise IndicatorDraftError("Proyecto persistente no disponible para guardar borradores.", 404)


def list_indicator_drafts(
    owner_id: str, company_id: str | None, project_id: str, current_project_revision: int,
) -> dict[str, Any]:
    scope = _scope(owner_id, company_id)
    project_id = _project_id(project_id)
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            _require_project(db, project_id, scope, owner_id, company_id)
            rows = db.execute(
                f"""select {_RETURNING} from arex_agent.consolidation_indicator_drafts
                    where project_id=%s and scope=%s and owner_id=%s
                    order by updated_at desc,draft_id limit %s""",
                (project_id, scope, owner_id, MAX_DRAFTS_PER_PROJECT),
            ).fetchall()
        return {
            "project_id": project_id,
            "project_revision": current_project_revision,
            "items": [_payload(row, current_project_revision) for row in rows],
        }
    except IndicatorDraftError:
        raise
    except postgres_storage.StorageError as exc:
        raise IndicatorDraftError(exc.detail, exc.status_code) from exc


def create_indicator_draft(
    owner_id: str, company_id: str | None, project_id: str, *, name: str,
    project_revision: int, items: list[dict[str, Any]],
) -> dict[str, Any]:
    scope = _scope(owner_id, company_id)
    project_id = _project_id(project_id)
    draft_id = str(uuid4())
    definition = {"items": items}
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            _require_project(db, project_id, scope, owner_id, company_id)
            access = db.execute("select arex_agent.access_level()").fetchone()[0]
            if access not in {"personal", "admin_empresa", "analista"}:
                raise IndicatorDraftError("Tu rol no permite guardar borradores del Dashboard.", 403)
            count = db.execute(
                """select count(*) from arex_agent.consolidation_indicator_drafts
                   where project_id=%s and scope=%s and owner_id=%s""",
                (project_id, scope, owner_id),
            ).fetchone()[0]
            if count >= MAX_DRAFTS_PER_PROJECT:
                raise IndicatorDraftError("Este proyecto alcanzó el límite de borradores KPI.", 429)
            row = db.execute(
                f"""insert into arex_agent.consolidation_indicator_drafts
                    (draft_id,project_id,scope,owner_id,company_id,name,project_revision,definition)
                    values (%s,%s,%s,%s,%s,%s,%s,%s) returning {_RETURNING}""",
                (draft_id, project_id, scope, owner_id, company_id, name.strip(), project_revision, Jsonb(definition)),
            ).fetchone()
        return _payload(row, project_revision)
    except IndicatorDraftError:
        raise
    except postgres_storage.StorageError as exc:
        raise IndicatorDraftError(exc.detail, exc.status_code) from exc


def update_indicator_draft(
    owner_id: str, company_id: str | None, project_id: str, draft_id: str, *,
    expected_draft_revision: int, name: str, project_revision: int, items: list[dict[str, Any]],
) -> dict[str, Any]:
    scope = _scope(owner_id, company_id)
    project_id = _project_id(project_id)
    try:
        draft_id = str(UUID(draft_id))
    except (ValueError, TypeError) as exc:
        raise IndicatorDraftError("El identificador del borrador no es válido.", 422) from exc
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            _require_project(db, project_id, scope, owner_id, company_id)
            access = db.execute("select arex_agent.access_level()").fetchone()[0]
            if access not in {"personal", "admin_empresa", "analista"}:
                raise IndicatorDraftError("Tu rol no permite actualizar borradores del Dashboard.", 403)
            row = db.execute(
                f"""update arex_agent.consolidation_indicator_drafts
                    set name=%s,project_revision=%s,definition=%s,revision=revision+1,updated_at=now()
                    where draft_id=%s and project_id=%s and scope=%s and owner_id=%s and revision=%s
                    returning {_RETURNING}""",
                (name.strip(), project_revision, Jsonb({"items": items}), draft_id, project_id, scope,
                 owner_id, expected_draft_revision),
            ).fetchone()
            if row is None:
                exists = db.execute(
                    """select 1 from arex_agent.consolidation_indicator_drafts
                       where draft_id=%s and project_id=%s and scope=%s and owner_id=%s""",
                    (draft_id, project_id, scope, owner_id),
                ).fetchone()
                if exists:
                    raise IndicatorDraftError("El borrador cambió; vuelve a cargarlo antes de actualizar.", 409)
                raise IndicatorDraftError("Borrador KPI no disponible.", 404)
        return _payload(row, project_revision)
    except IndicatorDraftError:
        raise
    except postgres_storage.StorageError as exc:
        raise IndicatorDraftError(exc.detail, exc.status_code) from exc


def delete_indicator_draft(
    owner_id: str, company_id: str | None, project_id: str, draft_id: str, expected_draft_revision: int,
) -> None:
    scope = _scope(owner_id, company_id)
    project_id = _project_id(project_id)
    try:
        draft_id = str(UUID(draft_id))
    except (ValueError, TypeError) as exc:
        raise IndicatorDraftError("El identificador del borrador no es válido.", 422) from exc
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            _require_project(db, project_id, scope, owner_id, company_id)
            access = db.execute("select arex_agent.access_level()").fetchone()[0]
            if access not in {"personal", "admin_empresa", "analista"}:
                raise IndicatorDraftError("Tu rol no permite eliminar borradores del Dashboard.", 403)
            row = db.execute(
                """delete from arex_agent.consolidation_indicator_drafts
                   where draft_id=%s and project_id=%s and scope=%s and owner_id=%s and revision=%s
                   returning draft_id""",
                (draft_id, project_id, scope, owner_id, expected_draft_revision),
            ).fetchone()
            if row is None:
                exists = db.execute(
                    """select 1 from arex_agent.consolidation_indicator_drafts
                       where draft_id=%s and project_id=%s and scope=%s and owner_id=%s""",
                    (draft_id, project_id, scope, owner_id),
                ).fetchone()
                if exists:
                    raise IndicatorDraftError("El borrador cambió; actualiza la lista antes de eliminar.", 409)
                raise IndicatorDraftError("Borrador KPI no disponible.", 404)
    except IndicatorDraftError:
        raise
    except postgres_storage.StorageError as exc:
        raise IndicatorDraftError(exc.detail, exc.status_code) from exc