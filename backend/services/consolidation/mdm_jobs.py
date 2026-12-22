"""Coordinación acotada de ejecuciones MDM cooperativamente cancelables."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event, RLock
from typing import Callable
from uuid import uuid4


class MdmJobError(ValueError):
    def __init__(self, detail: str, status_code: int = 429) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class MdmJobRegistry:
    """Límite por proceso; la persistencia/RLS del run permanece en mdm_storage."""

    def __init__(self, max_workers: int = 1) -> None:
        self._lock = RLock()
        self._max_workers = max_workers
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="arex-mdm")
        self._jobs: dict[str, tuple[str, Event, Future]] = {}
        self._active_domains: dict[str, str] = {}
        self.instance_id = str(uuid4())

    def submit(self, run_id: str, domain_key: str, worker: Callable[[Event], None]) -> None:
        with self._lock:
            if run_id in self._jobs:
                raise MdmJobError("El identificador de ejecución MDM ya está activo.", 409)
            if domain_key in self._active_domains:
                raise MdmJobError("Ya hay una ejecución MDM activa para este dominio.", 409)
            if len(self._jobs) >= self._max_workers:
                raise MdmJobError("Se alcanzó el límite local de ejecuciones MDM simultáneas.", 429)

            cancel_event = Event()
            future = self._executor.submit(worker, cancel_event)
            self._jobs[run_id] = (domain_key, cancel_event, future)
            self._active_domains[domain_key] = run_id
            future.add_done_callback(lambda completed, identifier=run_id: self._finished(identifier, completed))

    def _finished(self, run_id: str, future: Future) -> None:
        with self._lock:
            job = self._jobs.get(run_id)
            if job is None or job[2] is not future:
                return
            self._jobs.pop(run_id, None)
            if self._active_domains.get(job[0]) == run_id:
                self._active_domains.pop(job[0], None)

    def request_cancel(self, run_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(run_id)
            if job is None:
                return False
            job[1].set()
            return True

    def cancellation_requested(self, run_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(run_id)
            return bool(job and job[1].is_set())

    def is_active(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._jobs

    def wait(self, run_id: str, timeout: float | None = None) -> None:
        with self._lock:
            job = self._jobs.get(run_id)
            future = job[2] if job else None
        if future:
            future.result(timeout=timeout)

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=False)


mdm_jobs = MdmJobRegistry()