"""Coordinación de ejecuciones ETL en segundo plano y cancelación cooperativa."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import os
from threading import Event, Lock
from time import monotonic
from typing import Any
from uuid import uuid4

import pandas as pd

from backend.services.consolidation import projects, transforms

def _configured_limit(name: str, default: int, maximum: int) -> int:
    try:
        return min(maximum, max(1, int(os.getenv(name, str(default)))))
    except ValueError:
        return default


MAX_CONCURRENT_EXECUTIONS = _configured_limit("AREX_ETL_MAX_CONCURRENT_EXECUTIONS", 2, 4)
MAX_CONCURRENT_PER_COMPANY = _configured_limit("AREX_ETL_MAX_CONCURRENT_PER_COMPANY", 1, 2)
MAX_RETAINED_EXECUTIONS = 256

_lock = Lock()
_jobs: dict[str, dict[str, Any]] = {}
_active_scopes: dict[str, int] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _scope(owner_id: str, company_id: str | None) -> str:
    return f"company:{company_id}" if company_id else f"user:{owner_id}"


def _prune_jobs() -> None:
    if len(_jobs) <= MAX_RETAINED_EXECUTIONS:
        return
    completed = sorted(
        (job for job in _jobs.values() if job["state"]["status"] in {"completed", "failed", "cancelled"}),
        key=lambda job: job["created_at"],
    )
    for job in completed[:len(_jobs) - MAX_RETAINED_EXECUTIONS]:
        _jobs.pop(job["state"]["execution_id"], None)


def submit(
    project_id: str,
    owner_id: str,
    company_id: str | None,
    pipeline_id: str,
) -> dict:
    scope = _scope(owner_id, company_id)
    with _lock:
        if _active_scopes.get(scope, 0) >= MAX_CONCURRENT_PER_COMPANY:
            raise projects.ConsolidationError("Ya hay una ejecución en curso para esta empresa.", 429)
        active = sum(job["state"]["status"] in {"pending", "running", "cancellation_requested"} for job in _jobs.values())
        if active >= MAX_CONCURRENT_EXECUTIONS:
            raise projects.ConsolidationError("Se alcanzó el límite global de ejecuciones simultáneas.", 429)

        configuration = projects.get_processing_configuration(project_id, owner_id, company_id)
        pipelines = {item["pipeline_id"]: item for item in configuration["pipelines"]}
        if pipeline_id not in pipelines:
            raise projects.ConsolidationError("Pipeline no disponible.")
        order = transforms.topological_pipeline_order(pipelines, pipeline_id)
        rerun_ids = [
            identifier for identifier in order
            if identifier == pipeline_id
            or pipelines[identifier].get("status") != "completed"
            or not pipelines[identifier].get("last_run_source_id")
        ]
        total_steps = sum(
            sum(step.get("enabled", True) is not False for step in pipelines[identifier].get("operations", []))
            for identifier in rerun_ids
        )
        execution_id = str(uuid4())
        submitted_at = _now_iso()
        state = {
            "execution_id": execution_id,
            "status": "pending",
            "user_id": owner_id,
            "company_id": company_id,
            "project_id": project_id,
            "pipeline_id": pipeline_id,
            "pipeline_revision": pipelines[pipeline_id].get("revision", 0),
            "submitted_at": submitted_at,
            "started_at": None,
            "finished_at": None,
            "current_pipeline_id": None,
            "current_step": None,
            "steps_completed": 0,
            "steps_total": total_steps,
            "elapsed_seconds": 0.0,
            "result_source_id": None,
            "error": None,
        }
        persisted = {**state, "submitted_at": submitted_at, "started_at": None}
        projects.begin_pipeline_execution(
            project_id, owner_id, company_id, pipeline_id, persisted, pipeline_ids=rerun_ids,
        )
        _jobs[execution_id] = {
            "state": state,
            "cancel": Event(),
            "scope": scope,
            "created_at": monotonic(),
            "rerun_ids": rerun_ids,
            "source": None,
        }
        _active_scopes[scope] = _active_scopes.get(scope, 0) + 1
        _prune_jobs()
        return deepcopy(state)


def run_execution(
    execution_id: str,
    source_loader,
) -> None:
    with _lock:
        job = _jobs.get(execution_id)
        if job is None:
            return
        state = job["state"]
        state["status"] = "running"
        state["started_at"] = _now_iso()
        started = monotonic()
        project_id, owner_id, company_id = state["project_id"], state["user_id"], state["company_id"]
        pipeline_id = state["pipeline_id"]
        rerun_ids = set(job["rerun_ids"])
        cancel_event = job["cancel"]

    try:
        for current_id in rerun_ids:
            projects.update_pipeline_execution(
                project_id, owner_id, company_id, current_id, execution_id, "running",
                fields={"started_at": state["started_at"]},
            )
        configuration = projects.get_processing_configuration(project_id, owner_id, company_id)
        pipelines = {item["pipeline_id"]: item for item in configuration["pipelines"]}
        staged_results: list[dict] = []
        progress_seen: set[tuple[str, int]] = set()

        def pipeline_started(current_id: str) -> dict:
            with _lock:
                job_state = _jobs[execution_id]["state"]
                job_state["current_pipeline_id"] = current_id
                job_state["current_step"] = "Preparando entradas"
                job_state["elapsed_seconds"] = round(monotonic() - started, 3)
            return projects.pipeline_execution_snapshot(project_id, owner_id, company_id, current_id)

        def report_progress(current_id: str, index: int, total: int, name: str, completed: bool) -> None:
            with _lock:
                job_state = _jobs[execution_id]["state"]
                if completed:
                    progress_seen.add((current_id, index))
                job_state["steps_completed"] = len(progress_seen)
                job_state["current_pipeline_id"] = current_id
                job_state["current_step"] = f"Completado: {name}" if completed else f"Ejecutando: {name}"
                job_state["elapsed_seconds"] = round(monotonic() - started, 3)

        def stage(current_id: str, frame: pd.DataFrame, snapshot: dict) -> None:
            if cancel_event.is_set():
                raise transforms.PipelineCancelled("La ejecución se canceló antes de preparar la publicación.")
            staged_results.append({"pipeline_id": current_id, "dataframe": frame, "expected_snapshot": snapshot})

        transforms.execute_pipeline(
            pipeline_id, pipelines, source_loader,
            cancel_check=cancel_event.is_set,
            progress_callback=report_progress,
            pipeline_start_callback=pipeline_started,
            on_pipeline_result=stage,
            reuse_completed_dependencies=True,
        )
        with _lock:
            if cancel_event.is_set():
                raise transforms.PipelineCancelled("La ejecución se canceló antes de la publicación transaccional.")
            published = projects.publish_pipeline_results(
                project_id, owner_id, company_id, staged_results, execution_id=execution_id,
            )
            target_result = published[pipeline_id]
            state = _jobs[execution_id]["state"]
            _jobs[execution_id]["source"] = target_result["source"]
            state["result_source_id"] = target_result["source"]["source_id"]
            state["status"] = "completed"
            state["finished_at"] = _now_iso()
            state["current_step"] = None
            state["elapsed_seconds"] = round(monotonic() - started, 3)
            state["steps_completed"] = state["steps_total"]
    except Exception as exc:
        cancelled = isinstance(exc, transforms.PipelineCancelled) or cancel_event.is_set()
        terminal_status = "cancelled" if cancelled else "failed"
        error = {
            "code": "cancelled" if cancelled else "execution_failed",
            "message": str(exc)[:500] or "La ejecución ETL falló.",
        }
        current_configuration = None
        try:
            current_configuration = projects.get_processing_configuration(project_id, owner_id, company_id)
        except projects.ConsolidationError:
            pass
        if current_configuration:
            for pipeline in current_configuration["pipelines"]:
                current_run = pipeline.get("last_execution") or {}
                if (
                    pipeline["pipeline_id"] in rerun_ids
                    and current_run.get("execution_id") == execution_id
                    and pipeline.get("status") in {"pending", "running", "cancellation_requested"}
                ):
                    try:
                        projects.update_pipeline_execution(
                            project_id, owner_id, company_id, pipeline["pipeline_id"], execution_id,
                            terminal_status, error=error, finished_at=_now_iso(),
                        )
                    except projects.ConsolidationError:
                        pass
        with _lock:
            state = _jobs.get(execution_id, {}).get("state")
            if state:
                state["status"] = terminal_status
                state["finished_at"] = _now_iso()
                state["current_step"] = None
                state["elapsed_seconds"] = round(monotonic() - started, 3)
                state["error"] = error
    finally:
        with _lock:
            job = _jobs.get(execution_id)
            if job:
                scope = job["scope"]
                remaining = _active_scopes.get(scope, 1) - 1
                if remaining > 0:
                    _active_scopes[scope] = remaining
                else:
                    _active_scopes.pop(scope, None)


def get_execution(project_id: str, owner_id: str, company_id: str | None, execution_id: str) -> dict:
    persisted = projects.get_pipeline_execution(project_id, owner_id, company_id, execution_id)
    with _lock:
        job = _jobs.get(execution_id)
        if job:
            return deepcopy(job["state"])
    if persisted.get("status") in {"pending", "running", "cancellation_requested"}:
        error = {"code": "server_restart", "message": "El proceso terminó antes de cerrar la ejecución; no se reanudó automáticamente."}
        return projects.update_pipeline_execution(
            project_id, owner_id, company_id, persisted["pipeline_id"], execution_id, "failed",
            error=error, finished_at=_now_iso(),
        )
    return persisted


def recover_interrupted(project_id: str, owner_id: str, company_id: str | None) -> dict:
    configuration = projects.get_processing_configuration(project_id, owner_id, company_id)
    for pipeline in configuration["pipelines"]:
        execution = pipeline.get("last_execution") or {}
        if execution.get("status") not in {"pending", "running", "cancellation_requested"}:
            continue
        execution_id = execution.get("execution_id")
        with _lock:
            live = execution_id in _jobs and _jobs[execution_id]["state"]["status"] in {
                "pending", "running", "cancellation_requested",
            }
        if live:
            continue
        try:
            projects.update_pipeline_execution(
                project_id, owner_id, company_id, pipeline["pipeline_id"], execution_id,
                "failed",
                error={"code": "server_restart", "message": "La ejecución fue interrumpida por el cierre del servidor; no se reanudó automáticamente."},
                finished_at=_now_iso(),
            )
        except projects.ConsolidationError:
            continue
    return projects.get_processing_configuration(project_id, owner_id, company_id)


def request_cancel(project_id: str, owner_id: str, company_id: str | None, execution_id: str) -> dict:
    persisted = projects.get_pipeline_execution(project_id, owner_id, company_id, execution_id)
    with _lock:
        job = _jobs.get(execution_id)
        if not job or job["state"]["status"] not in {"pending", "running"}:
            raise projects.ConsolidationError("La ejecución ya terminó o no está activa.", 409)
        persisted = projects.get_pipeline_execution(project_id, owner_id, company_id, execution_id)
        if persisted.get("status") not in {"pending", "running"}:
            raise projects.ConsolidationError("La ejecución ya terminó o no está activa.", 409)
        job["cancel"].set()
        job["state"]["status"] = "cancellation_requested"
        return projects.update_pipeline_execution(
            project_id, owner_id, company_id, persisted["pipeline_id"], execution_id,
            "cancellation_requested",
        )