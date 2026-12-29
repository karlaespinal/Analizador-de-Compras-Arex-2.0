"""F4 local. Reservas cortas por actor. No guarda JWT, secretos ni filas de origen."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
import random
from threading import BoundedSemaphore, Event, Thread
from time import sleep
from uuid import uuid4

from psycopg import Error as DatabaseError
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.schemas.arex import ProjectRunRequest
from backend.services.consolidation import projects
from backend.services.consolidation.analytics import engine
from . import policy, project_preview, providers, storage


VERSION = "F4.1/F3.1"
LEASE = 45
TERMINAL = {"completed", "cancelled", "failed", "stale", "clarification"}
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="arex-run")
_CAPACITY = BoundedSemaphore(6)


class RunError(Exception):
    def __init__(self, status=409):
        self.status_code = status


def enabled():
    if os.getenv("AREX_F4_LOCAL") != "1":
        return False
    try:
        address = conninfo_to_dict(os.environ["AREX_AGENT_DATABASE_URL"])
        return (address.get("host") == "127.0.0.1" and address.get("hostaddr", "127.0.0.1") == "127.0.0.1"
                and not address.get("service") and not os.getenv("PGHOSTADDR") and not os.getenv("PGSERVICE"))
    except (KeyError, DatabaseError):
        return False


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _authorized(owner, company, plan):
    caps = policy.settings(owner, company)
    return (caps.query and (plan.channel != "voz" or caps.voice)
            and (plan.sales_options is None or caps.filters))


def _key_ready(owner, plan):
    if not plan.voice_provider:
        return True
    settings = providers.settings(owner)
    selected = settings.preferences.voice or settings.preferences.provider
    return selected == plan.voice_provider and selected in settings.personal


@contextmanager
def _session(owner, company, *, exclusive=False):
    if not enabled():
        raise RunError(404)
    with storage.transaction(owner, company, exclusive=exclusive) as (db, scope):
        with db.cursor(row_factory=dict_row) as cur:
            level = cur.execute("select arex_agent.access_level() as role").fetchone()["role"]
            if level not in {"personal", "analista", "admin_empresa"}:
                raise RunError(403)
            yield cur, scope


def _revision(cur, project_id):
    row = cur.execute("select revision from arex_agent.consolidation_projects where id=%s for share",
                      (project_id,)).fetchone()
    if not row:
        raise RunError(404)
    return row["revision"]


def _row(cur, rid, *, claim=False):
    # SKIP LOCKED solo al reservar. Cancelar y confirmar sí compiten por la misma fila.
    sql = """select *, coalesce(lease_until>clock_timestamp(),false) as leased,
             coalesce(retry_at>clock_timestamp(),false) as delayed
             from arex_agent.project_runs where id=%s for update"""
    row = cur.execute(sql + (" skip locked" if claim else ""), (rid,)).fetchone()
    if not row and not claim:
        raise RunError(404)
    return row


def _plan(row, company):
    stored = row["plan"]
    if (digest(stored) != row["digest"] or stored.get("version") != VERSION
            or stored.get("actor") != str(row["actor"])):
        raise RunError()
    plan = ProjectRunRequest.model_validate(stored["request"])
    if (plan.company_id != company or plan.project.project_id != str(row["project_id"])
            or plan.project.revision != row["revision"] or plan.request_id != str(row["request_id"])):
        raise RunError()
    return plan


def _event(cur, rid, code):
    cur.execute("""with changed as (
        update arex_agent.project_runs set sequence=sequence+1, changed_at=clock_timestamp()
        where id=%s returning id,sequence,step,generation)
        insert into arex_agent.project_run_events(run_id,sequence,step,generation,code)
        select id,sequence,step,generation,%s from changed""", (rid, code))


def create(owner, company, plan):
    ref = plan.project
    if plan.company_id != company:
        raise RunError(403)
    stored = dict(version=VERSION, actor=owner, request=plan.model_dump(mode="json"))
    signature = digest(stored)
    with _session(owner, company, exclusive=True) as (cur, scope):
        if not _authorized(owner, company, plan):
            raise RunError(403)
        existing = cur.execute("""select id,digest from arex_agent.project_runs
            where actor=%s and scope=%s and project_id=%s and request_id=%s""",
                               (owner, scope, ref.project_id, plan.request_id)).fetchone()
        if existing:
            if existing["digest"] != signature:
                raise RunError()
            return str(existing["id"]), False
        if _revision(cur, ref.project_id) != ref.revision:
            raise RunError()
        selected = cur.execute("""select source_id from arex_agent.consolidation_sources
                                  where project_id=%s""", (ref.project_id,)).fetchall()
        if set(ref.source_ids) - {str(s["source_id"]) for s in selected}:
            raise RunError(404)
        count = cur.execute("""select count(*) as n from arex_agent.project_runs
            where status in ('queued','running','waiting_key','waiting_permission')""").fetchone()["n"]
        if count >= 6:
            raise RunError(429)
        rid = str(uuid4())
        cur.execute("""insert into arex_agent.project_runs
                       (id,actor,scope,project_id,revision,request_id,plan,digest)
                       values (%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (rid, owner, scope, ref.project_id, ref.revision, plan.request_id, Jsonb(stored), signature))
        _event(cur, rid, "queued")
        return rid, True


def _release(cur, row, status, code, delay=None):
    cur.execute("""update arex_agent.project_runs set status=%s, holder=null, lease_until=null,
                   retry_at=clock_timestamp()+%s * interval '1 second' where id=%s""",
                (status, delay, row["id"]))
    _event(cur, row["id"], code)


def _guard(cur, owner, company, row):
    plan = _plan(row, company)
    if _revision(cur, row["project_id"]) != row["revision"]:
        status = "stale"
    elif not _authorized(owner, company, plan):
        status = "waiting_permission"
    elif not _key_ready(owner, plan):
        status = "waiting_key"
    else:
        return plan
    if status != row["status"]:
        _release(cur, row, status, status)
    return None


def claim(owner, company, rid, *, resume=False):
    with _session(owner, company) as (cur, _):
        row = _row(cur, rid, claim=True)
        if (not row or row["leased"] or row["delayed"] or row["status"] in TERMINAL
                or (not resume and row["status"].startswith("waiting_"))):
            return None
        plan = _guard(cur, owner, company, row)
        if not plan:
            return None
        if row["attempt"] >= 3:
            _release(cur, row, "failed", "attempt_limit")
            return None
        holder = uuid4()
        cur.execute("""update arex_agent.project_runs set status='running', holder=%s,
                    generation=generation+1, attempt=attempt+1, retry_at=null,
                    lease_until=clock_timestamp()+%s * interval '1 second' where id=%s""", (holder, LEASE, rid))
        _event(cur, rid, "recovering" if row["status"] == "running" else ("sources" if not row["step"] else "sales"))
        return dict(holder=holder, generation=row["generation"]+1, digest=row["digest"], step=row["step"],
                    plan=plan, manifest=row["manifest"], attempt=row["attempt"]+1)


def _owns(row, ticket):
    return (row["leased"] and row["status"] == "running" and row["holder"] == ticket["holder"]
            and row["generation"] == ticket["generation"] and row["step"] == ticket["step"]
            and row["digest"] == ticket["digest"])


def renew(owner, company, rid, ticket):
    with _session(owner, company) as (cur, _):
        row = _row(cur, rid)
        if not _owns(row, ticket) or not _guard(cur, owner, company, row):
            return False
        cur.execute("""update arex_agent.project_runs set lease_until=least(changed_at+interval '3 minutes',
                       clock_timestamp()+%s * interval '1 second')
                       where id=%s and lease_until>clock_timestamp()""", (LEASE, rid))
        return cur.rowcount == 1


def finish(owner, company, rid, ticket, code, payload=None):
    """Confirmación del paso y su recibo en la misma transacción."""
    with _session(owner, company) as (cur, _):
        row = _row(cur, rid)
        if not _owns(row, ticket) or not _guard(cur, owner, company, row):
            return False
        if code != "ok":
            if code == "retry" and row["attempt"] < 3:
                delay = 2 ** (row["attempt"]-1) + random.random()
                _release(cur, row, "queued", code, delay)
                return delay
            state = code if code in {"stale", "clarification"} else "failed"
            _release(cur, row, state, "attempt_limit" if code == "retry" else code)
            return False
        final = row["step"] == 1
        cur.execute("""update arex_agent.project_runs set step=step+1,attempt=0,holder=null,lease_until=null,
            status=%s, manifest=%s, result=%s, result_hash=%s
            where id=%s and lease_until>clock_timestamp()""",
                    ("completed" if final else "queued", row["manifest"] if final else payload,
                     Jsonb(payload) if final else None, digest(payload) if final else None, rid))
        if cur.rowcount != 1:
            return False
        _event(cur, rid, "completed" if final else "sources_verified")
        return not final


def cancel(owner, company, rid):
    with _session(owner, company) as (cur, _):
        row = _row(cur, rid)
        if row["status"] not in TERMINAL:
            _release(cur, row, "cancelled", "cancelled")
            return "cancelled"
        return row["status"]


def recent(owner, company, project_id):
    with _session(owner, company) as (cur, _):
        if not policy.settings(owner, company).query:
            raise RunError(403)
        _revision(cur, project_id)
        return cur.execute("""select id,status,revision,created_at,step from arex_agent.project_runs
            where project_id=%s order by (status in ('running','queued','waiting_key','waiting_permission')) desc,
            created_at desc limit 20""", (project_id,)).fetchall()


def inspect_run(owner, company, rid, after=0):
    with _session(owner, company) as (cur, _):
        row = _row(cur, rid)
        plan = _plan(row, company)
        if not _authorized(owner, company, plan):
            raise RunError(403)
        stale = _revision(cur, row["project_id"]) != row["revision"]
        state = "stale" if stale and row["status"] != "cancelled" else row["status"]
        result = None
        if state == "completed":
            if digest(row["result"]) != row["result_hash"]:
                raise RunError()
            result = row["result"]
        events = cur.execute("""select sequence,step,generation,code,recorded_at from arex_agent.project_run_events
                              where run_id=%s and sequence>%s order by sequence limit 100""", (rid, after)).fetchall()
        return dict(id=rid, status=state, step=row["step"], revision=row["revision"], project_id=row["project_id"],
                    sequence=row["sequence"], events=events, result=result, created_at=row["created_at"],
                    changed_at=row["changed_at"], lease_until=row["lease_until"], retry_at=row["retry_at"],
                    can_resume=state not in TERMINAL and not row["leased"] and not row["delayed"],
                    can_cancel=row["status"] not in TERMINAL, plan_hash=row["digest"], result_hash=row["result_hash"] if result else None)


class _Stopped(Exception):
    pass


def _work(owner, company, rid, ticket):
    plan = ticket["plan"]
    stop = Event()

    def heartbeat():
        while not stop.wait(5):
            try:
                if renew(owner, company, rid, ticket):
                    continue
            except (storage.StorageError, RunError):
                pass
            stop.set()

    def check():
        if stop.is_set():
            raise _Stopped()

    thread = Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        sources, links = project_preview._manifest(plan.project, owner, company)
        # PostgreSQL puede devolver las relaciones en distinto orden tras un reinicio.
        manifest = digest([[s.model_dump(mode="json") for s in sources], sorted(links, key=digest)])
        check()
        if ticket["step"] == 0:
            return "ok", manifest
        if manifest != ticket["manifest"]:
            return "stale", None
        preview = project_preview.read_project(plan.project, "Indicadores de ventas", owner, company,
                                               plan.sales_options, checkpoint=check)
        check()
        if preview.status != "ready" or not preview.analysis:
            return "clarification" if preview.status == "clarification" else "invalid_data", None
        # La ficha utiliza los nombres y esquemas autorizados. No se guardan DataFrames ni libros.
        data = preview.model_dump(mode="json")
        if len(json.dumps(data, ensure_ascii=False).encode()) > 1_000_000:
            return "result_limit", None
        return "ok", data
    finally:
        stop.set()
        thread.join(timeout=1)


def consume(owner, company, rid, *, resume=False):
    """Dos pasos, como máximo tres intentos por paso y sin autoridad de exploración global."""
    for _ in range(6):
        try:
            ticket = claim(owner, company, rid, resume=resume)
            if not ticket:
                return
            resume = False
            try:
                code, data = _work(owner, company, rid, ticket)
            except _Stopped:
                return
            except (storage.StorageError, projects.ConsolidationError, engine.AnalyticsQueryError) as exc:
                code = {409: "stale", 429: "retry", 503: "retry"}.get(exc.status_code, "unavailable")
                data = None
            except Exception:
                code, data = "internal_error", None
            outcome = finish(owner, company, rid, ticket, code, data)
            if not outcome:
                return
            if outcome is not True:
                sleep(outcome)
        except (RunError, storage.StorageError):
            # Una pérdida de autorización o conexión jamás autoriza un commit alternativo.
            return


def schedule(owner, company, rid, *, resume=False):
    if not _CAPACITY.acquire(blocking=False):
        return False

    def task():
        try:
            consume(owner, company, rid, resume=resume)
        finally:
            _CAPACITY.release()

    try:
        _POOL.submit(task)
    except RuntimeError:
        _CAPACITY.release()
        return False
    return True
