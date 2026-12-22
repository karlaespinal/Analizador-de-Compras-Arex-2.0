"""Persistencia relacional RLS para dominios, candidatos, maestros y auditoría MDM."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage as postgres_storage
from backend.services.consolidation.mdm import consolidate_attributes, record_fingerprint


class MdmStorageError(ValueError):
    def __init__(self, detail: str, status_code: int = 503) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _translate(exc: postgres_storage.StorageError) -> MdmStorageError:
    return MdmStorageError(str(exc), exc.status_code)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def list_domains(project_id: str, owner_id: str, company_id: str | None) -> list[dict[str, Any]]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                """select domain_id::text, definition, revision, created_at, updated_at
                   from arex_agent.mdm_domains where project_id=%s order by created_at""",
                (project_id,),
            ).fetchall()
            return [
                {"domain_id": row[0], **row[1], "revision": row[2], "created_at": row[3].isoformat(), "updated_at": row[4].isoformat()}
                for row in rows
            ]
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_domain(project_id: str, domain_id: str, owner_id: str, company_id: str | None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select definition, revision, created_at, updated_at from arex_agent.mdm_domains
                   where project_id=%s and domain_id=%s""",
                (project_id, domain_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            return {"domain_id": domain_id, **row[0], "revision": row[1], "created_at": row[2].isoformat(), "updated_at": row[3].isoformat()}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def _audit(db, project_id: str, domain_id: str, scope: str, owner_id: str, actor_id: str,
           action: str, subject_id: str, details: dict[str, Any]) -> None:
    db.execute(
        """insert into arex_agent.mdm_audit(project_id,domain_id,scope,owner_id,actor_id,action,subject_id,details)
           values (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (project_id, domain_id, scope, owner_id, actor_id, action, subject_id, Jsonb(details)),
    )


def create_pending_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
                       company_id: str | None, actor_id: str, domain_revision: int,
                       algorithm_version: str, worker_instance: str) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            current = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not current:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if current[0] != domain_revision:
                raise MdmStorageError("El dominio cambió; recarga antes de generar candidatos.", 409)
            row = db.execute(
                """insert into arex_agent.mdm_runs
                   (project_id,domain_id,run_id,scope,owner_id,domain_revision,algorithm_version,
                    source_fingerprints,metrics,status,created_by,stage,progress,processed_count,
                    execution_state,worker_instance,heartbeat_at)
                   values (%s,%s,%s,%s,%s,%s,%s,'{}'::jsonb,'{}'::jsonb,'pending',%s,
                           'queued',0,0,%s,%s,now()) returning created_at""",
                (project_id, domain_id, run_id, scope, owner_id, domain_revision, algorithm_version,
                 actor_id, Jsonb({"stage": "queued", "warnings": []}), worker_instance),
            ).fetchone()
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_queued", run_id,
                   {"domain_revision": domain_revision, "algorithm_version": algorithm_version})
            return {
                "run_id": run_id, "domain_id": domain_id, "revision": domain_revision,
                "algorithm_version": algorithm_version, "status": "pending", "stage": "queued",
                "progress": 0.0, "processed_count": 0, "total_count": None,
                "execution_state": {"stage": "queued", "warnings": []}, "metrics": {},
                "created_at": row[0].isoformat(),
            }
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def update_run_progress(project_id: str, domain_id: str, run_id: str, owner_id: str,
                        company_id: str | None, *, stage: str, progress: float,
                        processed_count: int = 0, total_count: int | None = None,
                        execution_state: dict[str, Any] | None = None) -> bool:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, _):
            row = db.execute(
                """update arex_agent.mdm_runs set status='running',stage=%s,progress=%s,
                   processed_count=%s,total_count=%s,execution_state=%s,started_at=coalesce(started_at,now()),
                   heartbeat_at=now() where project_id=%s and domain_id=%s and run_id=%s
                   and status in ('pending','running') returning run_id""",
                (stage, progress, processed_count, total_count, Jsonb(execution_state or {"stage": stage}),
                 project_id, domain_id, run_id),
            ).fetchone()
            return row is not None
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def request_run_cancellation(project_id: str, domain_id: str, run_id: str, owner_id: str,
                             company_id: str | None, actor_id: str, reason: str) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            row = db.execute(
                """update arex_agent.mdm_runs set status='cancellation_requested',cancel_reason=%s,
                   stage='cancellation_requested',execution_state=execution_state || %s,heartbeat_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s
                   and status in ('pending','running','cancellation_requested')
                   returning status,stage,progress,processed_count,total_count,execution_state,metrics""",
                (reason, Jsonb({"cancel_reason": reason}), project_id, domain_id, run_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("La ejecución ya terminó o no está disponible para cancelar.", 409)
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_cancellation_requested",
                   run_id, {"reason": reason})
            return {"run_id": run_id, "status": row[0], "stage": row[1], "progress": row[2],
                    "processed_count": row[3], "total_count": row[4], "execution_state": row[5], "metrics": row[6]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def finish_run_cancelled(project_id: str, domain_id: str, run_id: str, owner_id: str,
                         company_id: str | None, actor_id: str, reason: str,
                         execution_state: dict[str, Any]) -> None:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            row = db.execute(
                """update arex_agent.mdm_runs set status='cancelled',stage='cancelled',cancel_reason=%s,
                   execution_state=%s,finished_at=now(),heartbeat_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s
                   and status in ('pending','running','cancellation_requested') returning run_id""",
                (reason, Jsonb(execution_state), project_id, domain_id, run_id),
            ).fetchone()
            if row:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_cancelled", run_id,
                       {"reason": reason})
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def fail_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
             company_id: str | None, actor_id: str, error: dict[str, Any],
             execution_state: dict[str, Any], *, status: str = "failed") -> None:
    if status not in {"failed", "stale"}:
        raise ValueError("Estado terminal MDM inválido.")
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            row = db.execute(
                """update arex_agent.mdm_runs set status=%s,stage=%s,error=%s,execution_state=%s,
                   finished_at=now(),heartbeat_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s
                   and status in ('pending','running','cancellation_requested') returning run_id""",
                (status, "stale" if status == "stale" else "failed", Jsonb(error), Jsonb(execution_state),
                 project_id, domain_id, run_id),
            ).fetchone()
            if row:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id,
                       "candidate_run_stale" if status == "stale" else "candidate_run_failed", run_id, error)
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def complete_pending_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
                         company_id: str | None, actor_id: str, domain_revision: int,
                         fingerprints: dict[str, str], metrics: dict[str, Any],
                         candidates: list[dict[str, Any]], execution_state: dict[str, Any],
                         record_fingerprints: list[dict[str, Any]],
                         expected_record_changes: dict[str, Any]) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not domain or domain[0] != domain_revision:
                raise MdmStorageError("El dominio cambió durante el análisis; el resultado quedó desactualizado.", 409)
            run = db.execute(
                "select status from arex_agent.mdm_runs where project_id=%s and domain_id=%s and run_id=%s for update",
                (project_id, domain_id, run_id),
            ).fetchone()
            if not run:
                raise MdmStorageError("Ejecución MDM no disponible.", 404)
            if run[0] != "running":
                raise MdmStorageError("La ejecución ya no puede publicar resultados.", 409)

            db.execute("drop table if exists pg_temp.mdm_record_stage")
            db.execute(
                """create temporary table mdm_record_stage (
                       source_id uuid not null,record_key text not null,record_fingerprint text not null,
                       source_revision text not null,primary key (source_id,record_key)
                   ) on commit drop"""
            )
            if record_fingerprints:
                db.cursor().executemany(
                    "insert into mdm_record_stage(source_id,record_key,record_fingerprint,source_revision) values (%s,%s,%s,%s)",
                    [(item["source_id"], item["record_key"], item["fingerprint"], item["source_revision"])
                     for item in record_fingerprints],
                )
            had_snapshot = db.execute(
                "select exists(select 1 from arex_agent.mdm_record_fingerprints where project_id=%s and domain_id=%s)",
                (project_id, domain_id),
            ).fetchone()[0]
            summary = db.execute(
                """select count(*) filter (where old.record_key is null) as added,
                          count(*) filter (where old.record_key is not null and old.record_fingerprint<>new.record_fingerprint) as modified,
                          count(*) filter (where old.record_key is not null and old.record_fingerprint=new.record_fingerprint) as unchanged
                   from mdm_record_stage new left join arex_agent.mdm_record_fingerprints old
                     on old.project_id=%s and old.domain_id=%s and old.source_id=new.source_id and old.record_key=new.record_key
                   """,
                (project_id, domain_id),
            ).fetchone()
            deleted = db.execute(
                """select count(*) from arex_agent.mdm_record_fingerprints old
                   where old.project_id=%s and old.domain_id=%s
                     and not exists (select 1 from mdm_record_stage new
                                     where new.source_id=old.source_id and new.record_key=old.record_key)""",
                (project_id, domain_id),
            ).fetchone()[0]
            changes = {"records_added": summary[0], "records_modified": summary[1],
                       "records_deleted": deleted, "records_unchanged": summary[2],
                       "records_changed": summary[0] + summary[1] + deleted,
                       "incremental_keyed": True, "initial_fingerprint_baseline": not had_snapshot,
                       "candidate_refresh": metrics.get("candidate_refresh", "full_domain_rebuild")}

            db.execute("drop table if exists pg_temp.mdm_changed_records")
            db.execute("""create temporary table mdm_changed_records (
                           source_id uuid not null,record_key text not null,change_type text not null,
                           primary key (source_id,record_key)
                       ) on commit drop""")
            db.execute(
                """insert into mdm_changed_records(source_id,record_key,change_type)
                   select old.source_id,old.record_key,case when new.record_key is null then 'deleted' else 'modified' end
                   from arex_agent.mdm_record_fingerprints old left join mdm_record_stage new
                     on new.source_id=old.source_id and new.record_key=old.record_key
                   where old.project_id=%s and old.domain_id=%s
                     and (new.record_key is null or new.record_fingerprint<>old.record_fingerprint)
                   union all
                   select new.source_id,new.record_key,'added'
                   from mdm_record_stage new left join arex_agent.mdm_record_fingerprints old
                     on old.project_id=%s and old.domain_id=%s and old.source_id=new.source_id and old.record_key=new.record_key
                   where old.record_key is null and %s""",
                (project_id, domain_id, project_id, domain_id, had_snapshot),
            )

            # Cambios y desapariciones invalidan solo Golden Records/relaciones
            # que referencian esas claves; los demás miembros quedan intactos.
            affected = db.execute(
                """with affected as (
                       select m.master_id,count(*) as changed_members
                       from arex_agent.mdm_golden_members m join mdm_changed_records c
                         on c.source_id=m.source_id and c.record_key=m.record_key
                       where m.project_id=%s and m.domain_id=%s group by m.master_id
                   )
                   update arex_agent.mdm_golden_records g set status='conflict',
                     conflicts=case when jsonb_typeof(g.conflicts)='array'
                       then g.conflicts || jsonb_build_array(jsonb_build_object(
                         'type','source_record_changed','affected_members',a.changed_members,
                         'run_id',%s::uuid,'requires_review',true))
                       else jsonb_build_array(jsonb_build_object(
                         'type','source_record_changed','affected_members',a.changed_members,
                         'run_id',%s::uuid,'requires_review',true)) end,
                     revision=g.revision+1,updated_at=now()
                   from affected a where g.project_id=%s and g.domain_id=%s and g.master_id=a.master_id
                     and g.status<>'retired' returning g.master_id""",
                (project_id, domain_id, run_id, run_id, project_id, domain_id),
            ).fetchall()
            db.execute(
                """update arex_agent.mdm_relations r set status='review',
                     evidence=r.evidence || jsonb_build_object('review_reason','source_record_changed','review_run_id',%s::text)
                   where r.project_id=%s and r.domain_id=%s and r.status='confirmed'
                     and exists (select 1 from mdm_changed_records c where
                       (c.source_id=r.left_source_id and c.record_key=r.left_record_key) or
                       (c.source_id=r.right_source_id and c.record_key=r.right_record_key))""",
                (run_id, project_id, domain_id),
            )
            decisions_for_review = db.execute(
                """update arex_agent.mdm_candidates c set
                     decision=coalesce(c.decision,'{}'::jsonb) || jsonb_build_object(
                       'review_required',true,'review_reason','source_record_changed',
                       'review_run_id',%s::text,'review_flagged_at',now()),updated_at=now()
                   where c.project_id=%s and c.domain_id=%s and c.run_id<>%s::uuid
                     and c.decision is not null
                     and coalesce(c.decision->>'review_required','false')<>'true'
                     and exists (select 1 from arex_agent.consolidation_sources s
                       where s.project_id=c.project_id and s.source_id=c.left_source_id)
                     and exists (select 1 from arex_agent.consolidation_sources s
                       where s.project_id=c.project_id and s.source_id=c.right_source_id)
                     and exists (select 1 from mdm_changed_records changed where
                       (changed.source_id=c.left_source_id and changed.record_key=c.left_record_key) or
                       (changed.source_id=c.right_source_id and changed.record_key=c.right_record_key))
                   returning c.candidate_id""",
                (run_id, project_id, domain_id, run_id),
            ).fetchall()
            changes["candidate_decisions_flagged_for_review"] = len(decisions_for_review)
            unflagged_removed_source_decisions = db.execute(
                """select count(*) from arex_agent.mdm_candidates c
                   where c.project_id=%s and c.domain_id=%s and c.run_id<>%s::uuid
                     and c.decision is not null
                     and coalesce(c.decision->>'review_required','false')<>'true'
                     and (not exists (select 1 from arex_agent.consolidation_sources s
                       where s.project_id=c.project_id and s.source_id=c.left_source_id)
                       or not exists (select 1 from arex_agent.consolidation_sources s
                       where s.project_id=c.project_id and s.source_id=c.right_source_id))
                     and exists (select 1 from mdm_changed_records changed where
                       (changed.source_id=c.left_source_id and changed.record_key=c.left_record_key) or
                       (changed.source_id=c.right_source_id and changed.record_key=c.right_record_key))""",
                (project_id, domain_id, run_id),
            ).fetchone()[0]
            changes["decisions_for_removed_sources_recorded_in_audit"] = unflagged_removed_source_decisions
            if decisions_for_review:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id,
                       "candidate_decisions_flagged_for_review", run_id,
                       {"candidate_count": len(decisions_for_review), "reason": "source_record_changed"})
            if unflagged_removed_source_decisions:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id,
                       "candidate_decisions_review_source_removed", run_id,
                       {"candidate_count": unflagged_removed_source_decisions,
                        "reason": "decision retained on historical run; source no longer authorized/current"})

            if not had_snapshot:
                # Primera implantación del historial de filas: solo entonces se
                # usa el hash de fuente antiguo como fallback conservador.
                legacy_affected = db.execute(
                    """with affected as (
                           select m.master_id,count(*) as changed_members
                           from arex_agent.mdm_golden_members m
                           where m.project_id=%s and m.domain_id=%s
                             and coalesce(%s::jsonb->>m.source_id::text,'')<>m.source_fingerprint
                           group by m.master_id
                       ) update arex_agent.mdm_golden_records g set status='conflict',
                         conflicts=g.conflicts || jsonb_build_array(jsonb_build_object(
                           'type','legacy_source_revision_changed','affected_members',a.changed_members,
                           'run_id',%s::uuid,'requires_review',true)),
                         revision=g.revision+1,updated_at=now()
                       from affected a where g.project_id=%s and g.domain_id=%s and g.master_id=a.master_id
                         and g.status<>'retired' returning g.master_id""",
                    (project_id, domain_id, Jsonb(fingerprints), run_id, project_id, domain_id),
                ).fetchall()
                changes["legacy_golden_records_flagged_for_review"] = len(legacy_affected)
                db.execute(
                    """update arex_agent.mdm_relations r set status='review',
                         evidence=r.evidence || jsonb_build_object('review_reason','legacy_source_revision_changed','review_run_id',%s::text)
                       where r.project_id=%s and r.domain_id=%s and r.status='confirmed'
                         and exists (select 1 from arex_agent.mdm_golden_members m
                           where m.project_id=r.project_id and m.domain_id=r.domain_id
                             and coalesce(%s::jsonb->>m.source_id::text,'')<>m.source_fingerprint
                             and ((m.source_id=r.left_source_id and m.record_key=r.left_record_key) or
                                  (m.source_id=r.right_source_id and m.record_key=r.right_record_key)))""",
                    (run_id, project_id, domain_id, Jsonb(fingerprints)),
                )
            db.execute(
                """delete from arex_agent.mdm_record_fingerprints old
                   where old.project_id=%s and old.domain_id=%s
                     and not exists (select 1 from mdm_record_stage new
                                     where new.source_id=old.source_id and new.record_key=old.record_key)""",
                (project_id, domain_id),
            )
            db.execute(
                """insert into arex_agent.mdm_record_fingerprints
                   (project_id,domain_id,source_id,record_key,record_fingerprint,source_revision,last_run_id,scope,owner_id)
                   select %s,%s,new.source_id,new.record_key,new.record_fingerprint,new.source_revision,%s,%s,%s
                   from mdm_record_stage new
                   on conflict (project_id,domain_id,source_id,record_key) do update set
                     record_fingerprint=excluded.record_fingerprint,source_revision=excluded.source_revision,
                     last_run_id=excluded.last_run_id,scope=excluded.scope,owner_id=excluded.owner_id,updated_at=now()""",
                (project_id, domain_id, run_id, scope, owner_id),
            )
            changes["golden_records_flagged_for_review"] = len(affected)
            if changes["records_changed"]:
                db.execute(
                    "update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                    (project_id, domain_id),
                )
            for name in ("records_added", "records_modified", "records_deleted", "records_unchanged"):
                if expected_record_changes.get(name) != changes[name]:
                    raise MdmStorageError("El snapshot de fingerprints cambió concurrentemente; repite el análisis.", 409)
            values = []
            for candidate in candidates:
                left, right = candidate["left"], candidate["right"]
                decision = candidate.get("decision")
                values.append((
                    project_id, domain_id, run_id, candidate["candidate_id"], scope, owner_id,
                    left["source_id"], left["record_key"], right["source_id"], right["record_key"],
                    candidate["score"], candidate["status"], Jsonb({key: value for key, value in candidate.items()
                                                                     if key != "decision"}),
                    Jsonb(decision) if decision is not None else None,
                ))
            if values:
                db.cursor().executemany(
                    """insert into arex_agent.mdm_candidates
                       (project_id,domain_id,run_id,candidate_id,scope,owner_id,left_source_id,left_record_key,
                        right_source_id,right_record_key,score,status,payload,decision)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    values,
                )
            metrics = {**metrics, **changes, "candidates_for_review": len(candidates)}
            db.execute(
                """update arex_agent.mdm_runs set source_fingerprints=%s,metrics=%s,status='completed',
                   stage='completed',progress=1,execution_state=%s,finished_at=now(),heartbeat_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s and status='running'""",
                (Jsonb(fingerprints), Jsonb(metrics), Jsonb(execution_state), project_id, domain_id, run_id),
            )
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_completed", run_id,
                   {"metrics": metrics, "candidate_count": len(candidates)})
            if changes["records_changed"]:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id, "source_records_reconciled", run_id,
                       changes)
            return {"run_id": run_id, "domain_id": domain_id, "revision": domain_revision,
                    "status": "completed", "metrics": metrics, "candidate_count": len(candidates),
                    "stage": "completed", "progress": 1.0, "execution_state": execution_state}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def save_domain(project_id: str, domain_id: str, owner_id: str, company_id: str | None,
                definition: dict[str, Any], expected_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            current = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if current is None:
                if expected_revision != 0:
                    raise MdmStorageError("El dominio cambió o ya no existe; recarga antes de guardar.", 409)
                revision = 1
                db.execute(
                    """insert into arex_agent.mdm_domains(project_id,domain_id,scope,owner_id,definition,revision)
                       values (%s,%s,%s,%s,%s,%s)""",
                    (project_id, domain_id, scope, owner_id, Jsonb(definition), revision),
                )
                action = "domain_created"
            else:
                if current[0] != expected_revision:
                    raise MdmStorageError("El dominio cambió en otra sesión; recarga antes de guardar.", 409)
                revision = current[0] + 1
                db.execute(
                    """update arex_agent.mdm_domains set definition=%s, revision=%s, updated_at=now()
                       where project_id=%s and domain_id=%s""",
                    (Jsonb(definition), revision, project_id, domain_id),
                )
                db.execute(
                    """update arex_agent.mdm_runs set status='stale',stage='stale',
                       error=jsonb_build_object('code','domain_revision_changed','message','La configuración del dominio cambió.'),
                       execution_state=execution_state || jsonb_build_object('stage','stale'),finished_at=coalesce(finished_at,now())
                       where project_id=%s and domain_id=%s and status in ('pending','running','cancellation_requested','completed')""",
                    (project_id, domain_id),
                )
                db.execute(
                    "update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                    (project_id, domain_id),
                )
                action = "domain_updated"
            _audit(db, project_id, domain_id, scope, owner_id, owner_id, action, domain_id,
                   {"revision": revision})
            return {"domain_id": domain_id, **deepcopy(definition), "revision": revision}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def create_run(project_id: str, domain_id: str, run_id: str, owner_id: str, company_id: str | None,
               actor_id: str, domain_revision: int, algorithm_version: str,
               fingerprints: dict[str, str], metrics: dict[str, Any], candidates: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            current = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not current:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if current[0] != domain_revision:
                raise MdmStorageError("El dominio cambió durante el análisis; genera candidatos nuevamente.", 409)
            db.execute(
                """insert into arex_agent.mdm_runs
                   (project_id,domain_id,run_id,scope,owner_id,domain_revision,algorithm_version,source_fingerprints,metrics,status,created_by)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,%s,'completed',%s)""",
                (project_id, domain_id, run_id, scope, owner_id, domain_revision, algorithm_version,
                 Jsonb(fingerprints), Jsonb(metrics), actor_id),
            )
            values = []
            for candidate in candidates:
                left, right = candidate["left"], candidate["right"]
                values.append((
                    project_id, domain_id, run_id, candidate["candidate_id"], scope, owner_id,
                    left["source_id"], left["record_key"], right["source_id"], right["record_key"],
                    candidate["score"], candidate["status"], Jsonb(candidate),
                ))
            if values:
                db.cursor().executemany(
                    """insert into arex_agent.mdm_candidates
                       (project_id,domain_id,run_id,candidate_id,scope,owner_id,left_source_id,left_record_key,
                        right_source_id,right_record_key,score,status,payload)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    values,
                )
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_completed", run_id,
                   {"metrics": metrics, "candidate_count": len(candidates)})
            return {"run_id": run_id, "domain_id": domain_id, "revision": domain_revision,
                    "status": "completed", "metrics": metrics, "candidate_count": len(candidates)}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_runs(project_id: str, domain_id: str, owner_id: str, company_id: str | None,
              *, offset: int = 0, limit: int = 50) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                """select run_id::text, domain_revision, algorithm_version, source_fingerprints, metrics, status,
                          created_at,stage,progress,processed_count,total_count,execution_state,error,cancel_reason,
                          started_at,finished_at,worker_instance
                   from arex_agent.mdm_runs where project_id=%s and domain_id=%s
                   order by created_at desc,run_id desc offset %s limit %s""",
                (project_id, domain_id, offset, limit),
            ).fetchall()
            total = db.execute(
                "select count(*) from arex_agent.mdm_runs where project_id=%s and domain_id=%s",
                (project_id, domain_id),
            ).fetchone()[0]
            items = [{
                "run_id": row[0], "revision": row[1], "algorithm_version": row[2],
                "source_fingerprints": row[3], "metrics": row[4], "status": row[5], "created_at": row[6].isoformat(),
                "stage": row[7], "progress": row[8], "processed_count": row[9], "total_count": row[10],
                "execution_state": row[11], "error": row[12], "cancel_reason": row[13],
                "started_at": row[14].isoformat() if row[14] else None,
                "finished_at": row[15].isoformat() if row[15] else None, "worker_instance": row[16],
            } for row in rows]
            return {"runs": items, "offset": offset, "limit": limit, "total": total}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
            company_id: str | None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select domain_revision, source_fingerprints, metrics, status, created_at,algorithm_version,
                          stage,progress,processed_count,total_count,execution_state,error,cancel_reason,
                          started_at,finished_at,worker_instance
                   from arex_agent.mdm_runs where project_id=%s and domain_id=%s and run_id=%s""",
                (project_id, domain_id, run_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("Ejecución MDM no disponible.", 404)
            return {
                "run_id": run_id, "revision": row[0], "source_fingerprints": row[1],
                "metrics": row[2], "status": row[3], "created_at": row[4].isoformat(),
                "algorithm_version": row[5], "stage": row[6], "progress": row[7],
                "processed_count": row[8], "total_count": row[9], "execution_state": row[10],
                "error": row[11], "cancel_reason": row[12],
                "started_at": row[13].isoformat() if row[13] else None,
                "finished_at": row[14].isoformat() if row[14] else None, "worker_instance": row[15],
            }
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_record_fingerprints(project_id: str, domain_id: str, owner_id: str,
                            company_id: str | None) -> dict[tuple[str, str], str]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                """select source_id::text,record_key,record_fingerprint
                   from arex_agent.mdm_record_fingerprints where project_id=%s and domain_id=%s
                   order by source_id,record_key""",
                (project_id, domain_id),
            ).fetchall()
            return {(row[0], row[1]): row[2] for row in rows}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_latest_completed_run(project_id: str, domain_id: str, owner_id: str,
                             company_id: str | None) -> dict[str, Any] | None:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select run_id::text,domain_revision,source_fingerprints,metrics,created_at,algorithm_version
                   from arex_agent.mdm_runs where project_id=%s and domain_id=%s and status='completed'
                   order by created_at desc,run_id desc limit 1""",
                (project_id, domain_id),
            ).fetchone()
            if not row:
                return None
            return {"run_id": row[0], "revision": row[1], "source_fingerprints": row[2],
                    "metrics": row[3], "created_at": row[4].isoformat(), "algorithm_version": row[5]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_incremental_candidate_snapshot(project_id: str, domain_id: str, owner_id: str,
                                       company_id: str | None, *, domain_revision: int,
                                       algorithm_version: str, max_candidates: int) -> dict[str, Any]:
    """Carga un snapshot completo solo cuando la revisión/configuración permite reutilizarlo."""
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            previous = db.execute(
                """select run_id::text,domain_revision,algorithm_version,metrics
                   from arex_agent.mdm_runs where project_id=%s and domain_id=%s and status in ('completed','stale')
                   order by created_at desc,run_id desc limit 1""",
                (project_id, domain_id),
            ).fetchone()
            if not previous:
                return {"eligible": False, "reason": "no_previous_completed_run", "candidates": []}
            if previous[1] != domain_revision:
                return {"eligible": False, "reason": "domain_revision_changed", "candidates": []}
            if previous[2] != algorithm_version:
                return {"eligible": False, "reason": "algorithm_version_changed", "candidates": []}
            metrics = previous[3] or {}
            if metrics.get("candidate_search_complete") is not True:
                return {"eligible": False, "reason": "previous_search_incomplete", "candidates": []}
            fingerprint_state = db.execute(
                """select count(*),count(*) filter (where last_run_id<>%s::uuid)
                   from arex_agent.mdm_record_fingerprints where project_id=%s and domain_id=%s""",
                (previous[0], project_id, domain_id),
            ).fetchone()
            if fingerprint_state[1] != 0:
                return {"eligible": False, "reason": "fingerprint_baseline_mismatch", "candidates": []}
            count = db.execute(
                """select count(*) from arex_agent.mdm_candidates
                   where project_id=%s and domain_id=%s and run_id=%s""",
                (project_id, domain_id, previous[0]),
            ).fetchone()[0]
            if count > max_candidates:
                return {"eligible": False, "reason": "previous_candidate_limit_exceeded", "candidates": []}
            rows = db.execute(
                """select payload,status,decision from arex_agent.mdm_candidates
                   where project_id=%s and domain_id=%s and run_id=%s
                   order by candidate_id""",
                (project_id, domain_id, previous[0]),
            ).fetchall()
            candidates = []
            for payload, status, decision in rows:
                candidate = dict(payload)
                candidate["status"] = status
                candidate["decision"] = decision
                candidates.append(candidate)
            return {"eligible": True, "reason": "compatible_complete_snapshot",
                    "previous_run_id": previous[0], "candidates": candidates,
                    "candidate_count": count}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def mark_interrupted_run(project_id: str, domain_id: str, run_id: str, owner_id: str,
                         company_id: str | None, actor_id: str, reason: str = "server_restart") -> bool:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            row = db.execute(
                """update arex_agent.mdm_runs set status='failed',stage='interrupted',
                   error=%s,execution_state=execution_state || %s,finished_at=now(),heartbeat_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s
                   and status in ('pending','running','cancellation_requested') returning run_id""",
                (Jsonb({"code": reason, "message": "La ejecución no está activa en este proceso y no se reanudó automáticamente."}),
                 Jsonb({"stage": "interrupted", "interruption_reason": reason}),
                 project_id, domain_id, run_id),
            ).fetchone()
            if row:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_interrupted", run_id,
                       {"reason": reason})
            return row is not None
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def mark_run_stale(project_id: str, domain_id: str, run_id: str, owner_id: str,
                   company_id: str | None, actor_id: str, reason: str) -> None:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            db.execute(
                "update arex_agent.mdm_runs set status='stale' where project_id=%s and domain_id=%s and run_id=%s",
                (project_id, domain_id, run_id),
            )
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_run_stale", run_id,
                   {"reason": reason})
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_candidates(project_id: str, domain_id: str, run_id: str, owner_id: str,
                    company_id: str | None, *, offset: int, limit: int, status: str | None = None,
                    search: str | None = None, strategy: str | None = None,
                    has_contradiction: bool | None = None,
                    source_id: str | None = None,
                    min_score: float | None = None, max_score: float | None = None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            exists = db.execute(
                "select 1 from arex_agent.mdm_runs where project_id=%s and domain_id=%s and run_id=%s",
                (project_id, domain_id, run_id),
            ).fetchone()
            if not exists:
                raise MdmStorageError("Ejecución MDM no disponible.", 404)
            conditions = ["project_id=%s", "domain_id=%s", "run_id=%s"]
            parameters: list[Any] = [project_id, domain_id, run_id]
            if status:
                conditions.append("status=%s")
                parameters.append(status)
            if search:
                conditions.append("payload::text ilike %s")
                parameters.append(f"%{search.strip()}%")
            if strategy:
                conditions.append(
                    "exists (select 1 from jsonb_array_elements_text(coalesce(payload->'blocking_strategies','[]'::jsonb)) as blocking(strategy_name) "
                    "where blocking.strategy_name=%s or blocking.strategy_name=%s)"
                )
                parameters.extend((strategy, f"{strategy}:subdivision"))
            if source_id:
                conditions.append("(left_source_id=%s or right_source_id=%s)")
                parameters.extend((source_id, source_id))
            if has_contradiction is not None:
                conditions.append("(jsonb_array_length(coalesce(payload->'contradictions','[]'::jsonb))>0)=%s")
                parameters.append(has_contradiction)
            if min_score is not None:
                conditions.append("score >= %s")
                parameters.append(min_score)
            if max_score is not None:
                conditions.append("score <= %s")
                parameters.append(max_score)
            where = " and ".join(conditions)
            count = db.execute(
                f"select count(*) from arex_agent.mdm_candidates where {where}", parameters,
            ).fetchone()[0]
            rows = db.execute(
                f"""select candidate_id::text,score,status,payload,decision from arex_agent.mdm_candidates
                    where {where} order by score desc,candidate_id offset %s limit %s""",
                (*parameters, offset, limit),
            ).fetchall()
            return {"total": count, "offset": offset, "limit": limit,
                    "candidates": [{**row[3], "candidate_id": row[0], "score": row[1], "status": row[2], "decision": row[4]} for row in rows]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def _member_payload(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_id": record["source_id"], "record_key": record["record_key"],
        "record_fingerprint": record_fingerprint(record),
        "source_name": record.get("source_name"), "source_revision": record.get("source_revision"),
        "source_fingerprint": record["source_fingerprint"], "source_priority": record.get("source_priority", 100),
        "source_updated_at": record.get("source_updated_at"), "attributes": record.get("attributes", {}),
        "canonical_attributes": record.get("canonical_attributes", record.get("attributes", {})),
        "normalized": record.get("normalized", {}), "dictionary_hits": record.get("dictionary_hits", []),
    }


def apply_decision(project_id: str, domain_id: str, run_id: str, candidate_id: str, owner_id: str,
                   company_id: str | None, actor_id: str, expected_revision: int,
                   definition: dict[str, Any], decision: str, reason: str,
                   conditions: dict[str, Any]) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not domain:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if domain[0] != expected_revision:
                raise MdmStorageError("El dominio cambió; recarga antes de decidir.", 409)
            row = db.execute(
                """select payload,status,decision from arex_agent.mdm_candidates
                   where project_id=%s and domain_id=%s and run_id=%s and candidate_id=%s for update""",
                (project_id, domain_id, run_id, candidate_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("Candidato MDM no disponible.", 404)
            candidate, previous_status, previous_decision = row
            if previous_decision and previous_decision.get("decision") != "defer":
                raise MdmStorageError("El candidato ya tiene una decisión; sepáralo o revierte la relación antes de decidir otra vez.", 409)
            if decision == "duplicate" and candidate.get("contradictions"):
                raise MdmStorageError("Una contradicción crítica bloquea la confirmación de identidad.", 409)
            if decision == "duplicate":
                left, right = candidate["left"], candidate["right"]
                references = [(left["source_id"], left["record_key"]), (right["source_id"], right["record_key"])]
                membership_rows = db.execute(
                    """select source_id::text,record_key,master_id::text from arex_agent.mdm_golden_members
                       where project_id=%s and domain_id=%s and ((source_id=%s and record_key=%s) or (source_id=%s and record_key=%s))
                       for update""",
                    (project_id, domain_id, references[0][0], references[0][1], references[1][0], references[1][1]),
                ).fetchall()
                groups = list(dict.fromkeys(row[2] for row in membership_rows))
                member_rows = []
                if groups:
                    member_rows = db.execute(
                        """select m.master_id::text,m.record_data,m.normalized_data,rf.record_fingerprint
                           from arex_agent.mdm_golden_members m
                           left join arex_agent.mdm_record_fingerprints rf
                             on rf.project_id=m.project_id and rf.domain_id=m.domain_id
                            and rf.source_id=m.source_id and rf.record_key=m.record_key
                           where m.project_id=%s and m.domain_id=%s and m.master_id=any(%s)
                           order by m.created_at""",
                        (project_id, domain_id, [UUID(group_id) for group_id in groups]),
                    ).fetchall()
                    if any(
                        item[3] is None or record_fingerprint(item[1]) != item[3]
                        for item in member_rows
                    ):
                        raise MdmStorageError(
                            "El grupo contiene registros de origen modificados o ausentes; revísalos antes de confirmar.", 409,
                        )
                member_by_key = {
                    (item["source_id"], item["record_key"]): item
                    for item in ({**row[1], "normalized": row[2]} for row in member_rows)
                }
                for record in (left, right):
                    member_by_key[(record["source_id"], record["record_key"])] = record
                members = list(member_by_key.values())
                for attribute in definition["attributes"]:
                    if not attribute.get("block_if_different"):
                        continue
                    values = {member.get("normalized", {}).get(attribute["attribute_id"]) for member in members}
                    values.discard(None)
                    if len(values) > 1:
                        raise MdmStorageError(
                            f"El grupo maestro contiene una contradicción en «{attribute['name']}»; separa o resuelve el conflicto antes de fusionar.", 409,
                        )
                master_id = groups[0] if groups else str(uuid4())
                overrides: dict[str, Any] = {}
                if groups:
                    override_rows = db.execute(
                        "select overrides from arex_agent.mdm_golden_records where project_id=%s and domain_id=%s and master_id=any(%s)",
                        (project_id, domain_id, [UUID(group_id) for group_id in groups]),
                    ).fetchall()
                    for override_row in override_rows:
                        for attribute_id, value in override_row[0].items():
                            if attribute_id in overrides and overrides[attribute_id] != value:
                                raise MdmStorageError("Los grupos tienen excepciones manuales incompatibles.", 409)
                            overrides[attribute_id] = value
                attributes, conflicts = consolidate_attributes(members, definition["attributes"], overrides=overrides)
                if not groups:
                    db.execute(
                        """insert into arex_agent.mdm_golden_records(project_id,domain_id,master_id,scope,owner_id,attributes,overrides,conflicts,status)
                           values (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (project_id, domain_id, master_id, scope, owner_id, Jsonb(attributes), Jsonb(overrides), Jsonb(conflicts),
                         "conflict" if conflicts else "active"),
                    )
                elif len(groups) == 1:
                    db.execute(
                        """update arex_agent.mdm_golden_records set attributes=%s,overrides=%s,conflicts=%s,status=%s,
                           revision=revision+1,updated_at=now() where project_id=%s and domain_id=%s and master_id=%s""",
                        (Jsonb(attributes), Jsonb(overrides), Jsonb(conflicts), "conflict" if conflicts else "active",
                         project_id, domain_id, master_id),
                    )
                else:
                    for losing_id in groups[1:]:
                        db.execute(
                            "update arex_agent.mdm_golden_members set master_id=%s where project_id=%s and domain_id=%s and master_id=%s",
                            (master_id, project_id, domain_id, losing_id),
                        )
                        db.execute(
                            "delete from arex_agent.mdm_golden_records where project_id=%s and domain_id=%s and master_id=%s",
                            (project_id, domain_id, losing_id),
                        )
                    db.execute(
                        """update arex_agent.mdm_golden_records set attributes=%s,overrides=%s,conflicts=%s,status=%s,
                           revision=revision+1,updated_at=now() where project_id=%s and domain_id=%s and master_id=%s""",
                        (Jsonb(attributes), Jsonb(overrides), Jsonb(conflicts), "conflict" if conflicts else "active",
                         project_id, domain_id, master_id),
                    )
                for record in (left, right):
                    member = _member_payload(record)
                    db.execute(
                        """insert into arex_agent.mdm_golden_members
                           (project_id,domain_id,master_id,scope,owner_id,source_id,record_key,source_fingerprint,record_data,normalized_data)
                           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           on conflict (project_id,domain_id,source_id,record_key) do update set
                           master_id=excluded.master_id,source_fingerprint=excluded.source_fingerprint,
                           record_data=excluded.record_data,normalized_data=excluded.normalized_data""",
                        (project_id, domain_id, master_id, scope, owner_id, member["source_id"], member["record_key"],
                         member["source_fingerprint"], Jsonb(member), Jsonb(member["normalized"])),
                    )
                candidate_status = "confirmed"
                details = {"master_id": master_id, "member_count": len(members)}
            elif decision in {"alias", "equivalent", "oem_reference", "substitution", "compatible"}:
                left, right = candidate["left"], candidate["right"]
                relation_id = str(uuid4())
                db.execute(
                    """insert into arex_agent.mdm_relations
                       (project_id,domain_id,relation_id,scope,owner_id,relation_type,directed,left_source_id,left_record_key,
                        right_source_id,right_record_key,conditions,evidence,created_by)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (project_id, domain_id, relation_id, scope, owner_id, decision, decision == "substitution",
                     left["source_id"], left["record_key"], right["source_id"], right["record_key"],
                     Jsonb(conditions), Jsonb({"candidate_id": candidate_id, "score": candidate["score"], "evidence": candidate["evidence"]}), actor_id),
                )
                candidate_status = "related"
                details = {"relation_id": relation_id, "relation_type": decision}
            elif decision == "not_match":
                candidate_status = "rejected"
                details = {}
            else:
                candidate_status = "deferred"
                details = {}
            decision_payload = {
                "decision": decision, "reason": reason, "conditions": conditions,
                "actor_id": actor_id, "decided_at": _now_iso(), **details,
            }
            db.execute(
                """update arex_agent.mdm_candidates set status=%s,decision=%s,updated_at=now()
                   where project_id=%s and domain_id=%s and run_id=%s and candidate_id=%s""",
                (candidate_status, Jsonb(decision_payload), project_id, domain_id, run_id, candidate_id),
            )
            if decision == "duplicate":
                db.execute(
                    "update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                    (project_id, domain_id),
                )
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "candidate_decided", candidate_id,
                   {"previous_status": previous_status, "previous_decision": previous_decision, **decision_payload})
            return {"candidate_id": candidate_id, "status": candidate_status, "decision": decision_payload}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_golden_records(project_id: str, domain_id: str, owner_id: str,
                        company_id: str | None, *, offset: int, limit: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                "select count(*) from arex_agent.mdm_golden_records where project_id=%s and domain_id=%s",
                (project_id, domain_id),
            ).fetchone()[0]
            rows = db.execute(
                """select g.master_id::text,g.attributes,g.conflicts,g.status,g.revision,g.created_at,g.updated_at,
                          count(m.record_key) as member_count
                   from arex_agent.mdm_golden_records g left join arex_agent.mdm_golden_members m
                     on m.project_id=g.project_id and m.domain_id=g.domain_id and m.master_id=g.master_id
                   where g.project_id=%s and g.domain_id=%s group by g.project_id,g.domain_id,g.master_id
                   order by g.updated_at desc offset %s limit %s""",
                (project_id, domain_id, offset, limit),
            ).fetchall()
            return {"total": total, "offset": offset, "limit": limit, "records": [
                {"master_id": row[0], "attributes": row[1], "conflicts": row[2], "status": row[3],
                 "revision": row[4], "created_at": row[5].isoformat(), "updated_at": row[6].isoformat(), "member_count": row[7]}
                for row in rows
            ]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_golden_members(project_id: str, domain_id: str, master_id: str, owner_id: str,
                        company_id: str | None, *, offset: int, limit: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                "select count(*) from arex_agent.mdm_golden_members where project_id=%s and domain_id=%s and master_id=%s",
                (project_id, domain_id, master_id),
            ).fetchone()[0]
            rows = db.execute(
                """select source_id::text,record_key,source_fingerprint,record_data,normalized_data,created_at
                   from arex_agent.mdm_golden_members where project_id=%s and domain_id=%s and master_id=%s
                   order by source_id,record_key offset %s limit %s""",
                (project_id, domain_id, master_id, offset, limit),
            ).fetchall()
            return {"total": total, "offset": offset, "limit": limit, "members": [
                {"source_id": row[0], "record_key": row[1], "source_fingerprint": row[2],
                 "record": row[3], "normalized": row[4], "created_at": row[5].isoformat()} for row in rows
            ]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def set_golden_override(project_id: str, domain_id: str, master_id: str, owner_id: str,
                        company_id: str | None, actor_id: str, expected_revision: int,
                        attribute_id: str, value: Any, reason: str,
                        definition: dict[str, Any]) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            if attribute_id not in {item["attribute_id"] for item in definition["attributes"]}:
                raise MdmStorageError("El atributo no pertenece al dominio.", 422)
            row = db.execute(
                """select attributes,overrides,revision from arex_agent.mdm_golden_records
                   where project_id=%s and domain_id=%s and master_id=%s for update""",
                (project_id, domain_id, master_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("Golden Record no disponible.", 404)
            if row[2] != expected_revision:
                raise MdmStorageError("El Golden Record cambió; recarga antes de corregirlo.", 409)
            overrides = deepcopy(row[1])
            overrides[attribute_id] = {"value": value, "reason": reason, "actor_id": actor_id, "recorded_at": _now_iso()}
            member_rows = db.execute(
                """select record_data,normalized_data from arex_agent.mdm_golden_members
                   where project_id=%s and domain_id=%s and master_id=%s order by created_at""",
                (project_id, domain_id, master_id),
            ).fetchall()
            members = [{**item[0], "normalized": item[1]} for item in member_rows]
            effective_overrides = {key: item["value"] for key, item in overrides.items()}
            attributes, conflicts = consolidate_attributes(members, definition["attributes"], overrides=effective_overrides)
            attributes[attribute_id]["provenance"] = {"strategy": "manual", "actor_id": actor_id,
                                                        "reason": reason, "recorded_at": overrides[attribute_id]["recorded_at"]}
            db.execute(
                """update arex_agent.mdm_golden_records set attributes=%s,overrides=%s,conflicts=%s,status=%s,
                   revision=revision+1,updated_at=now() where project_id=%s and domain_id=%s and master_id=%s""",
                (Jsonb(attributes), Jsonb(overrides), Jsonb(conflicts), "conflict" if conflicts else "active",
                 project_id, domain_id, master_id),
            )
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "golden_attribute_overridden", master_id,
                   {"attribute_id": attribute_id, "reason": reason, "new_revision": expected_revision + 1})
            return {"master_id": master_id, "attributes": attributes, "conflicts": conflicts,
                    "revision": expected_revision + 1, "status": "conflict" if conflicts else "active"}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def remove_golden_member(project_id: str, domain_id: str, master_id: str, source_id: str,
                         record_key: str, owner_id: str, company_id: str | None, actor_id: str,
                         expected_revision: int, definition: dict[str, Any]) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            master = db.execute(
                """select overrides,revision from arex_agent.mdm_golden_records
                   where project_id=%s and domain_id=%s and master_id=%s for update""",
                (project_id, domain_id, master_id),
            ).fetchone()
            if not master:
                raise MdmStorageError("Golden Record no disponible.", 404)
            if master[1] != expected_revision:
                raise MdmStorageError("El Golden Record cambió; recarga antes de separar el registro.", 409)
            removed = db.execute(
                """delete from arex_agent.mdm_golden_members where project_id=%s and domain_id=%s
                   and master_id=%s and source_id=%s and record_key=%s returning record_key""",
                (project_id, domain_id, master_id, source_id, record_key),
            ).fetchone()
            if not removed:
                raise MdmStorageError("El registro de origen no pertenece a este Golden Record.", 404)
            db.execute(
                """update arex_agent.mdm_candidates set status='deferred',
                   decision=jsonb_build_object('decision','defer','reason','member_removed','actor_id',%s,'decided_at',now()),updated_at=now()
                   where project_id=%s and domain_id=%s and status='confirmed' and decision->>'decision'='duplicate'
                   and ((payload #>> '{left,source_id}'=%s and payload #>> '{left,record_key}'=%s)
                     or (payload #>> '{right,source_id}'=%s and payload #>> '{right,record_key}'=%s))""",
                (actor_id, project_id, domain_id, source_id, record_key, source_id, record_key),
            )
            member_rows = db.execute(
                """select record_data,normalized_data from arex_agent.mdm_golden_members
                   where project_id=%s and domain_id=%s and master_id=%s order by created_at""",
                (project_id, domain_id, master_id),
            ).fetchall()
            if not member_rows:
                db.execute("delete from arex_agent.mdm_golden_records where project_id=%s and domain_id=%s and master_id=%s",
                           (project_id, domain_id, master_id))
                result = {"master_id": master_id, "deleted": True, "member_count": 0}
            else:
                members = [{**item[0], "normalized": item[1]} for item in member_rows]
                overrides = {key: value["value"] for key, value in master[0].items()}
                attributes, conflicts = consolidate_attributes(members, definition["attributes"], overrides=overrides)
                status = "conflict" if conflicts else "active"
                db.execute(
                    """update arex_agent.mdm_golden_records set attributes=%s,conflicts=%s,status=%s,
                       revision=revision+1,updated_at=now() where project_id=%s and domain_id=%s and master_id=%s""",
                    (Jsonb(attributes), Jsonb(conflicts), status, project_id, domain_id, master_id),
                )
                result = {"master_id": master_id, "deleted": False, "member_count": len(members),
                          "attributes": attributes, "conflicts": conflicts, "status": status,
                          "revision": expected_revision + 1}
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "golden_member_removed", master_id,
                   {"source_id": source_id, "record_key": record_key, "revision": expected_revision + 1})
            return result
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_relations(project_id: str, domain_id: str, owner_id: str,
                   company_id: str | None, *, offset: int, limit: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                "select count(*) from arex_agent.mdm_relations where project_id=%s and domain_id=%s",
                (project_id, domain_id),
            ).fetchone()[0]
            rows = db.execute(
                """select relation_id::text,relation_type,directed,left_source_id::text,left_record_key,
                          right_source_id::text,right_record_key,conditions,evidence,status,created_at
                   from arex_agent.mdm_relations where project_id=%s and domain_id=%s
                   order by created_at desc offset %s limit %s""",
                (project_id, domain_id, offset, limit),
            ).fetchall()
            fields = ("relation_id", "relation_type", "directed", "left_source_id", "left_record_key",
                      "right_source_id", "right_record_key", "conditions", "evidence", "status")
            return {"total": total, "offset": offset, "limit": limit,
                    "relations": [{**dict(zip(fields, row[:-1])), "created_at": row[-1].isoformat()} for row in rows]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def delete_relation(project_id: str, domain_id: str, relation_id: str, owner_id: str,
                    company_id: str | None, actor_id: str, expected_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not domain:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if domain[0] != expected_revision:
                raise MdmStorageError("El dominio cambió; recarga antes de revertir la relación.", 409)
            relation = db.execute(
                """delete from arex_agent.mdm_relations where project_id=%s and domain_id=%s and relation_id=%s
                   returning evidence->>'candidate_id',relation_type""",
                (project_id, domain_id, relation_id),
            ).fetchone()
            if not relation:
                raise MdmStorageError("Relación MDM no disponible.", 404)
            candidate_id, relation_type = relation
            if candidate_id:
                db.execute(
                    """update arex_agent.mdm_candidates set status='deferred',
                       decision=jsonb_build_object('decision','defer','reason','relation_reverted','actor_id',%s::uuid,'decided_at',now()),updated_at=now()
                       where project_id=%s and domain_id=%s and candidate_id=%s""",
                    (actor_id, project_id, domain_id, candidate_id),
                )
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "relation_reverted", relation_id,
                   {"relation_type": relation_type, "candidate_id": candidate_id})
            return {"relation_id": relation_id, "removed": True, "candidate_id": candidate_id}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def save_dictionary_entry(project_id: str, domain_id: str, entry_id: str, owner_id: str,
                          company_id: str | None, actor_id: str, definition: dict[str, Any],
                          expected_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute("select definition,revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                                (project_id, domain_id)).fetchone()
            if not domain:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if definition["attribute_id"] not in {item["attribute_id"] for item in domain[0]["attributes"]}:
                raise MdmStorageError("El atributo no pertenece al dominio.", 422)
            current = db.execute(
                "select revision from arex_agent.mdm_dictionary_entries where project_id=%s and entry_id=%s for update",
                (project_id, entry_id),
            ).fetchone()
            if current is None and expected_revision != 0 or current is not None and current[0] != expected_revision:
                raise MdmStorageError("La entrada del diccionario cambió; recarga antes de guardar.", 409)
            revision = (current[0] + 1) if current else 1
            if current:
                db.execute(
                    """update arex_agent.mdm_dictionary_entries set attribute_id=%s,original_value=%s,normalized_value=%s,
                       equivalence_type=%s,evidence=%s,revision=%s,updated_by=%s,updated_at=now()
                       where project_id=%s and entry_id=%s""",
                    (definition["attribute_id"], definition["original_value"], definition["normalized_value"],
                     definition["equivalence_type"], definition["evidence"], revision, actor_id, project_id, entry_id),
                )
                action = "dictionary_entry_updated"
            else:
                db.execute(
                    """insert into arex_agent.mdm_dictionary_entries
                       (project_id,domain_id,entry_id,scope,owner_id,attribute_id,original_value,normalized_value,
                        equivalence_type,evidence,revision,created_by,updated_by)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (project_id, domain_id, entry_id, scope, owner_id, definition["attribute_id"],
                     definition["original_value"], definition["normalized_value"], definition["equivalence_type"],
                     definition["evidence"], revision, actor_id, actor_id),
                )
                action = "dictionary_entry_created"
            domain_revision = domain[1] + 1
            db.execute(
                "update arex_agent.mdm_domains set revision=%s,updated_at=now() where project_id=%s and domain_id=%s",
                (domain_revision, project_id, domain_id),
            )
            db.execute(
                """update arex_agent.mdm_runs set status='stale',stage='stale',
                   error=jsonb_build_object('code','domain_revision_changed','message','El diccionario del dominio cambió.'),
                   execution_state=execution_state || jsonb_build_object('stage','stale'),finished_at=coalesce(finished_at,now())
                   where project_id=%s and domain_id=%s and status in ('pending','running','cancellation_requested','completed')""",
                (project_id, domain_id),
            )
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, action, entry_id,
                   {"entry_revision": revision, "domain_revision": domain_revision})
            return {"entry_id": entry_id, **definition, "revision": revision, "domain_revision": domain_revision, "status": "active"}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_dictionary(project_id: str, domain_id: str, owner_id: str,
                    company_id: str | None, *, offset: int, limit: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                "select count(*) from arex_agent.mdm_dictionary_entries where project_id=%s and domain_id=%s and status='active'",
                (project_id, domain_id),
            ).fetchone()[0]
            rows = db.execute(
                """select entry_id::text,attribute_id,original_value,normalized_value,equivalence_type,evidence,
                          revision,created_by::text,created_at,updated_at
                   from arex_agent.mdm_dictionary_entries where project_id=%s and domain_id=%s and status='active'
                   order by updated_at desc offset %s limit %s""",
                (project_id, domain_id, offset, limit),
            ).fetchall()
            fields = ("entry_id", "attribute_id", "original_value", "normalized_value", "equivalence_type", "evidence", "revision", "created_by")
            return {"total": total, "offset": offset, "limit": limit, "entries": [
                {**dict(zip(fields, row[:8])), "created_at": row[8].isoformat(), "updated_at": row[9].isoformat()} for row in rows
            ]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def deactivate_dictionary_entry(project_id: str, domain_id: str, entry_id: str, owner_id: str,
                                company_id: str | None, actor_id: str,
                                expected_domain_revision: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute(
                "select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                (project_id, domain_id),
            ).fetchone()
            if not domain:
                raise MdmStorageError("Dominio MDM no disponible.", 404)
            if domain[0] != expected_domain_revision:
                raise MdmStorageError("El dominio cambió; recarga antes de desactivar la equivalencia.", 409)
            row = db.execute(
                """update arex_agent.mdm_dictionary_entries set status='inactive',revision=revision+1,
                   updated_by=%s,updated_at=now() where project_id=%s and domain_id=%s and entry_id=%s and status='active'
                   returning revision""",
                (actor_id, project_id, domain_id, entry_id),
            ).fetchone()
            if not row:
                raise MdmStorageError("La entrada no existe o ya fue desactivada.", 404)
            domain_revision = domain[0] + 1
            db.execute("update arex_agent.mdm_domains set revision=%s,updated_at=now() where project_id=%s and domain_id=%s",
                       (domain_revision, project_id, domain_id))
            db.execute("""update arex_agent.mdm_runs set status='stale',stage='stale',
                        error=jsonb_build_object('code','domain_revision_changed','message','El diccionario del dominio cambió.'),
                        execution_state=execution_state || jsonb_build_object('stage','stale'),finished_at=coalesce(finished_at,now())
                        where project_id=%s and domain_id=%s and status in ('pending','running','cancellation_requested','completed')""",
                       (project_id, domain_id))
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "dictionary_entry_deactivated", entry_id,
                   {"entry_revision": row[0], "domain_revision": domain_revision})
            return {"entry_id": entry_id, "status": "inactive", "revision": row[0], "domain_revision": domain_revision}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_audit(project_id: str, domain_id: str, owner_id: str,
               company_id: str | None, *, offset: int, limit: int) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            total = db.execute(
                "select count(*) from arex_agent.mdm_audit where project_id=%s and domain_id=%s",
                (project_id, domain_id),
            ).fetchone()[0]
            rows = db.execute(
                """select audit_id,actor_id::text,action,subject_id,details,created_at from arex_agent.mdm_audit
                   where project_id=%s and domain_id=%s order by audit_id desc offset %s limit %s""",
                (project_id, domain_id, offset, limit),
            ).fetchall()
            return {"total": total, "offset": offset, "limit": limit, "events": [
                {"audit_id": row[0], "actor_id": row[1], "action": row[2], "subject_id": row[3],
                 "details": row[4], "created_at": row[5].isoformat()} for row in rows
            ]}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def save_publication(project_id: str, domain_id: str, owner_id: str, company_id: str | None,
                     actor_id: str, source_id: str, domain_revision: int,
                     master_count: int, semantic_sha256: str,
                     expected_golden_state: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            domain = db.execute("select revision from arex_agent.mdm_domains where project_id=%s and domain_id=%s for update",
                                (project_id, domain_id)).fetchone()
            if not domain or domain[0] != domain_revision:
                raise MdmStorageError("El dominio cambió durante la publicación; no se actualizó el catálogo publicado.", 409)
            if expected_golden_state is not None:
                rows = db.execute(
                    """select master_id::text,revision,status,conflicts
                       from arex_agent.mdm_golden_records where project_id=%s and domain_id=%s
                       order by master_id for update""",
                    (project_id, domain_id),
                ).fetchall()
                current_state = [
                    {"master_id": row[0], "revision": row[1], "status": row[2], "conflicts": row[3]}
                    for row in rows
                ]
                expected_state = sorted(expected_golden_state, key=lambda item: item["master_id"])
                if current_state != expected_state:
                    raise MdmStorageError("Los Golden Records cambiaron durante la publicación; no se actualizó el catálogo.", 409)
            row = db.execute(
                """insert into arex_agent.mdm_publications
                   (project_id,domain_id,scope,owner_id,source_id,domain_revision,master_count,semantic_sha256,is_current)
                   values (%s,%s,%s,%s,%s,%s,%s,%s,true)
                   on conflict (project_id,domain_id) do update set source_id=excluded.source_id,
                   domain_revision=excluded.domain_revision,master_count=excluded.master_count,
                   semantic_sha256=excluded.semantic_sha256,is_current=true,
                   revision=arex_agent.mdm_publications.revision+1,
                   updated_at=now() returning revision,updated_at""",
                (project_id, domain_id, scope, owner_id, source_id, domain_revision, master_count, semantic_sha256),
            ).fetchone()
            _audit(db, project_id, domain_id, scope, owner_id, actor_id, "master_dataset_published", source_id,
                   {"master_count": master_count, "revision": row[0], "sha256": semantic_sha256})
            return {"source_id": source_id, "domain_revision": domain_revision, "master_count": master_count,
                    "semantic_sha256": semantic_sha256, "revision": row[0], "updated_at": row[1].isoformat()}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def list_member_source_fingerprints(project_id: str, domain_id: str, owner_id: str,
                                   company_id: str | None) -> dict[str, list[str]]:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            rows = db.execute(
                """select source_id::text,array_agg(distinct source_fingerprint)
                   from arex_agent.mdm_golden_members where project_id=%s and domain_id=%s group by source_id""",
                (project_id, domain_id),
            ).fetchall()
            return {row[0]: row[1] for row in rows}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def mark_changed_source_members(project_id: str, domain_id: str, source_id: str,
                                observed_fingerprint: str, owner_id: str,
                                company_id: str | None, actor_id: str) -> int:
    try:
        with postgres_storage.transaction(owner_id, company_id, exclusive=True) as (db, scope):
            affected = db.execute(
                """update arex_agent.mdm_golden_records g set status='conflict',
                   conflicts=case when exists (
                     select 1 from jsonb_array_elements(g.conflicts) item
                     where item->>'type'='source_changed' and item->>'source_id'=%s
                   ) then g.conflicts else g.conflicts || jsonb_build_array(
                     jsonb_build_object('type','source_changed','source_id',%s,'observed_fingerprint',%s)
                   ) end,
                   revision=revision+1,updated_at=now()
                   where g.project_id=%s and g.domain_id=%s and exists (
                     select 1 from arex_agent.mdm_golden_members m where m.project_id=g.project_id
                     and m.domain_id=g.domain_id and m.master_id=g.master_id and m.source_id=%s
                     and m.source_fingerprint<>%s
                   ) returning g.master_id::text""",
                (source_id, source_id, observed_fingerprint, project_id, domain_id, source_id, observed_fingerprint),
            ).fetchall()
            db.execute("update arex_agent.mdm_publications set is_current=false where project_id=%s and domain_id=%s",
                       (project_id, domain_id))
            if affected:
                _audit(db, project_id, domain_id, scope, owner_id, actor_id, "source_change_conflict", source_id,
                       {"observed_fingerprint": observed_fingerprint, "affected_golden_records": len(affected)})
            return len(affected)
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc


def get_publication(project_id: str, domain_id: str, owner_id: str,
                    company_id: str | None) -> dict[str, Any] | None:
    try:
        with postgres_storage.transaction(owner_id, company_id) as (db, _):
            row = db.execute(
                """select source_id::text,domain_revision,master_count,semantic_sha256,is_current,revision,updated_at
                   from arex_agent.mdm_publications where project_id=%s and domain_id=%s""",
                (project_id, domain_id),
            ).fetchone()
            if not row:
                return None
            return {"source_id": row[0], "domain_revision": row[1], "master_count": row[2],
                    "semantic_sha256": row[3], "is_current": row[4], "revision": row[5], "updated_at": row[6].isoformat()}
    except postgres_storage.StorageError as exc:
        raise _translate(exc) from exc
