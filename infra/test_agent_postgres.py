"""Ensayo opt-in en un contenedor desechable. Nunca utiliza el DSN del entorno."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import subprocess
import time
from uuid import uuid4

import psycopg
import pytest

from backend.services.arex_agent import audit, policy, storage
from backend.services.arex_agent.proposals import _revision


@pytest.fixture
def postgres(monkeypatch):
    if os.getenv("AREX_TEST_DOCKER") != "1":
        pytest.skip("Requiere Docker local con postgres:17 y AREX_TEST_DOCKER=1")
    password = secrets.token_hex(24)
    container = subprocess.check_output(
        ["docker", "run", "--rm", "--pull=never", "-d", "-e", "POSTGRES_PASSWORD",
         "-p", "127.0.0.1::5432", "postgres:17"], text=True,
        env={**os.environ, "POSTGRES_PASSWORD": password}).strip()
    try:
        port = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip().split(":")[-1]
        url = f"postgresql://postgres:{password}@127.0.0.1:{int(port)}/postgres"
        for _ in range(40):
            try:
                admin = psycopg.connect(url, autocommit=True, connect_timeout=2)
                break
            except psycopg.OperationalError:
                time.sleep(.5)
        else:
            pytest.fail("PostgreSQL local no disponible")
        with admin:
            admin.execute("""create role anon; create role authenticated;
                create schema auth; create table auth.users(id uuid primary key, banned_until timestamptz);
                create table public.roles(id uuid primary key, codigo text);
                create table public.empresa_usuarios(empresa_id uuid,usuario_id uuid,rol_id uuid,activo boolean);
                """)
            migration = Path(__file__).resolve().parents[1] / "supabase/migrations/20261217000100_arex_agent.sql"
            admin.execute(migration.read_text(encoding="utf8"))
            monkeypatch.setenv("AREX_AGENT_DATABASE_URL", url)
            yield admin
    finally:
        subprocess.run(["docker", "stop", "-t", "2", container], check=True)


def test_persistence_and_coordination(postgres):
    owner, user, company, other = (str(uuid4()) for _ in range(4))
    for actor, role in ((owner, "admin_empresa"), (user, "analista")):
        role_id = str(uuid4())
        postgres.execute("insert into auth.users(id) values (%s)", (actor,))
        postgres.execute("insert into public.roles values (%s,%s)", (role_id, role))
        postgres.execute("insert into empresa_usuarios values (%s,%s,%s,true)", (company, actor, role_id))
    assert not postgres.execute("select has_schema_privilege('authenticated','arex_agent','usage')").fetchone()[0]
    config = policy.Capabilities(delete=False)
    assert policy.configure(owner, company, config, 0)[1] == 1
    assert not policy.settings(user, company).delete
    assert policy.settings(user, None).delete
    with pytest.raises(storage.StorageError):
        policy.configure(owner, company, config, 0)
    with pytest.raises(storage.StorageError):
        policy.configure(user, company, config, 1)
    with pytest.raises(storage.StorageError):
        policy.settings(owner, other)
    audit.record(owner, company, "projected", "test", "completed", api_key="hidden")
    assert not audit.history(user, company) and not audit.history(owner, None)
    assert "api_key" not in audit.history(owner, company)[0]

    def apply(_):
        try:
            with _revision(owner, company, "result", 0) as commit:
                commit()
            return 200
        except storage.StorageError as exc:
            return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(apply, [1, 2])) == [200, 409]
    assert len(audit.history(owner, company)) == 2
    with pytest.raises(ValueError):
        with _revision(owner, company, "result", 1):
            raise ValueError("conflicto en memoria")
    assert postgres.execute("select count(*) from arex_agent.commits").fetchone()[0] == 1
    assert len(audit.history(owner, company)) == 2
    from backend.services.arex_agent.context import Context
    from backend.services.arex_tools import dispatch, apply_projected_proposal
    from backend.services.projected_sessions import create_projected_result, delete_projected_result
    import pandas as pd
    result = create_projected_result(owner, "demo", 1, False, pd.DataFrame({"Código": ["A"], "Stock": [1]}),
                                     company_id=company)
    try:
        ctx = Context(owner, None, company, result_id=result.result_id, role="admin_empresa")
        proposal = dispatch(ctx, "proponer_cambios_proyectado", {"operaciones": [
            dict(op="update_row", column="Stock", value=4, where_column="Código", where_value="A")
        ]})
        apply_projected_proposal(proposal["proposal_id"], owner, company)
        storage._pool(os.environ["AREX_AGENT_DATABASE_URL"]).dispose()
        assert result.dataframe.iloc[0]["Stock"] == 4
        assert audit.history(owner, company)[0]["after_sample"][0]["Stock"] == 4
        assert not policy.settings(owner, company).delete
    finally:
        delete_projected_result(result.result_id, owner)
    postgres.execute("update empresa_usuarios set activo=false where usuario_id=%s", (owner,))
    with pytest.raises(storage.StorageError):
        audit.history(owner, company)
