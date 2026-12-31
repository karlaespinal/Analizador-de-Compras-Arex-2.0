"""Laboratorio optativo y desechable. Ejecutar desde la raíz con python -m backend.tests.privacy_local_lab."""
import os
import secrets
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "supabase" / "migrations"


def docker(*args, env=None):
    return subprocess.run(["docker", *args], check=True, text=True, stdout=subprocess.PIPE, env=env).stdout.strip()


def start(stack, net, name, image, port, settings):
    container = net + "-" + name
    env = {**os.environ, **settings}
    flags = [part for key in settings for part in ("-e", key)]
    docker("run", "--pull=never", "-d", "--name", container, "--network", net,
           "--network-alias", name, "-p", f"127.0.0.1::{port}", *flags, image, env=env)
    stack.callback(docker, "rm", "-f", "-v", container)
    return int(docker("port", container, str(port) + "/tcp").split(":")[-1])


def wait(url):
    for _ in range(20):
        try:
            if httpx.get(url, timeout=1, trust_env=False).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(.25)
    raise RuntimeError("Servicio local no listo: " + url)


def check_catalog(db, *, complete):
    from psycopg.rows import dict_row

    sql = (ROOT / "backend/tests/arex_catalog_check.sql").read_text(encoding="utf-8")
    with db.transaction(), db.cursor(row_factory=dict_row) as cursor:
        cursor.execute("set transaction read only")
        state = cursor.execute(sql).fetchone()
    assert state["read_only"] == "on" and state["unsafe_private_tables"] == 0, state
    draft_table = db.execute(
        "select to_regclass('arex_agent.consolidation_indicator_drafts') is not null"
    ).fetchone()[0]
    expected_policies = 8 if complete and draft_table else 6
    assert state["access_function"] and state["consolidation_policies"] == expected_policies, state
    assert state["privacy_grants"] and state["privacy_rpc"], state
    expected_private_tables = (24 if draft_table else 23) if complete else 6
    assert state["private_tables"] == expected_private_tables, state
    for key in ("appearance", "privacy_hook", "blocked_guard"):
        assert state[key] is complete, state


def lab(*, partial=False, reconcile=False, stage_d=False, f4=False, f5=False):
    f4 = f4 or f5
    if f4:
        if (partial or reconcile or stage_d or not __debug__ or os.getenv("DOCKER_HOST")
                or not docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").startswith("npipe:////./pipe/docker")):
            raise ValueError("F4 exige Docker Desktop local, aserciones y ejecución exclusiva.")
    if stage_d and (partial or reconcile or not __debug__):
        raise ValueError("Usa --stage-d por separado y con las aserciones habilitadas.")
    if reconcile:
        partial = True
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    from fastapi.testclient import TestClient
    from backend.main import create_app
    from backend.services import privacy
    from backend import security
    from supabase import create_client

    with ExitStack() as stack:
        net = "arex-privacy-" + secrets.token_hex(5)
        secret = secrets.token_hex(36)
        pwd = secrets.token_hex(24)
        docker("network", "create", net)
        stack.callback(docker, "network", "rm", net)
        port = start(stack, net, "pg", "postgres:17", 5432, {"POSTGRES_PASSWORD": pwd})
        for _ in range(65):
            try:
                db = psycopg.connect(host="127.0.0.1", port=port, user="postgres", password=pwd,
                                     dbname="postgres", autocommit=True, connect_timeout=2)
                break
            except psycopg.OperationalError:
                time.sleep(.3)
        else:
            raise RuntimeError("PostgreSQL local no disponible")
        stack.callback(db.close)
        db.execute("""
            create role anon nologin;
            create role authenticated nologin;
            create role service_role nologin bypassrls;
            create role authenticator login noinherit;
            grant anon, authenticated, service_role to authenticator;
            create role supabase_auth_admin login;
            create schema auth authorization supabase_auth_admin;
            alter role supabase_auth_admin set search_path=auth,public;
            grant usage on schema auth to authenticated;
            create table public.business_example (id int primary key);
            grant select on public.business_example to authenticated;
            create function public.company_example() returns int language sql as $$select 1$$;
        """)
        for role in ("authenticator", "supabase_auth_admin"):
            db.execute(psycopg.sql.SQL("alter role {} password {}").format(
                psycopg.sql.Identifier(role), psycopg.sql.Literal(pwd)))
        auth_port = start(stack, net, "auth", "public.ecr.aws/supabase/gotrue:v2.199.0", 9999, {
            "GOTRUE_API_HOST": "0.0.0.0", "GOTRUE_API_PORT": "9999",
            "API_EXTERNAL_URL": "http://127.0.0.1:9999", "GOTRUE_SITE_URL": "http://localhost",
            "GOTRUE_DB_DRIVER": "postgres",
            "GOTRUE_DB_DATABASE_URL": f"postgres://supabase_auth_admin:{pwd}@pg:5432/postgres?sslmode=disable",
            "GOTRUE_JWT_SECRET": secret, "GOTRUE_JWT_AUD": "authenticated",
            "GOTRUE_JWT_DEFAULT_GROUP_NAME": "authenticated", "GOTRUE_EXTERNAL_EMAIL_ENABLED": "true",
            "GOTRUE_MAILER_AUTOCONFIRM": "true", "GOTRUE_RATE_LIMIT_EMAIL_SENT": "100",
        })
        auth = f"http://127.0.0.1:{auth_port}"
        wait(auth + "/health")
        db.execute("""
            create or replace function auth.jwt() returns jsonb language sql stable as
              $$select nullif(current_setting('request.jwt.claims',true),'')::jsonb$$;
            create or replace function auth.uid() returns uuid language sql stable as
              $$select (auth.jwt()->>'sub')::uuid$$;
        """)
        migrations = sorted(MIGRATIONS.glob("*.sql"))
        if reconcile:
            from backend.tests.reconciliation_lab import checked_plan, rehearse
            checked_plan(migrations)
        first_privacy = MIGRATIONS / "20261222000100_user_privacy_acceptances.sql"
        split = migrations.index(first_privacy)
        # Segundo escenario: instalar primero solo los módulos presentes en el corte remoto.
        missing = {"20261214000100", "20261220000100", "20261220000200", "20261221000100",
                   "20261221000200", "20261221000300", "20261221000400"}
        deferred = [m for m in migrations[:split] if partial and m.name[:14] in missing]
        for migration in migrations[:split]:
            if migration not in deferred:
                db.execute(migration.read_text(encoding="utf-8"))
        http = stack.enter_context(httpx.Client(trust_env=False, timeout=6))

        def account(name, password, register=False):
            url = "/signup" if register else "/token?grant_type=password"
            r = http.post(auth + url, json={"email": name + "@example.org", "password": password,
                "data": {"company_name": name + " Lab", "country": "Bolivia"}})
            assert r.status_code == 200, ("auth", r.status_code)
            return r.json()["user"]["id"], {"Authorization": "Bearer " + r.json()["access_token"]}

        uid, a = account("alice", pwd, True)
        # Cuenta y JWT anteriores a la instalación, sin aceptación precargada.
        db.execute(first_privacy.read_text(encoding="utf-8"))
        db.execute(psycopg.sql.SQL("create role privacy_lab_runtime login noinherit password {} "
                                   "in role arex_agent_runtime").format(psycopg.sql.Literal(pwd)))
        runtime_dsn = f"postgresql://privacy_lab_runtime:{pwd}@127.0.0.1:{port}/postgres"
        stack.enter_context(patch.dict(os.environ, AREX_AGENT_DATABASE_URL=runtime_dsn))
        from backend.services.arex_agent import storage
        if f4:
            from backend.tests.arex_f4_lab import exercise
            uid2, _ = account("bob", pwd, True)
            with patch.dict(os.environ, AREX_F4_LOCAL="1", AREX_F5_LOCAL="1" if f5 else "0"):
                exercise(db, uid, uid2)
            return
        if reconcile:
            rehearse(db, uid, migrations)
            check_catalog(db, complete=True)
            return
        if partial:
            check_catalog(db, complete=False)
            # Consulta sin filas en la base sintética. Comprobar el diagnóstico y la reversión.
            try:
                with storage.transaction(uid, None) as (runtime, _):
                    runtime.execute("select 1 from arex_agent.published_models limit 0")
            except storage.StorageError as exc:
                assert exc.status_code == 503 and "soporte" in exc.detail
            else:
                raise AssertionError("Se esperaba que el registro aún no estuviera instalado")
            with storage.transaction(uid, None) as (runtime, _):
                runtime.execute("select 1 from arex_agent.consolidation_relationships limit 0")
            print("OK esquema parcial, objeto ausente 503 y reutilización tras rollback")
        if not stage_d:
            for migration in deferred + migrations[split + 1:]:
                db.execute(migration.read_text(encoding="utf-8"))
            check_catalog(db, complete=True)
        with storage.transaction(uid, None) as (runtime, _):
            runtime.execute("select 1 from arex_agent.published_models limit 0")
        scenario = "etapa C antes del cambio" if stage_d else ("actualización parcial" if partial else "instalación limpia")
        print("OK catálogo", scenario)
        assert db.execute("select count(*) from public.user_privacy_acceptances").fetchone()[0] == 0
        rest_port = start(stack, net, "rest", "public.ecr.aws/supabase/postgrest:v16.8", 3000, {
            "PGRST_DB_URI": f"postgres://authenticator:{pwd}@pg:5432/postgres",
            "PGRST_DB_ANON_ROLE": "anon", "PGRST_DB_SCHEMAS": "public", "PGRST_JWT_SECRET": secret,
        })
        rest = f"http://127.0.0.1:{rest_port}"
        wait(rest + "/")
        uid2, b = account("bob", pwd, True)
        assert uid != uid2
        if stage_d:
            from backend.tests.privacy_stage_d_lab import activate, browser_flow
            activate(db, migrations, http, rest, a, b)
            check_catalog(db, complete=True)
        assert http.get(rest + "/empresas", headers=a).status_code == 403
        if not stage_d:
            assert http.post(rest + "/rpc/obtener_contexto_usuario", headers=b, json={}).status_code == 403
        table = rest + "/user_privacy_acceptances"
        assert http.get(table).status_code in (401, 403)
        assert http.get(rest + "/business_example", headers=a).status_code == 403
        assert http.post(rest + "/rpc/company_example", headers=a if stage_d else b, json={}).status_code == 403
        # Adapt only the two URL prefixes normally provided by the Supabase gateway.
        real_auth = create_client(auth, "local-public").auth
        real_auth._url = auth
        stack.enter_context(patch("supabase.create_client", return_value=type("Local", (), {"auth": real_auth})))
        stack.enter_context(patch.object(security, "get_supabase_credentials", return_value=(auth, "local")))
        stack.enter_context(patch.object(privacy, "get_supabase_credentials", return_value=(rest, "local")))

        def rewrite(request):
            assert request.url.host == "127.0.0.1" and request.url.port == rest_port
            request.url = request.url.copy_with(path=request.url.path.removeprefix("/rest/v1"))

        api = stack.enter_context(httpx.Client(trust_env=False, event_hooks={"request": [rewrite]}))
        stack.enter_context(patch.object(privacy, "_transport", return_value=api))
        client = stack.enter_context(TestClient(create_app()))
        if stage_d:
            browser_flow(stack, db, client, rest, api, uid, a, b)
            return
        base = "/api/v1/privacy/"
        payload = {"policy_version": "1.0", "accepted": True}
        status = client.get(base + "status", headers=a)
        assert status.status_code == 200 and status.json()["accepted"] is False, status.text
        assert client.get("/api/v1/data/sources", headers=a).status_code == 403

        def accept(_):
            r = client.post(base + "accept", headers=a, json=payload)
            assert r.status_code == 200, r.text
            return r.json()["accepted_at"]

        with ThreadPoolExecutor(max_workers=5) as workers:
            dates = list(workers.map(accept, range(10)))
        assert len(set(dates)) == 1 and dates[0]
        assert db.execute("select count(*) from public.user_privacy_acceptances").fetchone()[0] == 1
        assert http.get(rest + "/business_example", headers=a).status_code == 200
        assert http.get(table, headers=b).json() == []
        assert client.get(base + "status", headers=b).json()["accepted"] is False
        assert client.get("/api/v1/companies/context", headers=b).status_code == 403
        assert client.get("/api/v1/data/sources", headers=a).status_code == 200
        for key, value in [("user_id", uid), ("accepted_at", dates[0]), ("policy_version", "99")]:
            assert http.post(table, headers=b, json={"policy_version": "1.0", key: value}).status_code == 403
        for headers in (a, b):
            assert http.patch(table + "?user_id=eq." + uid, headers=headers,
                              json={"policy_version": "2"}).status_code == 403
            assert http.delete(table + "?user_id=eq." + uid, headers=headers).status_code == 403
        assert http.put(auth + "/user", headers=a, json={"password": pwd + "x"}).status_code == 200
        _, later = account("alice", pwd + "x")
        assert client.get(base + "status", headers=later).json()["accepted_at"] == dates[0]
        assert client.post(base + "accept", headers=b, json=payload).status_code == 200
        assert len(http.get(table, headers=b).json()) == 1
        assert db.execute("select count(*) from public.user_privacy_acceptances").fetchone()[0] == 2
        companies = http.get(rest + "/empresas", headers=later).json()
        others = http.get(rest + "/empresas", headers=b).json()
        assert len(companies) == len(others) == 1 and companies[0]["id"] != others[0]["id"]
        assert http.post(rest + "/rpc/obtener_contexto_usuario", headers=b, json={}).status_code == 200
        # PostgREST y Auth son los del contenedor. Solo se adapta el prefijo del gateway.
        from postgrest import SyncPostgrestClient
        from backend.services import projected_settings

        def company_client(token):
            return SyncPostgrestClient(rest, headers={"Authorization": "Bearer " + token}, http_client=api)

        stack.enter_context(patch.object(projected_settings, "_client_for_user", side_effect=company_client))
        first, second = companies[0]["id"], others[0]["id"]
        owner = {**later, "X-AREX-Company": first}
        switched = {**later, "X-AREX-Company": second}
        reader = {**b, "X-AREX-Company": first}
        projects = "/api/v1/consolidation/projects"
        assert client.get(projects, headers=switched).status_code == 403
        assert client.get(projects, headers=reader).status_code == 403
        # Una sola empresa activa por cuenta. Trasladar únicamente al lector del laboratorio.
        db.execute("update public.empresa_usuarios set activo=false where usuario_id=%s", (uid2,))
        db.execute("insert into public.empresa_usuarios (empresa_id,usuario_id,rol_id) "
                   "select %s,%s,id from public.roles where codigo='usuario_estandar'", (first, uid2))
        assert client.get("/api/v1/space", headers=owner).status_code == 200
        assert client.get("/api/v1/space", headers=switched).status_code == 403
        assert client.get(projects, headers=reader).status_code == 200
        denied = client.post(projects, headers=reader, json={"name": "Sin permiso"})
        assert denied.status_code == 403 and "X-AREX-Privacy" not in denied.headers
        created = client.post(projects, headers=owner, json={"name": "Empresa uno"})
        assert created.status_code == 201, created.status_code
        path = projects + "/" + created.json()["project_id"]
        assert client.get(path, headers=owner).status_code == 200
        assert client.get(path, headers=switched).status_code == 403
        assert client.get(path, headers=reader).status_code == 404
        assert client.post(path + "/save", headers=reader).status_code == 403
        assert client.get(path, headers=owner).status_code == 200
        db.execute("update public.empresa_usuarios set activo=false where usuario_id=%s and empresa_id=%s",
                   (uid2, first))
        assert client.get(projects, headers=reader).status_code == 403
        print("OK dos identidades, cambio de empresa, lectura, escritura, revocación")

        # Reutilizar el JWT anterior al bloqueo. El hook debe cerrar también las dos excepciones.
        db.execute("update auth.users set banned_until=now()+interval '1 hour' where id=%s", (uid2,))
        assert http.get(rest + "/empresas", headers=b).status_code == 403
        assert http.get(table, headers=b).status_code == 403
        assert http.post(rest + "/rpc/accept_arex_privacy", json={"p_version": "1.0"}, headers=b).status_code == 403
        assert client.get(base + "status", headers=b).status_code in (401, 403)
        assert client.get("/api/v1/data/sources", headers=b).status_code in (401, 403)
        assert client.get("/api/v1/data/sources", headers=later).status_code == 200
        assert db.execute("select count(*) from public.user_privacy_acceptances").fetchone()[0] == 2
        print("OK Auth, contraseña, JWT, PostgREST, RLS, concurrencia, bloqueo, aislamiento y FastAPI")

        # Ejecutar también la regresión optativa PostgreSQL con dos empresas sintéticas.
        import sys
        db.execute("update auth.users set banned_until=null where id=%s", (uid2,))
        db.execute("update public.empresa_usuarios set activo=true where usuario_id=%s and empresa_id=%s", (uid2, second))
        env = dict(os.environ, AREX_CONSOLIDATION_TEST_OTHER_OWNER_ID=uid2, AREX_CONSOLIDATION_INTEGRATION_TESTS="1",
                   AREX_CONSOLIDATION_TEST_OWNER_ID=uid,
                   AREX_CONSOLIDATION_TEST_COMPANY_ID=companies[0]["id"],
                   AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID=others[0]["id"],
                   AREX_CONSOLIDATION_TEST_DATABASE_URL=runtime_dsn)
        subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "backend/tests/test_consolidation_postgres_integration.py", "--tb=short"], env=env,
                       check=True, cwd=ROOT)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--partial", action="store_true", help="Ensayar actualización desde el esquema parcial.")
    parser.add_argument("--reconcile", action="store_true", help="Verificar conservación y reversión por grupo.")
    parser.add_argument("--stage-d", action="store_true", help="Verificar la transición a D y Chromium sin tráfico externo.")
    parser.add_argument("--f4", action="store_true", help="Ensayar F4 en PostgreSQL efímero antes de D.")
    parser.add_argument("--f5", action="store_true", help="Ensayar publicación asistida con F4 y sin etapa D.")
    args = parser.parse_args()
    lab(partial=args.partial, reconcile=args.reconcile, stage_d=args.stage_d, f4=args.f4, f5=args.f5)
