"""Local-only release rehearsal using an isolated Docker network, never a linked database."""
from contextlib import ExitStack
import os
import secrets
import tempfile
import time
from unittest.mock import patch

import psycopg

from backend.tests.privacy_local_lab import docker, start, MIGRATIONS
from backend.tests.space_lab import A, CO, ROOT, bootstrap, lab_dsn


def check_disabled(dsn):
    from fastapi.testclient import TestClient
    from backend.main import app
    from backend.security import get_current_user
    from backend.api.routes import workspace
    from backend.services.arex_agent import storage

    principal = {"id": A, "access_token": "synthetic"}
    with patch.dict(app.dependency_overrides, {get_current_user: lambda: principal}), \
            patch.object(storage, "connection", lambda: psycopg.connect(dsn)), \
            patch.object(workspace, "verify_projected_company"), \
            patch.object(workspace, "verify_projected_company_write"), \
            TestClient(app, headers={"X-AREX-Company": CO}) as client:
        base = "/api/v1/integrations/google"
        assert client.get("/api/v1/space").status_code == 200
        assert client.get(base + "/status").json() == {"enabled": False, "status": "disabled"}
        assert client.get("/api/v1/drive").status_code == 503
        assert client.post(base + "/connect").status_code == 503
        assert client.post(base + "/picker-token").status_code == 503
        assert client.get(base + "/callback").status_code == 400


def check_sql(db, script):
    cur = db.execute((ROOT/"infra"/script).read_text(encoding="utf-8"))
    rows = []
    while True:
        if cur.description and cur.description[0].name in {"space_ready","rel"}:
            rows.extend(cur.fetchall())
        if not cur.nextset():
            return rows


def run():
    if not __debug__ or os.getenv("DOCKER_HOST") or not docker(
            "context","inspect","--format","{{.Endpoints.docker.Host}}").startswith(("npipe:", "unix:")):
        raise RuntimeError("Se requiere Docker local y Python sin optimización.")
    with ExitStack() as stack:
        net = "arex-release-" + secrets.token_hex(6)
        docker("network","create",net)
        stack.callback(docker,"network","rm",net)
        password = secrets.token_hex(32)
        port = start(stack,net,"pg","postgres:17",5432,dict(POSTGRES_PASSWORD=password, POSTGRES_DB="space_test"))
        url = f"postgresql://postgres:{password}@127.0.0.1:{port}/space_test"
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, dict(PYTHON_DOTENV_DISABLED="1", AREX_ENV="test",
            AREX_SPACE_TEST_DSN=url, AREX_AGENT_DATABASE_URL=url, AREX_SPACE_DIR=folder,
            AREX_SPACE_STORE="local", AREX_GOOGLE_CONNECTOR_ENABLED="false")))
        dsn = lab_dsn()
        for _ in range(80):
            try:
                psycopg.connect(dsn,connect_timeout=2).close()
                break
            except psycopg.OperationalError:
                time.sleep(.3)
        bootstrap(include_connectors=False)
        sql = (MIGRATIONS/"20261230000300_data_connectors.sql").read_text(encoding="utf-8")
        assert sql.rstrip().endswith("commit;")
        with psycopg.connect(dsn,autocommit=True) as db:
            assert check_sql(db,"space-check.sql") == [(True,)]
            assert sum(int(ready) for _,ready in check_sql(db,"check_connectors.sql")) == 1
            check_disabled(dsn)
            print("Base anterior operativa y Google apagado")
            sample = secrets.token_bytes(48)
            cid = db.execute("insert into arex_drive.connections(owner_id,company_id,credentials) values(%s,%s,%s) returning id",
                             (A,CO,sample)).fetchone()[0]
            sid = db.execute("""insert into arex_drive.sources(owner_id,company_id,connection_id,file_id,name,header_row,columns_json,version)
                              values(%s,%s,%s,'synthetic','sample',1,'[]','1') returning id""",(A,CO,cid)).fetchone()[0]
            db.execute("insert into arex_drive.sync_history(owner_id,company_id,source_id,status) values(%s,%s,%s,'opened')",(A,CO,sid))
            def verify(conn):
                assert conn.execute("""select c.credentials,s.version,h.status from arex_drive.connections c
                    join arex_drive.sources s on s.connection_id=c.id join arex_drive.sync_history h on h.source_id=s.id
                    where c.id=%s and s.id=%s""",(cid,sid)).fetchall() == [(sample,"1","opened")]
            def command(*args):
                docker("exec",net+"-pg",*args)
            command("pg_dump","-U","postgres","-Fc","-f","/tmp/old.dump","space_test")
            db.execute(sql.rstrip()[:-7]+"rollback;")
            assert db.execute("select to_regclass('arex_drive.oauth_states')").fetchone() == (None,)
            verify(db)
            db.execute(sql)
            verify(db)
            assert check_sql(db,"space-check.sql") == [(True,)]
            assert dict(check_sql(db,"check_connectors.sql")) == dict.fromkeys(
                ("connections","sources","oauth_states","sync_history","audit_events"), True)
            check_disabled(dsn)
            print("Migración, RLS 5/5, rollback transaccional y conservación correctos")
            command("createdb","-U","postgres","restored")
            command("pg_restore","-U","postgres","--exit-on-error","--single-transaction","-d","restored","/tmp/old.dump")
            with psycopg.connect(dsn,dbname="restored",autocommit=True) as restored:
                verify(restored)
                assert restored.execute("select to_regclass('arex_drive.oauth_states')").fetchone() == (None,)
                assert check_sql(restored,"space-check.sql") == [(True,)]
            print("Restauración independiente correcta")


if __name__ == "__main__":
    run()
