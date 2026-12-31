"""Reconcile private storage. Run separately with the maintenance role, never as an HTTP endpoint."""
from contextlib import contextmanager
import os

import psycopg
from psycopg.rows import dict_row
from backend.services.space_objects import provider
from backend.services.workspace import erase, finish_delete, parts, verified, event, StorageError


@contextmanager
def maintenance():
    with psycopg.connect(os.environ["AREX_SPACE_MAINTENANCE_DSN"], row_factory=dict_row) as db:
        db.execute("set local role arex_space_maintenance")
        db.execute("set local search_path=arex_space,pg_catalog")
        db.execute("select pg_advisory_xact_lock(749012005)")
        yield db


def reconcile(*, deep=False):
    store = provider()
    with maintenance() as db:
        db.execute("update sources set removing=true where trash_until<=now()")
        db.execute("""update versions set state='deleting' where state='failed' or
          (state='reserved' and touched<now()-interval '1 hour') or
          source_id in (select id from sources where removing)""")
        pending = db.execute("select * from versions where state='deleting'").fetchall()
    errors = 0
    for v in pending:
        try:
            erase(store,v)
        except StorageError:
            errors += 1
            continue
        with maintenance() as db:
            finish_delete(db,v)
            event(db,v["owner_id"],v["company_id"],"cleaned",v["id"])
    with maintenance() as db:
        rows = db.execute("select id,info,state from versions where state in ('ready','damaged')").fetchall()
    found = store.inventory()
    changed = []
    for row in rows:
        status = "ready"
        for spec in parts(row["id"],row["info"]):
            if found.get(spec[0]) != spec[1]:
                status = "damaged"
                break
            if deep:
                try:
                    verified(store,spec)
                except StorageError:
                    status = "damaged"
                    break
        if status == "damaged":
            errors += 1
        if status != row["state"] and (deep or status == "damaged"):
            changed.append((status,row["id"]))
    with maintenance() as db:
        for status,vid in changed:
            db.execute("update versions set state=%s where id=%s and state in ('ready','damaged')",(status,vid))
        for row in db.execute("select id,info from versions"):
            for key,_,_ in parts(row["id"],row["info"]):
                found.pop(key,None)
        # Unknown objects are quarantined/accounted for, never automatically deleted.
        db.execute("delete from orphans")
        for key,size in found.items():
            db.execute("insert into orphans(object_key,bytes) values(%s,%s)",(key,size))
        db.execute("update settings set last_scan=now(),anomalies=%s",(errors+len(found),))
    return {"orphans":len(found),"failures":errors}


if __name__ == "__main__":
    try:
        print(reconcile(deep=True))
    except Exception:
        raise SystemExit("No se completó la conciliación. Revisa PostgreSQL y el proveedor privado.") from None
