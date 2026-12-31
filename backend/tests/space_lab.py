"""Bootstrap only an empty, throwaway, loopback PostgreSQL database."""
import os
from pathlib import Path
from uuid import UUID
import psycopg

ROOT = Path(__file__).resolve().parents[2]
A,B,C,ADMIN,CO,OTHER = [str(UUID(int=i)) for i in (1,2,3,4,10,11)]


def lab_dsn():
    dsn = os.environ["AREX_SPACE_TEST_DSN"]
    args = psycopg.conninfo.conninfo_to_dict(dsn)
    if args.get("host") != "127.0.0.1" or args.get("dbname") != "space_test" or args.get("hostaddr"):
        raise RuntimeError("Only loopback space_test allowed")
    return dsn


def bootstrap(*, include_connectors=True):
    with psycopg.connect(lab_dsn(),autocommit=True) as db:
        db.execute("""
        create schema auth;
        create schema arex_admin;
        create role anon;
        create role authenticated;
        create table auth.users(id uuid primary key,email text,email_confirmed_at timestamptz default now(),
                                banned_until timestamptz,deleted_at timestamptz);
        create table public.roles(id int primary key,codigo text,alcance text);
        insert into public.roles values(1,'analista','empresa'),(2,'superadmin_arex','global');
        create table public.empresas(id uuid primary key);
        create table public.perfiles(usuario_id uuid,rol_global_id int);
        create table public.empresa_usuarios(usuario_id uuid,empresa_id uuid,rol_id int,activo boolean);
        create table arex_admin.owner_account(user_id uuid,verified_email text);
        """)
        for name in ("20261217000100_arex_agent.sql","20261229000400_mi_espacio.sql",
                     "20261230000100_google_drive.sql","20261230000200_active_workspace_sources.sql",
                     "20261230000300_data_connectors.sql"):
            if not include_connectors and name == "20261230000300_data_connectors.sql":
                continue
            db.execute((ROOT/"supabase/migrations"/name).read_text(encoding="utf-8"))
        db.execute("insert into public.empresas values(%s),(%s)",(CO,OTHER))
        for uid,company in ((A,CO),(B,CO),(C,OTHER),(ADMIN,OTHER)):
            db.execute("insert into auth.users(id,email) values(%s,'lab@example.invalid')",(uid,))
            db.execute("insert into public.empresa_usuarios values(%s,%s,1,true)",(uid,company))
        db.execute("insert into public.perfiles values(%s,2)",(ADMIN,))
        db.execute("insert into arex_admin.owner_account values(%s,'lab@example.invalid')",(ADMIN,))
        print("lab schema ready")


if __name__ == "__main__":
    bootstrap()
