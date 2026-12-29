"""Ensayo optativo en el contenedor efímero de privacy_local_lab. Sin conexión remota."""
import hashlib
import json
from pathlib import Path
from uuid import uuid4

import pandas as pd
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from backend.services.consolidation import storage

HERE = Path(__file__).parent
GROUPS = ("appearance", "mdm", "models", "privacy")


class StopPlan(RuntimeError):
    pass


def checked_plan(migrations):
    plan = json.loads((HERE / "reconciliation_manifest.json").read_text(encoding="utf8"))
    if [p.name for p in migrations] != [m["file"] for m in plan]:
        raise StopPlan("Cambió el inventario de migraciones.")
    for entry, path in zip(plan, migrations, strict=True):
        body = path.read_text(encoding="utf8")
        if hashlib.sha256(body.encode()).hexdigest() != entry["sha256_lf"]:
            raise StopPlan("Cambió la migración " + path.name)
        entry["body"] = body
    return plan


def catalog(db):
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("set transaction read only")
        return cur.execute((HERE / "reconciliation_catalog.sql").read_text(encoding="utf8")).fetchone()


def check_start(state):
    expected = json.loads((HERE / "reconciliation_base.json").read_text(encoding="utf8"))
    if state != expected:
        changes = sorted(k for k in set(state) | set(expected) if state.get(k) != expected.get(k))
        raise StopPlan("Diferencias respecto al corte de solo lectura: " + ", ".join(changes))


def seed(db, owner):
    from backend.services.arex_agent.storage import transaction

    company = db.execute("select empresa_id from public.empresa_usuarios where usuario_id=%s", (owner,)).fetchone()[0]
    with db.transaction():
        db.execute("select set_config('request.jwt.claims',%s,true)", (json.dumps({"sub": owner}),))
        db.execute("set local role authenticated")
        db.execute("select * from public.accept_arex_privacy('1.0')")
        db.execute("insert into public.preferencias_usuario (usuario_id,empresa_id,preferencias) "
                   "values (%s,%s,%s)", (owner, company, Jsonb({"test": "persistencia"})))
    project = uuid4()
    codes = [str(101 + i).zfill(6) for i in range(6)]
    frames = [pd.DataFrame({"Articulo_ID": codes * 48, "Fecha": pd.date_range("2024-01-01", periods=288),
                            "Importe": list(range(1, 289))}),
              pd.DataFrame({"Articulo_ID": codes})]
    sources = [uuid4(), uuid4()]
    with transaction(owner, str(company), exclusive=True) as (conn, scope):
        conn.execute("insert into arex_agent.consolidation_projects "
                     "(id, scope, owner_id, company_id, metadata, revision) values (%s,%s,%s,%s,%s,7)",
                     (project, scope, owner, company, Jsonb({"name": "Ventas", "model": {"zoom": 1}})))
        for sid, frame in zip(sources, frames, strict=True):
            payload, manifest, fmt = storage._snapshot_artifact(frame)
            metadata = dict(columns=list(frame.columns), rows=len(frame), dtype_manifest=manifest,
                            artifact_format=fmt, artifact_sha256=hashlib.sha256(payload).hexdigest(),
                            semantic_sha256=storage.semantic_fingerprint(frame))
            conn.execute("insert into arex_agent.consolidation_sources "
                         "(source_id,project_id,scope,owner_id,metadata,artifact) values (%s,%s,%s,%s,%s,%s)",
                         (sid, project, scope, owner, Jsonb(metadata), payload))
        definition = dict(source_id=str(sources[0]), target_id=str(sources[1]), status="confirmed",
                          source_columns=["Articulo_ID"], target_columns=["Articulo_ID"],
                          cardinality="N:1", filter_direction="single")
        conn.execute("insert into arex_agent.consolidation_relationships "
                     "(relationship_id,project_id,scope,owner_id,definition) values (%s,%s,%s,%s,%s)",
                     (uuid4(), project, scope, owner, Jsonb(definition)))
        conn.execute("insert into arex_agent.capabilities (scope,options,changed_by) values (%s,'{}',%s)",
                     (scope, owner))
        conn.execute("insert into arex_agent.events (scope,actor,event) values (%s,%s,'{}')", (scope, owner))
        conn.execute("insert into arex_agent.commits (scope,actor,target,version,operation_id) "
                     "values (%s,%s,'test',1,%s)", (scope, owner, str(uuid4())))
    return sources, frames


def baseline_rows(db, plan):
    # Solo datos sintéticos. Comparar todos los valores, incluidos bytea, JSON, fechas e identificadores.
    tables = [t for item in plan if item["group"] == "base" for t in item["tables"]]
    snapshots = {}
    for table in tables:
        query = sql.SQL("select to_jsonb(t)::text from {} t order by 1").format(sql.Identifier(*table.split(".")))
        snapshots[table] = db.execute(query).fetchall()
    return snapshots


def apply_group(db, plan, group, *, simulate_failure=False):
    # Los archivos ya fueron verificados. Se unen en una sola transacción por grupo,
    # quitando exclusivamente sus delimitadores exteriores en memoria.
    with db.transaction():
        db.execute("set local lock_timeout='3s'")
        db.execute("set local statement_timeout='30s'")
        for entry in plan:
            if entry["group"] != group:
                continue
            for table in entry["tables"]:
                if db.execute("select to_regclass(%s)", (table,)).fetchone()[0]:
                    raise StopPlan("Objeto previamente existente: " + table)
            body = entry["body"]
            if group != "appearance":
                before, opening, rest = body.partition("begin;")
                script, closing, after = rest.rpartition("commit;")
                if not opening or not closing or after.strip() or any(
                    line.strip() and not line.strip().startswith("--") for line in before.splitlines()
                ):
                    raise StopPlan("Delimitadores inesperados en " + entry["file"])
                body = script
            db.execute(body)
        if simulate_failure:
            db.execute("select 1/0")


def rehearse(db, owner, migrations):
    # Nunca ejecutar sobre un DSN proporcionado externamente.
    if db.info.host != "127.0.0.1" or not db.autocommit or not __debug__:
        raise StopPlan("Se requiere el PostgreSQL del laboratorio y las aserciones activas.")
    plan = checked_plan(migrations)
    check_start(catalog(db))
    sources, frames = seed(db, owner)
    original = baseline_rows(db, plan)
    assert len(original) == 13 and all(original.values()), [k for k, v in original.items() if not v]
    print("OK 93 firmas de partida, 13 tablas con datos y", sum(map(len, original.values())), "filas")

    # Simular colisiones dentro de transacciones que se revierten incondicionalmente.
    with db.transaction(force_rollback=True):
        db.execute("create table public.preferencias_apariencia (valor text)")
        try:
            apply_group(db, plan, "appearance")
        except StopPlan as exc:
            assert "Objeto previamente existente" in str(exc)
        else:
            raise AssertionError("No detectó la tabla existente")
    with db.transaction(force_rollback=True):
        db.execute("alter role authenticator set pgrst.db_pre_request='public.otro_control'")
        try:
            apply_group(db, plan, "privacy")
        except psycopg.errors.RaiseException as exc:
            assert "db_pre_request" in str(exc)
        else:
            raise AssertionError("No detectó el hook existente")
    check_start(catalog(db))
    print("OK detención por tabla existente y por hook ajeno")

    for group in GROUPS:
        state = catalog(db)
        try:
            apply_group(db, plan, group, simulate_failure=True)
        except psycopg.errors.DivisionByZero:
            pass
        else:
            raise AssertionError("Faltó el fallo inyectado")
        assert state == catalog(db), group
        assert original == baseline_rows(db, plan), group
        apply_group(db, plan, group)
        current = catalog(db)
        assert all(current["signatures"].get(k) == v for k, v in state["signatures"].items()), group
        assert original == baseline_rows(db, plan), group
        assert current["hooks"] == int(group == "privacy")
        print("OK", group, "rollback, aplicación y conservación", len(current["signatures"]),
              hashlib.sha256(json.dumps(current["signatures"], sort_keys=True).encode()).hexdigest())

    digest = hashlib.sha256(json.dumps(current, sort_keys=True).encode()).hexdigest()
    # Referencia de la instalación limpia PostgreSQL 17 del mismo manifiesto.
    assert digest == "c7f153982afb4a0c840670b2d754bca51908f6fecf6daf8a5f68c84aa682df19", digest
    for sid, frame in zip(sources, frames, strict=True):
        payload, meta = db.execute("select artifact,metadata from arex_agent.consolidation_sources "
                                   "where source_id=%s", (sid,)).fetchone()
        pd.testing.assert_frame_equal(frame, storage.restore_snapshot(bytes(payload), meta))
    try:
        check_start(current)
    except StopPlan:
        pass
    else:
        raise AssertionError("No detectó una segunda aplicación")
    print("OK 210 firmas coincidentes, XLSX recuperados y repetición detenida")
