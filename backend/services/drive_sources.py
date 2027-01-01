"""Tenant-scoped Google grants and file references. Never hold a DB connection during HTTP."""
from contextlib import contextmanager
from time import time

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.services import drive_google as google
from backend.services.arex_agent.storage import StorageError, transaction


@contextmanager
def cursor(ctx, write=False):
    with transaction(*ctx, exclusive=write) as (db, _):
        with db.cursor(row_factory=dict_row) as cur:
            cur.execute("set local search_path = arex_drive, pg_catalog")
            yield cur


def allowed(ctx, config):
    """Production requires both the pinned AREX owner and an active company membership."""
    if config.project == google.LAB_PROJECT:
        return True
    if config.project != google.PRODUCTION_PROJECT:
        return False
    with cursor(ctx) as cur:
        return cur.execute(
            "select arex_space.admin() and arex_space.member(%s::uuid, %s::uuid) as permitted",
            ctx,
        ).fetchone()["permitted"] is True


def catalog(ctx):
    with cursor(ctx) as cur:
        current = cur.execute("select id from connections where owner_id=%s and company_id=%s", ctx).fetchone()
        if not current:
            return {"connected": False, "sources": []}
        rows = cur.execute("""select s.id,s.name,s.sheet,s.selection,s.header_row,0 as refresh_minutes,
                              s.checked_at,s.version,s.dashboard,s.native,s.first_row,s.last_row,s.revision,
                              (select status from sync_history h where h.source_id=s.id and h.checked_at>=s.checked_at
                               order by h.checked_at desc limit 1) last_status
                              from sources s where connection_id=%s order by checked_at desc""",
                           (current["id"],)).fetchall()
        return {"connected": True, "sources": rows}


def audit(cur, ctx, event, sid=None):
    cur.execute("insert into audit_events(owner_id,company_id,event,source_id) values(%s,%s,%s,%s)",
                (*ctx, event, sid))


def log(ctx, event, sid=None):
    with cursor(ctx, True) as cur:
        audit(cur, ctx, event, sid)


def status(ctx):
    with cursor(ctx) as cur:
        row = cur.execute("""select status,account_label,created_at,last_used_at,expires_at from connections
                          where owner_id=%s and company_id=%s""", ctx).fetchone()
        if row:
            return row
        revoked = cur.execute("""select max(occurred_at) as revoked_at from audit_events
            where owner_id=%s and company_id=%s and event='revoked'""",ctx).fetchone()
        return dict(status="disconnected" if revoked["revoked_at"] else "available", **revoked)


def connect(ctx, config, code, verifier):
    grant = google.authorize(config, code=code, verifier=verifier)
    identity, label = google.identity(grant["access"])
    with cursor(ctx, True) as cur:
        row = cur.execute("""insert into connections as c
            (owner_id,company_id,credentials,external_id,account_label,expires_at)
            values (%s,%s,%s,%s,%s,to_timestamp(%s))
            on conflict(owner_id,company_id) do update set credentials=excluded.credentials,
                account_label=excluded.account_label, status='connected', generation=c.generation+1,
                expires_at=excluded.expires_at
            where c.external_id=excluded.external_id returning id""",
            (*ctx, config.seal(ctx, grant), identity, label, grant["expires"])).fetchone()
        if not row:
            raise StorageError("Reconecta la misma cuenta o desconecta la anterior antes de cambiarla.",409)
        audit(cur, ctx, "connected")


def connection(ctx, config):
    with cursor(ctx) as cur:
        row = cur.execute("""select id,credentials,generation,status from connections
                          where owner_id=%s and company_id=%s""", ctx).fetchone()
    if not row:
        raise StorageError("Conecta tu cuenta de Google Drive.", 409)
    return row, config.unseal(ctx, row["credentials"])


def access(ctx, config):
    row, grant = connection(ctx, config)
    if row["status"] == "expired":
        raise StorageError("La autorización expiró. Reconecta la cuenta en Integraciones.",409)
    renewed = grant["expires"] <= time()
    if renewed:
        try:
            grant = google.authorize(config, refresh=grant["refresh"])
        except StorageError as exc:
            if exc.status_code in (403,409):
                with cursor(ctx, True) as cur:
                    cur.execute("update connections set status='expired' where id=%s and generation=%s",
                                (row["id"],row["generation"]))
                    audit(cur,ctx,"expired")
            raise
    with cursor(ctx, True) as cur:
        # Every use rewraps the encrypted grant with the first key in the current keyring.
        cur.execute("""update connections set credentials=%s,expires_at=to_timestamp(%s),last_used_at=now(),
                    generation=generation+%s where id=%s and generation=%s and status='connected'""",
                    (config.seal(ctx,grant),grant["expires"],int(renewed),row["id"],row["generation"]))
        if not cur.rowcount:
            raise StorageError("La conexión cambió. Vuelve a consultar la fuente.",409)
        if renewed:
            audit(cur,ctx,"renewed")
    return row["id"], grant["access"]


def disconnect(ctx, config):
    row, grant = connection(ctx, config)
    google.google(google.REVOKE, form={"token": grant["refresh"]})
    with cursor(ctx, True) as cur:
        cur.execute("delete from oauth_states where owner_id=%s and company_id=%s",ctx)
        cur.execute("delete from connections where id=%s and generation=%s", (row["id"],row["generation"]))
        if not cur.rowcount:
            raise StorageError("La conexión cambió. Revisa su estado.",409)
        audit(cur,ctx,"revoked")


def find(ctx, sid):
    with cursor(ctx) as cur:
        row = cur.execute("select * from sources where id=%s and owner_id=%s and company_id=%s",
                          (sid, *ctx)).fetchone()
    if not row:
        raise StorageError("Vínculo no disponible.", 404)
    return row


def unlink(ctx, sid):
    with cursor(ctx, True) as cur:
        cur.execute("delete from sources where id=%s and owner_id=%s and company_id=%s", (sid, *ctx))
        if not cur.rowcount:
            raise StorageError("Vínculo no disponible.", 404)
        audit(cur,ctx,"unlinked",sid)


def save_recipe(session, recipe):
    ctx = session.owner_id, session.company_id
    origin = session.provenance
    sid = origin["drive"]["id"]
    if len(recipe)>256 or len(str(recipe))>128000:
        raise StorageError("La receta de transformaciones supera el límite permitido.",413)
    with cursor(ctx,True) as cur:
        cur.execute("""update sources set transformations=%s,revision=revision+1
            where id=%s and version=%s and transformations=%s""",
            (Jsonb(recipe),sid,origin["drive"]["version"],Jsonb(origin.get("transformations",[]))))
        if not cur.rowcount:
            raise StorageError("Otra sesión modificó el vínculo. Vuelve a abrirlo antes de editar.",409)
        audit(cur,ctx,"configured",sid)


def configure(ctx, sid, minutes, mapping, dashboard):
    from core.carga import ROLES
    row = find(ctx, sid)
    if mapping is not None and any(
        key not in {*ROLES, "ventas_actual", "ventas_ultimo"} or
        (column is not None and column not in row["columns_json"]) for key, column in mapping.items()
    ):
        raise StorageError("Verifica las columnas que deseas vincular.", 422)
    with cursor(ctx, True) as cur:
        cur.execute("""update sources set refresh_minutes=%s, mapping=coalesce(%s,mapping),
                       revision=revision+1,dashboard=coalesce(%s,dashboard) where id=%s""",
                    (minutes, Jsonb(mapping) if mapping is not None else None,
                     Jsonb(dashboard) if dashboard else None, sid))
        if not cur.rowcount:
            raise StorageError("Vínculo no disponible.", 404)
        audit(cur,ctx,"configured",sid)


def recent(ctx,sid):
    find(ctx,sid)
    with cursor(ctx) as cur:
        return cur.execute("""select status,version,checked_at from sync_history
            where source_id=%s order by checked_at desc limit 50""",(sid,)).fetchall()


def history(cur, ctx, sid, status, version):
    audit(cur,ctx,status,sid)
    cur.execute("""insert into sync_history(owner_id,company_id,source_id,status,version)
        select %s,%s,id,%s,%s from sources where id=%s""", (*ctx, status, version, sid))
    cur.execute("""delete from sync_history where id in
                   (select id from sync_history where source_id=%s order by checked_at desc offset 50)""", (sid,))


def record(ctx, cid, spec, meta, columns, sid):
    with cursor(ctx, True) as cur:
        if not cur.execute("select 1 from connections where id=%s", (cid,)).fetchone():
            raise StorageError("La conexión cambió. Vuelve a elegir el archivo.", 409)
        if spec.get("id"):
            # Concurrent refreshes must not replace a newer version.
            updated = cur.execute("""update sources set version=%s,name=%s,checked_at=now(),native=%s,
                revision=revision+case when version<>%s then 1 else 0 end
                where id=%s and connection_id=%s and version=%s and revision=%s returning id""",
                (meta["version"],meta["name"],meta["native"],meta["version"],sid,cid,spec["version"],spec["revision"])).fetchone()
            if not updated:
                raise StorageError("Cambió el vínculo. Vuelve a consultar Drive.", 409)
            history(cur, ctx, sid, "changed" if meta["version"] != spec["version"] else "opened", meta["version"])
        elif sid:
            cur.execute("""insert into sources(id,owner_id,company_id,connection_id,file_id,name,sheet,
                selection,header_row,refresh_minutes,columns_json,version,native,first_row,last_row)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict do nothing""",
                (sid, *ctx, cid, spec["file_id"], meta["name"], spec["sheet"], spec["selection"],
                 spec["header_row"], 0, Jsonb(columns), meta["version"],meta["native"],spec["first_row"],spec["last_row"]))
            if not cur.rowcount:
                raise StorageError("La fuente ya está vinculada. Ábrela desde la lista de Drive.", 409)
            audit(cur,ctx,"linked",sid)
            history(cur, ctx, sid, "opened", meta["version"])
        else:
            audit(cur,ctx,"imported")


def mark_checked(ctx, sid, success):
    with cursor(ctx, True) as cur:
        if success:
            cur.execute("update sources set checked_at=now() where id=%s", (sid,))
            if not cur.rowcount:
                raise StorageError("Vínculo no disponible.", 404)
        else:
            history(cur, ctx, sid, "failed", None)
