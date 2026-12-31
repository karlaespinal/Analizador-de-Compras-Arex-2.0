"""Consulta de solo lectura con la conexión de la aplicación antes de publicar."""
from pathlib import Path
import os
import sys

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def main():
    load_dotenv(ROOT / "backend/.env")
    ref = (ROOT / "supabase/.temp/project-ref").read_text().strip()
    dsn = os.getenv("AREX_AGENT_DATABASE_URL", "")
    if not ref or not dsn:
        raise SystemExit("Falta el proyecto vinculado o la conexión de AREX.")
    try:
        args = psycopg.conninfo.conninfo_to_dict(dsn)
        if (args.get("host") != f"db.{ref}.supabase.co" and
                not (args.get("host", "").endswith(".pooler.supabase.com")
                     and args.get("user", "").endswith("." + ref))):
            raise SystemExit("La conexión de AREX no coincide con el proyecto vinculado.")
        connectors = "--connectors" in sys.argv
        sql = Path(__file__).with_name("check_connectors.sql" if connectors else "space-check.sql").read_text(encoding="utf-8")
        with psycopg.connect(dsn, autocommit=True, sslmode="require", connect_timeout=7,
                             prepare_threshold=None) as db:
            cur = db.execute(sql)
            ready = False
            while True:
                if connectors and cur.description and cur.description[0].name == "rel":
                    ready = dict(cur.fetchall()) == dict.fromkeys(
                        ("connections", "sources", "oauth_states", "sync_history", "audit_events"), True)
                elif cur.description and cur.description[0].name == "space_ready":
                    ready = cur.fetchone() == (True,)
                if not cur.nextset():
                    break
    except psycopg.Error as exc:
        raise SystemExit(f"No se pudo validar Mi Espacio ({exc.sqlstate or type(exc).__name__}).") from None
    if connectors:
        if not ready:
            raise SystemExit("Conectores pendientes. Revisa el catálogo, los permisos y RLS.")
        print("Cinco controles del esquema privado de conectores correctos.")
    elif not ready:
        raise SystemExit("Revisa configuración, permisos y RLS de Mi Espacio.")
    else:
        print("Mi Espacio validado con arex_agent_runtime en modo de solo lectura.")


if __name__ == "__main__":
    main()
