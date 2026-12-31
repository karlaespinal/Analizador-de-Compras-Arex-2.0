"""Private data library. PostgreSQL is authoritative; only immutable objects live in R2."""
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4
import json

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage as pg
from backend.services.arex_agent.storage import StorageError
from backend.services.consolidation import storage as snapshots
from backend.services.space_objects import PREFIX, configured, provider


@contextmanager
def transaction(owner, company, *, admin=False, lock=False):
    with pg.transaction(owner, company) as (db, _):
        with db.cursor(row_factory=dict_row) as cur:
            cur.execute("set local search_path = arex_space,pg_catalog")
            if admin and not cur.execute("select admin() ok").fetchone()["ok"]:
                raise StorageError("Administración restringida.", 403)
            if lock:
                # Same lock order across tenants, including administrative reductions.
                cur.execute("select pg_advisory_xact_lock(749012005)")
            yield cur


def event(cur, owner, company, op, resource=None, adjustment=None):
    cur.execute("""insert into events(actor,company_id,operation,resource,adjustment)
                   values(%s,%s,%s,%s,%s)""",
                (owner, company, op, resource, Jsonb(adjustment) if adjustment else None))


def limits(cur, company):
    row = cur.execute("""select s.*,coalesce(q.assigned+q.extra,s.initial_bytes) quota,
        t.used::bigint,t.reserved::bigint,t.all_used::bigint,t.all_reserved::bigint
        from settings s cross join totals(%s) t left join quotas q on q.company_id=%s""",
                       (company, company)).fetchone()
    if row is None:
        raise StorageError("Mi Espacio no pudo consultar la cuota. Inténtalo de nuevo más tarde.")
    return row


def listing(owner, company):
    with transaction(owner, company) as cur:
        cfg = limits(cur, company)
        rows = cur.execute("""select s.id,s.name,s.category,s.description,s.created_at,s.updated_at,
            s.trash_until,s.current_version,v.number,v.bytes,v.state,v.created_at saved_at,
            v.info-'dtype_manifest'-'semantic_sha256' info
            from sources s join versions v on s.id=v.source_id
            where s.owner_id=%s and s.company_id=%s and not s.removing and v.state in ('ready','damaged')
            order by s.updated_at desc,v.number desc""", (owner, company)).fetchall()
    items = {}
    for row in rows:
        version = {k: row.pop(k) for k in ('number','bytes','state','saved_at','info')}
        items.setdefault(row["id"], {**row, "versions": []})["versions"].append(version)
    summary = {k: cfg[k] for k in ("quota","used","reserved","warning","critical","history","trash_days")}
    summary["global_full"] = cfg["all_used"] + cfg["all_reserved"] >= cfg["capacity"]
    return dict(summary=summary, sources=list(items.values()), storage_configured=configured())


def source(cur, sid, *, trash=False):
    row = cur.execute("""select *,trash_until<=now() expired from sources
                         where id=%s and not removing for update""", (sid,)).fetchone()
    if not row or bool(row["trash_until"]) != trash:
        raise StorageError("Fuente no disponible en esta sección.", 404)
    return row


def check_busy(cur, sid):
    if cur.execute("select 1 from versions where source_id=%s and state in ('reserved','deleting','failed')",
                   (sid,)).fetchone():
        raise StorageError("Hay una transferencia pendiente de finalizar o conciliar.", 409)


def encode(frame, context, original):
    try:
        payload, manifest, fmt = snapshots._snapshot_artifact(frame, prefer_parquet=True)
    except snapshots.ConsolidationStorageError as exc:
        raise StorageError(exc.detail, exc.status_code) from None
    except (TypeError, ValueError, OverflowError):
        raise StorageError("Revisa las columnas de tipos mezclados antes de guardar.", 422) from None
    info = dict(context, artifact_format=fmt, dtype_manifest=manifest, rows=len(frame),
                columns=list(map(str, frame.columns)), semantic_sha256=snapshots.semantic_fingerprint(frame),
                artifact_sha256=sha256(payload).hexdigest(), table_bytes=len(payload))
    if original is not None:
        info.update(original_bytes=len(original), original_sha256=sha256(original).hexdigest())
    return payload, info


def parts(vid, info):
    yield PREFIX + str(vid) + ".table", info["table_bytes"], info["artifact_sha256"]
    if "original_sha256" in info:
        yield PREFIX + str(vid) + ".original", info["original_bytes"], info["original_sha256"]


def verified(store, spec):
    key, size, digest = spec
    data = store.get(key)
    if len(data) != size or sha256(data).hexdigest() != digest:
        raise StorageError("La copia no coincide con su firma de integridad.", 409)
    return data


def save(owner, company, command, frame, context, original=None):
    # Origin comes from the server session or calculation, never the form.
    if context.get("google_data") or context.get("drive"):
        from backend.services.drive_google import Settings, LAB_PROJECT
        config = Settings.load()
        if not config or config.project != LAB_PROJECT:
            raise StorageError("Las copias persistentes de Google están deshabilitadas. Usa el vínculo de Drive.", 403)
        if not command.google_copy_authorized or original is not None:
            raise StorageError("Se requiere autorización expresa para guardar una copia de la tabla de Google.", 403)
        context = {**context, "google_data": True, "google_copy_notice": "owner-authorized-v1"}
    store = provider()
    payload, info = encode(frame, context, original)
    fields = command.model_dump(mode="json")
    if not fields.get("google_copy_authorized"):
        fields.pop("google_copy_authorized", None)
    fingerprint = sha256(json.dumps([fields, info["semantic_sha256"],
                         info.get("original_sha256")], sort_keys=True).encode()).hexdigest()
    size = len(payload) + len(original or b"")
    sid, vid = command.source_id or uuid4(), uuid4()
    with transaction(owner, company, lock=True) as cur:
        prior = cur.execute("select * from versions where request_id=%s", (command.request_id,)).fetchone()
        if prior:
            if prior["fingerprint"] == fingerprint and prior["state"] == "ready":
                return {"id": prior["source_id"], "number": prior["number"]}
            raise StorageError("Solicitud ya registrada. Revisa el historial y el estado de sincronización.", 409)
        cfg = limits(cur, company)
        if cfg["used"] + cfg["reserved"] + size > cfg["quota"]:
            raise StorageError("La copia excedería la cuota de la empresa. Puedes abrir o descargar tus fuentes.", 413)
        if cfg["all_used"] + cfg["all_reserved"] + size > cfg["capacity"]:
            raise StorageError("Capacidad global insuficiente. Contacta con Administración.", 507)
        number = 1
        if command.source_id:
            current = source(cur, sid)
            check_busy(cur, sid)
            if command.expected_version != current["current_version"]:
                raise StorageError("La versión activa cambió. Actualiza la biblioteca.", 409)
            counts = cur.execute("select count(*) n,max(number) last from versions where source_id=%s",
                                 (sid,)).fetchone()
            if counts["n"] >= cfg["history"]:
                raise StorageError("Historial completo. Elimina explícitamente una versión anterior o guarda otra fuente.", 409)
            number = counts["last"] + 1
        else:
            cur.execute("""insert into sources(id,owner_id,company_id,name,category,description)
                           values(%s,%s,%s,%s,%s,%s)""",
                        (sid,owner,company,command.name,command.category,command.description))
        cur.execute("""insert into versions(id,source_id,owner_id,company_id,request_id,fingerprint,
                      number,state,bytes,info) values(%s,%s,%s,%s,%s,%s,%s,'reserved',%s,%s)""",
                    (vid,sid,owner,company,command.request_id,fingerprint,number,size,Jsonb(info)))
        event(cur,owner,company,"reserve",vid)
    try:
        for spec, content in zip(parts(vid,info), [payload,original]):
            store.put(spec[0], content)
            verified(store,spec)
    except Exception:
        with transaction(owner, company) as cur:
            cur.execute("update versions set state='failed',touched=now() where id=%s and state='reserved'",(vid,))
            event(cur,owner,company,"upload_failed",vid)
        raise StorageError("Transferencia incompleta. Se mantiene la reserva hasta la conciliación.") from None
    with transaction(owner, company, lock=True) as cur:
        if not cur.execute("""update versions set state='ready',touched=now()
                              where id=%s and state='reserved' returning id""",(vid,)).fetchone():
            raise StorageError("La reserva venció. Comprueba el estado antes de reintentar.",409)
        cur.execute("update sources set current_version=%s,updated_at=now() where id=%s",(number,sid))
        cur.execute("""update active_sources set version=%s,updated_at=now(),last_accessed=now(),
                       transformations='[]'::jsonb where source_id=%s""",(number,sid))
        event(cur,owner,company,"saved",vid)
    return {"id":sid,"number":number}


def read(owner, company, sid, number, original=False, *, download=False):
    with transaction(owner,company) as cur:
        entry = source(cur,sid)
        row = cur.execute("""select * from versions where source_id=%s and number=%s and state='ready'""",
                          (sid,number)).fetchone()
        if not row:
            raise StorageError("Versión no disponible o pendiente de revisión.",404)
        info, vid = row["info"], row["id"]
        if original and "original_sha256" not in info:
            raise StorageError("Esta versión no conserva el archivo original.",404)
        event(cur,owner,company,"download" if download else "open",vid)
    try:
        data = verified(provider(),list(parts(vid,info))[int(original)])
        if download:
            return data, info.get("original_format") if original else info["artifact_format"]
        frame = snapshots.restore_snapshot(data, info)
    except snapshots.ConsolidationStorageError as exc:
        raise StorageError(exc.detail,exc.status_code) from None
    except OSError:
        raise StorageError("No se pudo recuperar la copia del almacenamiento privado.") from None
    return frame,entry,info


def activate(owner, company, sid, number, module):
    with transaction(owner,company,lock=True) as cur:
        source(cur,sid)
        if not cur.execute("""select 1 from versions where source_id=%s and number=%s and state='ready'""",
                           (sid,number)).fetchone():
            raise StorageError("Versión no disponible.",404)
        cur.execute("""insert into active_sources(owner_id,company_id,module,source_id,version,transformations)
                       values(%s,%s,%s,%s,%s,'[]'::jsonb)
                       on conflict(owner_id,company_id,module) do update set source_id=excluded.source_id,
                       version=excluded.version,transformations=case
                         when active_sources.source_id=excluded.source_id and active_sources.version=excluded.version
                         then active_sources.transformations else '[]'::jsonb end,
                       updated_at=now(),last_accessed=now()""",
                    (owner,company,module,sid,number))
        event(cur,owner,company,"activate",sid,{"module":module,"version":number})


def active(owner, company, module):
    with transaction(owner,company) as cur:
        row = cur.execute("""select source_id,version,transformations from active_sources
                             where owner_id=%s and company_id=%s and module=%s""",
                          (owner,company,module)).fetchone()
        if row:
            cur.execute("""update active_sources set last_accessed=now()
                           where owner_id=%s and company_id=%s and module=%s""",
                        (owner,company,module))
        return row


def replace_transformations(owner, company, sid, number, transformations, module="shared"):
    if not isinstance(transformations,list) or len(transformations)>256:
        raise StorageError("La configuración de transformaciones excede el límite permitido.",413)
    try:
        size = len(json.dumps(transformations,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8"))
    except (TypeError,ValueError):
        raise StorageError("La configuración de transformaciones no es válida.",422) from None
    if size>262144:
        raise StorageError("La configuración de transformaciones excede el límite permitido.",413)
    with transaction(owner,company,lock=True) as cur:
        row = cur.execute("""update active_sources set transformations=%s,updated_at=now(),last_accessed=now()
                             where owner_id=%s and company_id=%s and module=%s and source_id=%s and version=%s
                             returning source_id""",
                          (Jsonb(transformations),owner,company,module,sid,number)).fetchone()
        if not row:
            raise StorageError("La fuente activa cambió. Vuelve a abrirla antes de guardar sus transformaciones.",409)
        event(cur,owner,company,"transformations",sid,{"module":module,"version":number,"steps":len(transformations)})


def deactivate(owner, company, module):
    with transaction(owner,company) as cur:
        row = cur.execute("""delete from active_sources where owner_id=%s and company_id=%s and module=%s
                             returning source_id,version""",(owner,company,module)).fetchone()
        if row:
            event(cur,owner,company,"deactivate",row["source_id"],
                  {"module":module,"version":row["version"]})
        return bool(row)


def edit(owner,company,sid,request):
    if not configured():
        raise StorageError("Mi Espacio está en modo de consulta. Contacta con Administración.")
    with transaction(owner,company,lock=True) as cur:
        action = request.action
        row = source(cur,sid,trash=action in ("restore","purge"))
        check_busy(cur,sid)
        if action == "trash":
            cur.execute("""update sources set trash_until=now()+(select trash_days from settings)*interval '1 day'
                           where id=%s""",(sid,))
        elif action == "restore":
            if row["expired"]:
                raise StorageError("El plazo de recuperación ya venció.",410)
            cur.execute("update sources set trash_until=null where id=%s",(sid,))
        elif action == "metadata":
            cur.execute("update sources set name=%s,category=%s,description=%s,updated_at=now() where id=%s",
                        (request.name,request.category,request.description,sid))
        elif action == "activate":
            if not cur.execute("select 1 from versions where source_id=%s and number=%s and state='ready'",
                               (sid,request.number)).fetchone():
                raise StorageError("Versión no disponible.",404)
            cur.execute("update sources set current_version=%s,updated_at=now() where id=%s",(request.number,sid))
            cur.execute("""update active_sources set version=%s,updated_at=now(),last_accessed=now(),
                           transformations='[]'::jsonb where source_id=%s""",(request.number,sid))
        elif action in ("purge","remove_version"):
            if not request.confirm:
                raise StorageError("Confirma la eliminación definitiva.",422)
            store = provider()
            if action == "purge":
                cur.execute("update sources set removing=true where id=%s",(sid,))
                cur.execute("update versions set state='deleting' where source_id=%s",(sid,))
            else:
                if request.number == row["current_version"]:
                    raise StorageError("No puedes borrar la versión activa.",409)
                if not cur.execute("update versions set state='deleting' where source_id=%s and number=%s returning id",
                                   (sid,request.number)).fetchone():
                    raise StorageError("Versión no encontrada.",404)
                cur.execute("""update active_sources set version=%s,updated_at=now(),last_accessed=now(),
                               transformations='[]'::jsonb where source_id=%s and version=%s""",
                            (row["current_version"],sid,request.number))
        event(cur,owner,company,action,sid)
    if action in ("purge","remove_version"):
        with transaction(owner,company) as cur:
            pending = cur.execute("select * from versions where source_id=%s and state='deleting'",(sid,)).fetchall()
        for version in pending:
            erase(store,version)
            with transaction(owner,company,lock=True) as cur:
                finish_delete(cur,version)
    return {"ok":True}


def erase(store,version):
    try:
        for key,_,_ in parts(version["id"],version["info"]):
            store.delete(key)
    except Exception:
        raise StorageError("Eliminación pendiente. El espacio se liberará al verificar el borrado.") from None


def finish_delete(cur,v):
    cur.execute("delete from versions where id=%s and state='deleting'",(v["id"],))
    cur.execute("""delete from sources where id=%s and (removing or current_version=0)
                   and not exists(select from versions where source_id=%s)""",(v["source_id"],v["source_id"]))

def admin_report(owner):
    with transaction(owner,None,admin=True) as cur:
        settings = cur.execute("select * from settings").fetchone()
        totals = cur.execute("select all_used::bigint,all_reserved::bigint from totals(null)").fetchone()
        companies = cur.execute("""select c.company_id,coalesce(q.assigned,s.initial_bytes) assigned,
          coalesce(q.extra,0) extra,coalesce(q.plan,'initial') plan,coalesce(q.subscription,'active') subscription
          from companies() c cross join settings s left join quotas q on q.company_id=c.company_id
          order by c.company_id""").fetchall()
        metrics = cur.execute("select * from metrics()").fetchall()
        failures = cur.execute("select count(*) n from events where operation='upload_failed'").fetchone()["n"]
        return dict(settings=settings,companies=companies,metrics=metrics,failures=failures,
                    storage_configured=configured(),**totals)


def configure(owner,request):
    with transaction(owner,None,admin=True,lock=True) as cur:
        if request.company_id:
            if not cur.execute("select 1 from companies() where company_id=%s",(request.company_id,)).fetchone():
                raise StorageError("Empresa no disponible.",404)
            previous = cur.execute("select assigned,extra from quotas where company_id=%s",(request.company_id,)).fetchone()
            cur.execute("""insert into quotas(company_id,assigned,extra) values(%s,%s,%s)
              on conflict(company_id) do update set assigned=excluded.assigned,extra=excluded.extra""",
                        (request.company_id,request.capacity,request.extra))
        else:
            previous = cur.execute("select capacity,warning,critical from settings").fetchone()
            cur.execute("update settings set capacity=%s,warning=%s,critical=%s",
                        (request.capacity,request.warning,request.critical))
        event(cur,owner,request.company_id,"quota_change",adjustment={
            "before":previous,"after":request.model_dump(mode="json")})
    return admin_report(owner)
