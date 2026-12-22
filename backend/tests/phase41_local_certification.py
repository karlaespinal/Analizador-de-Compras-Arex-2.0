"""Certificación local de Fase 4.1; nunca apunta a Supabase de producción."""

from __future__ import annotations

import base64
import csv
from decimal import Decimal
import hashlib
import hmac
import io
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
DB_CONTAINER = "supabase_db_agent-lab-20261217"
AUTH_CONTAINER = "supabase_auth_agent-lab-20261217"
SUPABASE_URL = "http://127.0.0.1:54321"
APP_URL = "http://127.0.0.1:18011"
MAIN_COMPANY_ID = "372ea3e8-4d94-485c-9605-f34dbe00646a"
OTHER_COMPANY_ID = "b4fb4699-5e2e-4afa-b22a-02661af0b57f"
APPROVED_CDN_HOST = "esm.sh"
ENVIRONMENT_KEYS = (
    "AREX_AGENT_DATABASE_URL", "AREX_AGENT_REQUIRE_DATABASE", "SUPABASE_URL", "SUPABASE_ANON_KEY",
    "SUPABASE_REDIRECT_URL", "AREX_CONSOLIDATION_INTEGRATION_TESTS",
    "AREX_CONSOLIDATION_TEST_DATABASE_URL", "AREX_CONSOLIDATION_TEST_OWNER_ID",
    "AREX_CONSOLIDATION_TEST_COMPANY_ID", "AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID",
)


def _b64url(payload: bytes) -> str:
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _local_anon_key(jwt_secret: str) -> str:
    issued = int(time.time())
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps({
        "iss": "supabase", "ref": "agent-lab-20261217", "role": "anon",
        "iat": issued, "exp": issued + 3600,
    }, separators=(",", ":")).encode())
    message = f"{header}.{payload}"
    signature = hmac.new(jwt_secret.encode(), message.encode(), hashlib.sha256).digest()
    return f"{message}.{_b64url(signature)}"


def _csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def _numeric_equal(actual: Any, expected: Any) -> bool:
    try:
        return Decimal(str(actual)) == Decimal(str(expected))
    except (ArithmeticError, TypeError, ValueError):
        return False


def _step(name: str, kind: str, parameters: dict[str, Any]) -> dict[str, Any]:
    return {"step_id": str(uuid4()), "name": name, "type": kind, "parameters": parameters, "enabled": True}


class LocalCertification:
    def __init__(self) -> None:
        self.owner_id = ""
        self.email = f"arex-phase41-{uuid4().hex}@example.test"
        self.auth_password = secrets.token_urlsafe(24) + "Aa1!"
        self.login = "arex_agent_cert_" + uuid4().hex[:12]
        self.database_password = secrets.token_hex(32)
        self.anon_key = ""
        self.dsn = ""
        self.project_id = ""
        self.project_name = f"AREX Fase 4.1 {uuid4().hex[:8]}"
        self.analytics_query_id = "phase5-certification-sales-by-period"
        self.analytics_snapshot: dict[str, Any] | None = None
        self.analytics_additional_cases: list[dict[str, Any]] = []
        self.analytics_drill_snapshot: dict[str, Any] | None = None
        self.mdm_snapshot: dict[str, Any] | None = None
        self.rolling_saved_query_id = "phase54-certification-rolling"
        self.execution_ids: list[str] = []
        self.server: subprocess.Popen | None = None
        self.server_log_path: Path | None = None
        self.server_log_handle = None
        self.client: httpx.Client | None = None
        self.parent_environment = {key: os.environ.get(key) for key in ENVIRONMENT_KEYS}
        self.external_hosts: set[str] = set()
        self.page_errors: list[str] = []
        self.console_errors: list[str] = []
        self.api_errors: list[str] = []
        self.api_posts: list[str] = []
        self.modules: dict[str, Any] = {}
        self.cleanup_error = ""
        self.download_api_available = False
        self._phase = "inicio"

    def _docker_json(self, container: str) -> dict[str, Any]:
        result = subprocess.run(
            ["docker", "inspect", container], capture_output=True, text=True, check=False,
        )
        if result.returncode:
            raise RuntimeError(f"No se puede inspeccionar el recurso local {container}.")
        info = json.loads(result.stdout)[0]
        if info.get("State", {}).get("Running") is not True:
            raise RuntimeError(f"El contenedor local {container} no está ejecutándose.")
        return info

    def _psql(self, sql: str) -> str:
        result = subprocess.run(
            ["docker", "exec", "-i", DB_CONTAINER, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
             "-U", "postgres", "-d", "postgres"],
            input=sql, capture_output=True, text=True, check=False,
        )
        if result.returncode:
            raise RuntimeError("Falló una operación SQL local de preparación o limpieza.")
        return result.stdout.strip()

    def _verify_local_stack(self) -> str:
        self._phase = "verificación de contenedores locales"
        auth = self._docker_json(AUTH_CONTAINER)
        self._docker_json(DB_CONTAINER)
        for port in (54321, 54322):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    pass
            except OSError as exc:
                raise RuntimeError(f"El puerto loopback local {port} no está disponible.") from exc
        secret = next((value.split("=", 1)[1] for value in auth.get("Config", {}).get("Env", [])
                       if value.startswith("GOTRUE_JWT_SECRET=")), "")
        if len(secret) < 32:
            raise RuntimeError("No se encontró el secreto JWT del contenedor Auth local esperado.")
        self.anon_key = _local_anon_key(secret)
        secret = ""
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", 18011))
        except OSError as exc:
            raise RuntimeError("El puerto 18011 no se pudo reservar exclusivamente; no se detendrá otro proceso.") from exc
        finally:
            probe.close()
        return self.anon_key

    def _apply_local_mdm_execution_migration(self) -> None:
        self._phase = "aplicación de migración MDM únicamente en PostgreSQL local"
        migration_path = ROOT / "supabase" / "migrations" / "20261220000200_mdm_execution_lifecycle.sql"
        migration = migration_path.read_text(encoding="utf-8")
        result = subprocess.run(
            ["docker", "exec", "-i", DB_CONTAINER, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
             "-U", "postgres", "-d", "postgres"],
            input=migration, capture_output=True, text=True, timeout=120, check=False,
        )
        if result.returncode:
            raise RuntimeError("No se pudo aplicar la migración MDM al contenedor PostgreSQL local validado.")

    def _create_identity_and_login(self) -> None:
        self._phase = "identidad local y login PostgreSQL mínimo"
        response = httpx.post(
            f"{SUPABASE_URL}/auth/v1/signup",
            headers={"apikey": self.anon_key, "Authorization": f"Bearer {self.anon_key}"},
            json={"email": self.email, "password": self.auth_password,
                  "data": {"full_name": "AREX Fase 4.1 Synthetic"}},
            timeout=20,
        )
        if response.status_code not in {200, 201}:
            raise RuntimeError(f"Alta Auth local rechazada con HTTP {response.status_code}.")
        auth_result = response.json()
        self.owner_id = str((auth_result.get("user") or {}).get("id", ""))
        if not self.owner_id or not auth_result.get("access_token"):
            raise RuntimeError("Auth local no devolvió una identidad confirmada con sesión.")

        sql = f"""
        CREATE ROLE {self.login} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS
            PASSWORD '{self.database_password}';
        GRANT arex_agent_runtime TO {self.login};
        INSERT INTO public.perfiles (usuario_id, nombre_completo, email)
        VALUES ('{self.owner_id}'::uuid, 'AREX Fase 4.1 Synthetic', '{self.email}')
        ON CONFLICT (usuario_id) DO NOTHING;
        INSERT INTO public.empresa_usuarios (empresa_id, usuario_id, rol_id, activo)
        SELECT '{MAIN_COMPANY_ID}'::uuid, '{self.owner_id}'::uuid, id, true
        FROM public.roles WHERE codigo='admin_empresa'
        ON CONFLICT (empresa_id, usuario_id) DO UPDATE
        SET rol_id=excluded.rol_id, activo=true, updated_at=now();
        INSERT INTO public.empresa_usuarios (empresa_id, usuario_id, rol_id, activo)
        SELECT '{OTHER_COMPANY_ID}'::uuid, '{self.owner_id}'::uuid, id, true
        FROM public.roles WHERE codigo='analista'
        ON CONFLICT (empresa_id, usuario_id) DO UPDATE
        SET rol_id=excluded.rol_id, activo=true, updated_at=now();
        SELECT 'IDENTITY_OK' WHERE EXISTS (
            SELECT 1 FROM auth.users u JOIN public.perfiles p ON p.usuario_id=u.id
            WHERE u.id='{self.owner_id}'::uuid AND u.email_confirmed_at IS NOT NULL
              AND p.rol_global_id IS NULL
              AND NOT COALESCE((to_jsonb(u)->>'is_super_admin')::boolean, false)
        );
        SELECT 'MEMBERSHIPS_OK' WHERE
            (SELECT count(*) FROM public.empresa_usuarios eu JOIN public.roles r ON r.id=eu.rol_id
             WHERE eu.usuario_id='{self.owner_id}'::uuid AND eu.activo
               AND ((eu.empresa_id='{MAIN_COMPANY_ID}'::uuid AND r.codigo='admin_empresa')
                 OR (eu.empresa_id='{OTHER_COMPANY_ID}'::uuid AND r.codigo='analista'))) = 2;
        SELECT 'LOGIN_OK' WHERE EXISTS (
            SELECT 1 FROM pg_roles r WHERE r.rolname='{self.login}' AND r.rolcanlogin
              AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreatedb AND NOT r.rolcreaterole
              AND pg_has_role(r.rolname, 'arex_agent_runtime', 'MEMBER')
        );
        """
        checks = self._psql(sql).splitlines()
        if not {"IDENTITY_OK", "MEMBERSHIPS_OK", "LOGIN_OK"}.issubset(checks):
            raise RuntimeError("La cuenta o el login temporal no cumplen los permisos locales esperados.")
        self.dsn = f"postgresql://{self.login}:{self.database_password}@127.0.0.1:54322/postgres?sslmode=disable"
        os.environ.update({
            "AREX_AGENT_DATABASE_URL": self.dsn,
            "AREX_AGENT_REQUIRE_DATABASE": "1",
            "SUPABASE_URL": SUPABASE_URL,
            "SUPABASE_ANON_KEY": self.anon_key,
            "SUPABASE_REDIRECT_URL": f"{APP_URL}/",
            "AREX_CONSOLIDATION_INTEGRATION_TESTS": "1",
            "AREX_CONSOLIDATION_TEST_DATABASE_URL": self.dsn,
            "AREX_CONSOLIDATION_TEST_OWNER_ID": self.owner_id,
            "AREX_CONSOLIDATION_TEST_COMPANY_ID": MAIN_COMPANY_ID,
            "AREX_CONSOLIDATION_TEST_OTHER_COMPANY_ID": OTHER_COMPANY_ID,
        })

    def _server_environment(self) -> dict[str, str]:
        environment = os.environ.copy()
        environment.update({
            "AREX_AGENT_DATABASE_URL": self.dsn,
            "AREX_AGENT_REQUIRE_DATABASE": "1",
            "SUPABASE_URL": SUPABASE_URL,
            "SUPABASE_ANON_KEY": self.anon_key,
            "SUPABASE_REDIRECT_URL": f"{APP_URL}/",
        })
        for key in ("SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SECRET_KEY", "DATABASE_URL", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
            environment.pop(key, None)
        return environment

    def _run_postgres_integration(self) -> None:
        self._phase = "integración PostgreSQL opt-in local"
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "backend/tests/test_consolidation_postgres_integration.py", "-q"],
            cwd=ROOT, env=self._server_environment(), capture_output=True, text=True, timeout=900, check=False,
        )
        if result.returncode:
            output = (result.stdout + "\n" + result.stderr).strip()
            for secret in (self.database_password, self.dsn, self.anon_key):
                if secret:
                    output = output.replace(secret, "[redacted]")
            raise RuntimeError(f"Integración PostgreSQL opt-in fallida:\n{output[-12000:]}")
        print("Resultado integración PostgreSQL opt-in:")
        print(result.stdout.strip())

    def _start_server(self) -> None:
        if self.server and self.server.poll() is None:
            raise RuntimeError("El servidor temporal ya está ejecutándose.")
        self._phase = "inicio de Uvicorn dedicado"
        creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.server_log_path = ROOT / "backend" / "tests" / f".phase6-uvicorn-{uuid4().hex}.log"
        self.server_log_handle = self.server_log_path.open("w", encoding="utf-8")
        self.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "18011"],
            cwd=ROOT, env=self._server_environment(), stdin=subprocess.DEVNULL,
            stdout=self.server_log_handle, stderr=subprocess.STDOUT, creationflags=creation_flags,
        )
        with httpx.Client(timeout=1) as client:
            for _ in range(120):
                if self.server.poll() is not None:
                    raise RuntimeError(f"Uvicorn local finalizó antes de publicar OpenAPI. {self._server_log_tail()}")
                try:
                    response = client.get(f"{APP_URL}/openapi.json")
                    if response.status_code == 200 and "/api/v1/consolidation/projects/{project_id}/pipelines" in response.json().get("paths", {}):
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
        raise RuntimeError(f"Uvicorn local no respondió a tiempo en 127.0.0.1:18011. {self._server_log_tail()}")

    def _server_log_tail(self) -> str:
        if not self.server_log_path or not self.server_log_path.exists():
            return ""
        try:
            contents = self.server_log_path.read_text(encoding="utf-8", errors="replace")[-8000:]
        except OSError:
            return ""
        for secret in (self.database_password, self.dsn, self.anon_key, self.auth_password):
            if secret:
                contents = contents.replace(secret, "[redacted]")
        return contents

    def _stop_server(self) -> None:
        process = self.server
        self.server = None
        if not process:
            return
        try:
            if process.poll() is None:
                try:
                    if os.name == "nt" and hasattr(signal, "CTRL_BREAK_EVENT"):
                        process.send_signal(signal.CTRL_BREAK_EVENT)
                    else:
                        process.terminate()
                    process.wait(timeout=20)
                except (OSError, subprocess.TimeoutExpired):
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=10)
        finally:
            if self.server_log_handle:
                self.server_log_handle.close()
                self.server_log_handle = None
            if self.server_log_path:
                self.server_log_path.unlink(missing_ok=True)
                self.server_log_path = None

    def _new_api_client(self) -> None:
        if self.client:
            self.client.close()
        self.client = httpx.Client(
            base_url=APP_URL, timeout=30,
            headers={"Authorization": f"Bearer {self.access_token}"},
        )

    def _api(
        self, method: str, path: str, *, company_id: str | None = MAIN_COMPANY_ID,
        expected: tuple[int, ...] = (200,), **kwargs: Any,
    ) -> httpx.Response:
        if not self.client:
            raise RuntimeError("El cliente API local no está inicializado.")
        headers = dict(kwargs.pop("headers", {}))
        if company_id:
            headers["X-AREX-Company"] = company_id
        response = self.client.request(method, path, headers=headers, **kwargs)
        if response.status_code not in expected:
            detail = response.text[:1500]
            if response.status_code >= 500:
                detail += "\n" + self._server_log_tail()
            for secret in (self.database_password, self.dsn, self.anon_key, self.auth_password):
                if secret:
                    detail = detail.replace(secret, "[redacted]")
            raise RuntimeError(f"{method} {path} respondió HTTP {response.status_code}; esperado {expected}. {detail}")
        return response

    def _navigate(self, page: Any, route: str) -> None:
        link = page.locator(f'nav.primary-nav a.nav-link[href="#/{route}"]')
        if link.count() != 1:
            body = page.locator("body").inner_text()[:500]
            raise RuntimeError(
                f"No se encontró el enlace de navegación {route}; "
                f"nav={page.locator('nav.primary-nav').inner_text()[:500]!r}, body={body!r}"
            )
        link.click(timeout=10000)
        page.wait_for_function("route => window.location.hash === '#/' + route", arg=route, timeout=10000)
        if route == "consolidacion-datos":
            try:
                page.locator(".consolidation-project-panel").wait_for(timeout=15000)
            except Exception as exc:
                body = page.locator("body").inner_text()[:1000]
                raise RuntimeError(
                    f"La ruta {route} no montó su panel; url={page.url!r}, body={body!r}, "
                    f"page_errors={self.page_errors}, console_errors={self.console_errors}"
                ) from exc
        elif route == "usuarios":
            page.locator(".company-membership").first.wait_for(timeout=15000)

    def _wait_ui_idle(self, page: Any) -> None:
        page.wait_for_function(
            """() => {
              const module = document.querySelector('.consolidation-module');
              if (!module || module.innerText.includes('Procesando…')) return false;
              return [...module.querySelectorAll('button[type="submit"]')].every(button => !button.disabled);
            }""",
            timeout=30000,
        )

    def _create_project_in_ui(self, page: Any, main_company_name: str) -> None:
        self._navigate(page, "usuarios")
        page.locator(".company-membership").filter(has_text=main_company_name).wait_for()
        row = page.locator(".company-membership").filter(has_text=main_company_name)
        switch = row.get_by_role("button").first
        if switch.inner_text().strip() != "Empresa activa":
            switch.click()
        page.wait_for_function(
            "name => document.querySelector('.workspace-copy')?.innerText.includes('Empresa activa: ' + name)",
            arg=main_company_name, timeout=15000,
        )
        self._navigate(page, "consolidacion-datos")
        page.get_by_role("button", name="Nuevo proyecto", exact=True).click()
        self._wait_ui_idle(page)
        form = page.locator(".consolidation-create-form")
        form.evaluate(
            "(form, values) => { form.elements.namedItem('name').value = values.name; "
            "form.elements.namedItem('description').value = values.description; "
            "form.querySelector('button[type=submit]').click() }",
            {"name": self.project_name, "description": "E2E sintético de certificación Fase 4.1"},
        )
        try:
            page.locator(".consolidation-project-copy strong").filter(has_text=self.project_name).wait_for(timeout=20000)
        except Exception as exc:
            project_list = self._api("GET", "/api/v1/consolidation/projects").json()["projects"]
            project = next((item for item in project_list if item["name"] == self.project_name), None)
            if project:
                self.project_id = project["project_id"]
            body = page.locator(".consolidation-module").inner_text()[:1000]
            raise RuntimeError(
                f"El proyecto no se seleccionó en la UI; existe_en_API={bool(project)}, "
                f"posts={self.api_posts!r}, "
                f"panel={body!r}, api_errors={self.api_errors}, page_errors={self.page_errors}"
            ) from exc
        project_list = self._api("GET", "/api/v1/consolidation/projects").json()["projects"]
        project = next((item for item in project_list if item["name"] == self.project_name), None)
        if not project:
            raise RuntimeError("La UI mostró el proyecto, pero no aparece en el listado autorizado del backend.")
        self.project_id = project["project_id"]

    def _create_sources(self) -> dict[str, str]:
        self._phase = "seis fuentes sintéticas por API autenticada"
        products = _csv_bytes(
            ["SKU", "Producto", "UnitCost", "DecimalCost", "Active", "Family", "FamilyID", "SupplierID"],
            [["000001", "Fijación — Tornillo 🔩", "2.0000", "2.0000", "true", "Ferretería", "F01", "S1"],
             ["000002", "Filtro", "3.0000", "3.0000", "", "Filtración", "F02", "S2"]],
        )
        inventory = _csv_bytes(
            ["SKU", "Period", "SnapshotDate", "Stock"],
            [["000001", "2026-01", "2025-12-01", "4"], ["000001", "2026-02", "2025-12-15", "5"],
             ["000002", "2026-01", "2025-12-14", "3"]],
        )
        sales_rows = []
        for index in range(10_000):
            sku = "000001" if index % 2 == 0 else "000002"
            period = "2026-02" if index % 3 == 0 else "2026-01"
            sale_date = "2024-12-15" if (index // 2) % 2 == 0 else "2025-12-15"
            sales_rows.append([sku, period, "1", "1.00", sale_date])
        sales = _csv_bytes(["SKU", "Period", "Qty", "Amount", "SaleDate"], sales_rows)
        purchases = _csv_bytes(
            ["SKU", "Period", "Qty"],
            [["000001", "2026-01", "2"], ["000001", "2026-01", "3"],
             ["000001", "2026-02", "1"], ["000002", "2026-01", "4"]],
        )
        suppliers = _csv_bytes(["SupplierID", "SupplierName"], [["S1", "Parts 東京"], ["S2", "Suministros"]])
        calendar = _csv_bytes(
            ["Period", "Date", "IsWorkingDay"],
            [["2026-01", "2026-01-01", "true"], ["2026-02", "2026-02-01", "false"]],
        )
        files_by_name = {
            "Productos": products, "Inventario": inventory, "Ventas": sales,
            "Compras": purchases, "Proveedores": suppliers, "Calendario": calendar,
        }
        selections = [
            {"file_index": index, "logical_name": name, "header_row": 1,
             "delimiter": ",", "encoding": "utf-8-sig"}
            for index, name in enumerate(files_by_name)
        ]
        files = [("files", (f"{name}.csv", content, "text/csv")) for name, content in files_by_name.items()]
        added = self._api(
            "POST", f"/api/v1/consolidation/projects/{self.project_id}/sources", expected=(201,),
            files=files, data={"selections": json.dumps(selections, ensure_ascii=False)},
        ).json()["sources"]
        source_ids = {source["logical_name"]: source["source_id"] for source in added}
        if set(source_ids) != set(files_by_name):
            raise RuntimeError("La API no registró las seis fuentes sintéticas esperadas.")
        self._api("POST", f"/api/v1/consolidation/projects/{self.project_id}/save")
        product_preview = self._api(
            "GET", f"/api/v1/consolidation/projects/{self.project_id}/sources/{source_ids['Productos']}/preview"
            "?page=1&page_size=5",
        ).json()
        if product_preview["records"][0]["SKU"] != "000001":
            raise RuntimeError("La ingesta CSV no conservó los ceros iniciales del SKU.")
        return source_ids

    def _configure_model_and_relationship(self, source_ids: dict[str, str]) -> dict[str, Any]:
        self._phase = "relaciones conformadas y layout persistido"
        relationships = []
        for fact_name in ("Inventario", "Ventas", "Compras"):
            relationship = self._api(
                "POST", f"/api/v1/consolidation/projects/{self.project_id}/relationships", expected=(201,),
                json={"source_id": source_ids[fact_name], "source_columns": ["SKU"],
                      "target_id": source_ids["Productos"], "target_columns": ["SKU"], "cardinality": "N:1"},
            ).json()
            self._api(
                "POST", f"/api/v1/consolidation/projects/{self.project_id}/relationships/"
                f"{relationship['relationship_id']}/decision", json={"decision": "confirm"},
            )
            relationships.append(relationship)
        current_model = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/model").json()
        model = {
            "expected_revision": current_model["revision"],
            "tables": [
                {"source_id": source_ids[name], "x": index * 240, "y": 70,
                 "expanded": index != 2, "classification": "fact" if name in {"Inventario", "Ventas", "Compras"} else "dimension"}
                for index, name in enumerate(("Productos", "Inventario", "Ventas", "Compras", "Proveedores", "Calendario"))
            ],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        }
        self._api("PUT", f"/api/v1/consolidation/projects/{self.project_id}/model", json=model)
        return {"relationships": relationships, "model": model}

    def _configure_analytics(self, source_ids: dict[str, str]) -> dict[str, Any]:
        self._phase = "catálogo semántico y consulta multidimensional de Fase 5"
        project_base = f"/api/v1/consolidation/projects/{self.project_id}"
        context = self._api("GET", project_base + "/analytics/catalog").json()
        sources = self._api("GET", project_base + "/sources").json()["sources"]
        classifications = {
            "Productos": "dimension", "Inventario": "fact", "Ventas": "fact",
            "Compras": "fact", "Proveedores": "dimension", "Calendario": "dimension",
        }
        catalog = context["catalog"]
        catalog["tables"] = [
            {"source_id": source["source_id"], "name": source["logical_name"],
             "classification": classifications[source["logical_name"]],
             "grain": "Una fila por producto y período" if source["logical_name"] == "Ventas" else "Fuente sintética de certificación"}
            for source in sources
        ]
        catalog["dimensions"] = [
            {"dimension_id": "phase5-period", "name": "Período de ventas", "source_id": source_ids["Ventas"],
             "column": "Period", "data_type": "string", "description": "Período mensual original", "unit": ""},
            {"dimension_id": "phase5-family", "name": "Familia", "source_id": source_ids["Productos"],
             "column": "Family", "key_column": "FamilyID", "data_type": "string", "description": "Familia con clave estable"},
            {"dimension_id": "phase5-product", "name": "Producto", "source_id": source_ids["Productos"],
             "column": "Producto", "key_column": "SKU", "data_type": "string", "description": "Producto con SKU estable"},
            {"dimension_id": "phase5-sale-date", "name": "Fecha de venta", "source_id": source_ids["Ventas"],
             "column": "SaleDate", "data_type": "date"},
            {"dimension_id": "phase5-inventory-date", "name": "Fecha de snapshot", "source_id": source_ids["Inventario"],
             "column": "SnapshotDate", "data_type": "date"},
        ]
        catalog["hierarchies"] = [{
            "hierarchy_id": "phase5-family-product", "name": "Familia a producto",
            "description": "Navegación por clave de familia y SKU", "levels": ["phase5-family", "phase5-product"],
        }]
        catalog["measures"] = [
            {"measure_id": "phase5-sales-amount", "name": "Importe vendido", "description": "Suma del importe de cada línea",
             "category": "Ventas", "expression": "SUM(Amount)", "source_id": source_ids["Ventas"],
             "result_type": "number", "aggregation_type": "additive", "unit": "USD", "currency": "USD",
             "format": "number", "decimals": 2, "null_policy": "ignore", "active": True},
            {"measure_id": "phase5-sales-units", "name": "Unidades vendidas", "description": "Suma de unidades por línea",
             "category": "Ventas", "expression": "SUM(Qty)", "source_id": source_ids["Ventas"],
             "result_type": "number", "aggregation_type": "additive", "unit": "unidades", "currency": "",
             "format": "number", "decimals": 0, "null_policy": "ignore", "active": True},
            {"measure_id": "phase5-purchase-units", "name": "Unidades compradas", "description": "Suma de unidades de compra",
             "category": "Compras", "expression": "SUM(Qty)", "source_id": source_ids["Compras"],
             "result_type": "number", "aggregation_type": "additive", "unit": "unidades", "currency": "",
             "format": "number", "decimals": 0, "null_policy": "ignore", "active": True},
            {"measure_id": "phase5-closing-stock", "name": "Inventario al cierre", "description": "Último snapshot válido por SKU hasta el corte",
             "category": "Inventario", "expression": "SUM(Stock)", "source_id": source_ids["Inventario"],
             "result_type": "number", "aggregation_type": "semi_additive", "unit": "unidades", "currency": "",
             "format": "number", "decimals": 0, "null_policy": "ignore", "active": True,
             "semi_additive": {"temporal_dimension_id": "phase5-inventory-date", "entity_dimension_ids": ["phase5-product"],
                               "policy": "closing_balance", "snapshot_scope": "until_cutoff",
                               "additive_dimension_ids": ["phase5-family", "phase5-product"],
                               "missing_date_policy": "error", "missing_entity_policy": "error", "carry_forward": False}},
        ]
        catalog["calendar"] = None
        query = {
            "fact_source_id": source_ids["Ventas"], "dimension_ids": ["phase5-period"],
            "measure_ids": ["phase5-sales-amount", "phase5-sales-units"], "filters": [], "sort_by": [],
            "offset": 0, "limit": 100,
        }
        catalog["saved_queries"] = [{"query_id": self.analytics_query_id, "name": "Ventas por período — certificación", "query": query}]
        saved = self._api(
            "PUT", project_base + "/analytics/catalog",
            json={"expected_revision": context["revision"], **catalog},
        ).json()
        if self.analytics_query_id not in {item["query_id"] for item in saved["catalog"]["saved_queries"]}:
            raise RuntimeError("La consulta guardada no quedó en el catálogo persistente.")
        validation = self._api("POST", project_base + "/analytics/validate", json=query).json()
        if validation.get("valid") is not True:
            raise RuntimeError("El plan analítico sintético no se validó.")
        result = self._api("POST", project_base + "/analytics/query", json=query).json()
        if result["total_rows"] != 2 or Decimal(str(result["totals"].get("Importe vendido"))) != Decimal("10000.00"):
            raise RuntimeError(f"El resultado analítico no coincide con los valores esperados: {result.get('totals')!r}.")
        grouped_amounts = {
            record["Período de ventas"]: Decimal(str(record["Importe vendido"])) for record in result["records"]
        }
        if grouped_amounts != {"2026-01": Decimal("6666.00"), "2026-02": Decimal("3334.00")}:
            raise RuntimeError(f"La agregación por período multiplicó o perdió ventas: {grouped_amounts!r}.")

        library = self._api("GET", project_base + "/analytics/indicators").json()
        required_categories = {"Ventas", "Finanzas", "Inventario", "Compras", "Vendedores", "Planificación"}
        if not required_categories.issubset(set(library.get("categories", []))):
            raise RuntimeError("La biblioteca de indicadores no publicó todas las categorías requeridas.")
        if not any(item["id"] == "sales.units" for item in library.get("templates", [])):
            raise RuntimeError("La plantilla de unidades vendidas no está disponible.")
        indicator_query = {
            "fact_source_id": None, "dimension_ids": ["phase5-family"],
            "measure_ids": ["phase5-sales-units"], "filters": [], "sort_by": [], "offset": 0, "limit": 100,
        }
        indicator_config = {
            "expected_revision": saved["revision"], "template_id": "sales.units",
            "mappings": {"value": "phase5-sales-units"}, "name": "Unidades vendidas configuradas",
            "unit": "unidades", "query": indicator_query,
        }
        indicator_preview = self._api(
            "POST", project_base + "/analytics/indicators/preview", json=indicator_config,
        ).json()
        if (not indicator_preview.get("valid")
                or not _numeric_equal(indicator_preview.get("result", {}).get("totals", {}).get("Unidades vendidas configuradas"), 10_000)):
            raise RuntimeError("El preview del indicador no coincide con el cálculo empresarial esperado.")
        configured_indicator = self._api(
            "POST", project_base + "/analytics/indicators",
            json={key: value for key, value in indicator_config.items() if key != "query"}, expected=(201,),
        ).json()
        indicator_measure = configured_indicator["measure"]
        if (indicator_measure.get("system_template_id") != "sales.units"
                or indicator_measure.get("template_inputs") != {"value": "phase5-sales-units"}):
            raise RuntimeError("La medida no conservó la plantilla versionada y su mapeo explícito.")
        saved = configured_indicator
        indicator_result = self._api("POST", project_base + "/analytics/query", json={
            **indicator_query, "measure_ids": [indicator_measure["measure_id"]],
        }).json()
        if not _numeric_equal(indicator_result["totals"].get(indicator_measure["name"]), 10_000):
            raise RuntimeError("La medida creada desde plantilla no calculó el total esperado.")
        self.analytics_additional_cases.append({
            "name": "indicator-template", "query": {**indicator_query, "measure_ids": [indicator_measure["measure_id"]]},
            "result": indicator_result,
        })

        rolling_query = {
            "fact_source_id": source_ids["Ventas"], "dimension_ids": ["phase5-sale-date"],
            "measure_ids": ["phase5-sales-amount"], "filters": [], "sort_by": [], "offset": 0, "limit": 100,
            "rolling_window": {"dimension_id": "phase5-sale-date", "operation": "rolling_sum", "unit": "month",
                               "window_size": 12, "as_of": "2025-12-15", "include_current_period": True,
                               "allow_partial_history": True, "missing_period_policy": "ignore", "null_policy": "ignore"},
        }
        rolling_result = self._api("POST", project_base + "/analytics/query", json=rolling_query).json()
        december = next((row for row in rolling_result["records"] if row["Fecha de venta"] == "2025-12"), None)
        if december is None or not _numeric_equal(december.get("Importe vendido"), 5_000):
            raise RuntimeError("La ventana móvil mensual no preservó el total conocido del último período.")
        self.analytics_additional_cases.append({"name": "rolling-twelve-months", "query": rolling_query, "result": rolling_result})
        rolling_saved = self._api(
            "POST", project_base + "/analytics/saved-queries", expected=(201,),
            json={"expected_revision": saved["revision"], "query_id": self.rolling_saved_query_id,
                  "name": "Rolling 12 meses — certificación", "query": rolling_query},
        ).json()
        if rolling_saved["saved_query"]["query"].get("rolling_window") != rolling_query["rolling_window"]:
            raise RuntimeError("La consulta guardada no conservó la configuración rolling.")
        saved = rolling_saved

        multi_fact_query = {
            "fact_source_id": None, "dimension_ids": ["phase5-family"],
            "measure_ids": ["phase5-sales-units", "phase5-purchase-units"], "filters": [], "sort_by": [], "offset": 0, "limit": 100,
        }
        drill_query = {**multi_fact_query, "measure_ids": ["phase5-sales-units"]}
        drill_request = {
            "expected_revision": saved["revision"], "measure_id": "phase5-sales-units", "query": drill_query,
            "dimension_keys": {"phase5-family": "F01"}, "columns_by_source": {
                source_ids["Ventas"]: ["SKU", "Qty"],
            }, "search": "000001", "sort_by_by_source": {
                source_ids["Ventas"]: [{"field": "SKU", "direction": "asc"}],
            }, "offset": 0, "limit": 2,
        }
        drillthrough = self._api("POST", project_base + "/analytics/drill-through", json=drill_request).json()
        component = next((item for item in drillthrough["components"] if item["source_id"] == source_ids["Ventas"]), None)
        if (component is None or component["total_rows"] != 5_000 or len(component["records"]) != 2
                or any(row["SKU"] != "000001" for row in component["records"])):
            raise RuntimeError("El drill-through no reaplicó filtros, búsqueda y paginación autorizados.")
        self.analytics_drill_snapshot = {"request": drill_request, "result": drillthrough}
        multi_fact = self._api("POST", project_base + "/analytics/query", json=multi_fact_query).json()
        by_family = {record["Familia"]: record for record in multi_fact["records"]}
        if multi_fact["plan"].get("execution_strategy") != "independent_fact_aggregations":
            raise RuntimeError("El plan no agregó los hechos de Ventas y Compras independientemente.")
        if (not _numeric_equal(multi_fact["totals"].get("Unidades vendidas"), 10_000)
                or not _numeric_equal(multi_fact["totals"].get("Unidades compradas"), 10)
                or not _numeric_equal(by_family["Ferretería"].get("Unidades vendidas"), 5_000)
                or not _numeric_equal(by_family["Ferretería"].get("Unidades compradas"), 6)
                or not _numeric_equal(by_family["Filtración"].get("Unidades vendidas"), 5_000)
                or not _numeric_equal(by_family["Filtración"].get("Unidades compradas"), 4)):
            raise RuntimeError(f"Los hechos se multiplicaron o no se filtraron por Familia: {multi_fact.get('totals')!r}; grupos={by_family!r}.")
        self.analytics_additional_cases.append({"name": "multiple-facts", "query": multi_fact_query, "result": multi_fact})

        subtotal_query = {**multi_fact_query, "dimension_ids": ["phase5-family", "phase5-product"], "include_subtotals": True}
        subtotal_result = self._api("POST", project_base + "/analytics/query", json=subtotal_query).json()
        grand_total = next(row for row in subtotal_result["records"] if row["row_type"] == "grand_total")
        if not _numeric_equal(grand_total["Unidades vendidas"], 10_000) or not _numeric_equal(grand_total["Unidades compradas"], 10):
            raise RuntimeError("Los subtotales de varios hechos no se recalcularon desde cada granularidad.")
        self.analytics_additional_cases.append({"name": "subtotals", "query": subtotal_query, "result": subtotal_result})

        temporal_query = {
            "fact_source_id": source_ids["Ventas"], "dimension_ids": ["phase5-family"],
            "measure_ids": ["phase5-sales-amount"], "filters": [], "offset": 0, "limit": 100,
            "time_context": {"dimension_id": "phase5-sale-date", "operation": "mtd", "as_of": "2025-12-15",
                             "comparison": "same_period_last_year", "comparison_mode": "equivalent_to_date"},
        }
        temporal_result = self._api("POST", project_base + "/analytics/query", json=temporal_query).json()
        temporal_groups = {row["Familia"]: row for row in temporal_result["comparison"]["records"]}
        if not _numeric_equal(temporal_result["totals"].get("Importe vendido"), 5_000):
            raise RuntimeError(f"El corte MTD actual no coincide: {temporal_result.get('totals')!r}.")
        if any(not _numeric_equal(temporal_groups[name]["percent_change"]["Importe vendido"], 0) for name in ("Ferretería", "Filtración")):
            raise RuntimeError("La comparación YoY agrupada no conservó la misma población por familia.")
        self.analytics_additional_cases.append({"name": "grouped-yoy", "query": temporal_query, "result": temporal_result})

        inventory_query = {
            "fact_source_id": source_ids["Inventario"], "dimension_ids": ["phase5-family"],
            "measure_ids": ["phase5-closing-stock"], "filters": [], "offset": 0, "limit": 100,
            "time_context": {"dimension_id": "phase5-inventory-date", "operation": "mtd", "as_of": "2025-12-15"},
        }
        inventory_result = self._api("POST", project_base + "/analytics/query", json=inventory_query).json()
        if not _numeric_equal(inventory_result["totals"].get("Inventario al cierre"), 8):
            raise RuntimeError(f"La medida semiaditiva no eligió el último snapshot por SKU: {inventory_result.get('totals')!r}.")
        self.analytics_additional_cases.append({"name": "semi-additive", "query": inventory_query, "result": inventory_result})

        matrix_query = {
            "fact_source_id": source_ids["Ventas"], "dimension_ids": ["phase5-family", "phase5-sale-date"],
            "measure_ids": ["phase5-sales-amount"], "filters": [], "matrix": {"column_dimension_id": "phase5-family", "measure_id": "phase5-sales-amount"},
            "visualization": {"type": "matrix", "dimension_id": "phase5-family", "measure_id": "phase5-sales-amount"},
            "offset": 0, "limit": 1,
        }
        matrix_result = self._api("POST", project_base + "/analytics/query", json=matrix_query).json()
        if not _numeric_equal(matrix_result["matrix"]["grand_total"], 10_000) or matrix_result["matrix"]["total_rows"] != 2 or len(matrix_result["matrix"]["rows"]) != 1:
            raise RuntimeError("La matriz no devolvió totales exactos y paginación independiente.")
        self.analytics_additional_cases.append({"name": "matrix-pagination", "query": matrix_query, "result": matrix_result})

        drill_query = {
            "fact_source_id": source_ids["Ventas"], "dimension_ids": ["phase5-product"], "measure_ids": ["phase5-sales-units"],
            "filters": [], "offset": 0, "limit": 100,
            "drill_context": {"hierarchy_id": "phase5-family-product", "level_index": 1, "path": ["F01"]},
        }
        drill_result = self._api("POST", project_base + "/analytics/query", json=drill_query).json()
        if len(drill_result["records"]) != 1 or drill_result["records"][0]["dimension_keys"]["phase5-product"] != "000001":
            raise RuntimeError("El drill-down no resolvió el producto por clave estable.")
        self.analytics_additional_cases.append({"name": "hierarchy-drill", "query": drill_query, "result": drill_result})

        self.analytics_snapshot = {"query": query, "revision": saved["revision"], "result": result}
        return query

    def _analytics_walkthrough(self, page: Any, source_ids: dict[str, str]) -> None:
        self._phase = "Chromium autenticado: hechos múltiples, visualización y drill"
        page.get_by_role("tab", name="Análisis de Datos", exact=True).click()
        page.locator(".analytics-explorer-controls").wait_for(timeout=15000)
        page.locator('select[name="analytics-fact"]').select_option(source_ids["Ventas"])
        page.locator('input[type="checkbox"][value="phase5-sales-amount"]').check()
        page.locator('input[type="checkbox"][value="phase5-sales-units"]').check()
        page.locator('input[type="checkbox"][value="phase5-period"]').check()
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        page.locator(".analytics-query-result").get_by_text("2 grupos", exact=False).wait_for(timeout=20000)
        result_table = page.locator(".analytics-result-table table")
        result_table.wait_for(timeout=10000)
        if "2026-01" not in result_table.inner_text() or "2026-02" not in result_table.inner_text():
            raise RuntimeError("Chromium no mostró ambos períodos en la consulta analítica.")
        page.get_by_role("button", name="Consultas guardadas", exact=True).click()
        page.get_by_text("Ventas por período — certificación", exact=True).wait_for(timeout=10000)
        rolling_saved_card = page.locator(".analytics-saved-query").filter(has_text="Rolling 12 meses — certificación").first
        rolling_saved_card.get_by_role("button", name="Ejecutar", exact=True).click()
        page.locator(".analytics-result-table table").get_by_text("2025-12", exact=False).wait_for(timeout=20000)

        page.get_by_role("button", name="Explorador", exact=True).click()
        page.locator('select[name="analytics-fact"]').select_option("__all_facts__")
        page.locator('input[type="checkbox"][value="phase5-sales-units"]').check()
        page.locator('input[type="checkbox"][value="phase5-purchase-units"]').check()
        page.locator('input[type="checkbox"][value="phase5-family"]').check()
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        multi_table = page.locator(".analytics-result-table table")
        multi_table.get_by_text("Ferretería", exact=False).wait_for(timeout=20000)
        if "Filtración" not in multi_table.inner_text() or "5000" not in multi_table.inner_text():
            raise RuntimeError("Chromium no mostró las agregaciones conformadas Ventas/Compras esperadas.")

        page.locator('select[name="analytics-visualization-type"]').select_option("grouped_bar")
        page.locator('select[name="analytics-visualization-dimension"]').select_option("phase5-family")
        page.locator('select[name="analytics-visualization-measure"]').select_option("phase5-sales-units")
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        page.locator(".analytics-chart svg").wait_for(timeout=15000)

        page.locator('select[name="analytics-visualization-type"]').select_option("matrix")
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        page.locator(".analytics-matrix-view table").wait_for(timeout=15000)

        page.locator('select[name="analytics-hierarchy"]').select_option("phase5-family-product")
        page.get_by_role("button", name="Iniciar en el nivel superior", exact=True).click()
        page.locator(".analytics-drill-actions button").first.wait_for(timeout=15000)
        page.get_by_role("button", name="Bajar desde Ferretería", exact=True).click()
        drill_table = page.locator(".analytics-result-table table")
        drill_table.get_by_text("000001", exact=False).wait_for(timeout=15000)
        page.get_by_role("button", name="Subir nivel", exact=True).click()
        page.locator(".analytics-result-table table").get_by_text("Ferretería", exact=False).wait_for(timeout=15000)

        page.get_by_role("button", name="Explorador", exact=True).click()
        page.locator('select[name="analytics-fact"]').select_option(source_ids["Ventas"])
        page.locator('input[type="checkbox"][value="phase5-sales-amount"]').check()
        page.locator('input[type="checkbox"][value="phase5-sale-date"]').check()
        page.locator('select[name="analytics-visualization-type"]').select_option("table")
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        page.get_by_role("button", name="Inteligencia temporal", exact=True).click()
        page.locator('select[name="rolling_dimension"]').select_option("phase5-sale-date")
        page.locator('select[name="rolling_operation"]').select_option("rolling_sum")
        page.locator('select[name="rolling_unit"]').select_option("month")
        page.locator('input[name="rolling_size"]').fill("12")
        page.locator('input[name="rolling_cutoff"]').fill("2025-12-15")
        page.get_by_role("button", name="Ejecutar ventana móvil", exact=True).click()
        try:
            page.locator(".analytics-query-result").wait_for(timeout=10000)
            page.locator(".analytics-result-table table").get_by_text("2025-12", exact=False).wait_for(timeout=20000)
        except Exception as exc:
            try:
                output = page.locator("body").inner_text(timeout=3000)[:4000]
            except Exception:
                output = "<no se pudo leer el documento>"
            raise RuntimeError(f"El rolling no mostró 2025-12; API={self.api_errors[-8:]!r}; panel={output!r}") from exc

        page.get_by_role("button", name="Biblioteca de Indicadores", exact=True).click()
        page.locator('input[name="indicator-search"]').fill("Ventas brutas")
        indicator_card = page.locator(".analytics-indicator-card").filter(has_text="Ventas brutas").first
        indicator_card.get_by_role("button", name="Configurar indicador", exact=True).click()
        indicator_card.locator('select[name="indicator-map-sales.gross-value"]').select_option("phase5-sales-amount")
        indicator_card.locator('input[name="indicator-name"]').fill("Ventas brutas plantilla E2E")
        indicator_card.locator('input[name="indicator-currency-sales.gross"]').fill("USD")
        indicator_card.locator('input[name="indicator-unit-sales.gross"]').fill("USD")
        indicator_card.get_by_role("button", name="Previsualizar indicador", exact=True).click()
        indicator_card.get_by_text("Preview validado", exact=False).wait_for(timeout=20000)
        indicator_card.get_by_role("button", name="Guardar como medida", exact=True).click()
        page.get_by_role("button", name="Validar y ejecutar", exact=True).click()
        page.locator(".analytics-result-table table").get_by_text("5000", exact=False).first.wait_for(timeout=20000)
        page.locator(".analytics-drill-actions button").first.click()
        try:
            page.locator(".analytics-drillthrough-panel").wait_for(timeout=10000)
        except Exception as exc:
            try:
                output = page.locator("body").inner_text(timeout=3000)[:4000]
            except Exception:
                output = "<no se pudo leer el documento>"
            raise RuntimeError(f"El drill-through UI no abrió el detalle; API={self.api_errors[-8:]!r}; panel={output!r}") from exc
        page.locator(".analytics-drillthrough-panel").get_by_text("Ventas brutas plantilla E2E", exact=False).wait_for(timeout=20000)

    def _configure_mdm(self, source_ids: dict[str, str]) -> dict[str, Any]:
        self._phase = "Fase 6 MDM: dominio, diccionario, revisión y Golden Record"
        project_base = f"/api/v1/consolidation/projects/{self.project_id}"
        original_products = self._api(
            "GET", f"{project_base}/sources/{source_ids['Productos']}/preview?page=1&page_size=10",
        ).json()
        original_suppliers = self._api(
            "GET", f"{project_base}/sources/{source_ids['Proveedores']}/preview?page=1&page_size=10",
        ).json()
        domain = self._api("POST", project_base + "/mdm/domains", expected=(201,), json={
            "expected_revision": 0,
            "domain_id": str(uuid4()),
            "name": "Proveedores maestros E2E",
            "domain_type": "suppliers",
            "description": "Dominio sintético con registros de Productos y Proveedores.",
            "attributes": [
                {"attribute_id": "supplier_code", "name": "Código de proveedor", "data_type": "reference",
                 "required": True, "business_key": True, "weight": 2, "comparison": "normalized",
                 "threshold": 1, "blocking": True, "block_if_different": True,
                 "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
                 "survivorship": "source_priority"},
                {"attribute_id": "supplier_name", "name": "Nombre comercial", "data_type": "text",
                 "required": True, "business_key": False, "weight": 1, "comparison": "normalized",
                 "threshold": 0.8, "blocking": False, "block_if_different": False,
                 "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
                 "survivorship": "source_priority"},
            ],
            "source_mappings": [
                {"source_id": source_ids["Productos"], "priority": 20, "record_key_columns": ["SKU"],
                 "attributes": {"supplier_code": "SupplierID"}},
                {"source_id": source_ids["Proveedores"], "priority": 10, "record_key_columns": ["SupplierID"],
                 "attributes": {"supplier_code": "SupplierID", "supplier_name": "SupplierName"}},
            ],
            "match_threshold": 0.9, "review_threshold": 0.55, "max_candidates": 100,
        }).json()
        domain_id = domain["domain_id"]
        dictionary = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/dictionary", expected=(201,), json={
                "expected_revision": 0, "attribute_id": "supplier_name", "original_value": "Parts 東京",
                "normalized_value": "Parts International", "equivalence_type": "alias",
                "evidence": "Nombre canónico sintético para la certificación.",
            },
        ).json()
        temporary_dictionary_entry = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/dictionary", expected=(201,), json={
                "expected_revision": 0, "attribute_id": "supplier_name", "original_value": "Unused alias",
                "normalized_value": "Unused canonical", "equivalence_type": "alias",
                "evidence": "Entrada temporal para verificar reversión.",
            },
        ).json()
        deactivated_entry = self._api(
            "DELETE", f"{project_base}/mdm/domains/{domain_id}/dictionary/{temporary_dictionary_entry['entry_id']}",
            json={"expected_revision": temporary_dictionary_entry["domain_revision"]},
        ).json()
        domain_revision = deactivated_entry["domain_revision"]
        if domain_revision != 4 or deactivated_entry["status"] != "inactive":
            raise RuntimeError("La desactivación del diccionario no avanzó de forma auditada la revisión del dominio.")
        run = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs", expected=(202,),
            json={"expected_revision": domain_revision},
        ).json()
        observed_stages = {run.get("stage")}
        deadline = time.monotonic() + 120
        while run.get("status") in {"pending", "running", "cancellation_requested"}:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"El run MDM no terminó en 120 s; etapa={run.get('stage')} estado={run.get('status')}.")
            time.sleep(0.1)
            run = self._api(
                "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{run['run_id']}",
            ).json()
            observed_stages.add(run.get("stage"))
        if run.get("status") != "completed":
            raise RuntimeError(f"El run MDM terminó con estado {run.get('status')}: {run.get('error')}.")
        candidates_response = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{run['run_id']}/candidates?offset=0&limit=100",
        ).json()
        candidates = candidates_response["candidates"]
        if len(candidates) != 2 or run["metrics"]["scores_are_probabilities"]:
            raise RuntimeError("El análisis MDM no generó los dos candidatos sintéticos esperados o describió puntuaciones como probabilidades.")
        duplicate = next((item for item in candidates
                          if item["score"] >= 0.9 and not item["contradictions"]
                          and any(record.get("attributes", {}).get("supplier_name") == "Parts 東京"
                                  for record in (item["left"], item["right"]))), None)
        if not duplicate:
            raise RuntimeError("No se encontró el candidato de identidad sintético esperado.")
        self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs/{run['run_id']}/candidates/{duplicate['candidate_id']}/decision",
            json={"expected_revision": domain_revision, "decision": "duplicate",
                  "reason": "Mismos códigos de proveedor en fuentes autorizadas.", "conditions": {}},
        )
        second = next(item for item in candidates if item["candidate_id"] != duplicate["candidate_id"])
        relation_decision = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs/{run['run_id']}/candidates/{second['candidate_id']}/decision",
            json={"expected_revision": domain_revision, "decision": "alias",
                  "reason": "Relación sintética para comprobar reversión.", "conditions": {"source": "certification"}},
        ).json()
        relations = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/relations?offset=0&limit=20").json()
        if relations["total"] != 1:
            raise RuntimeError("La relación de alias no quedó persistida.")
        relation_id = relations["relations"][0]["relation_id"]
        self._api(
            "DELETE", f"{project_base}/mdm/domains/{domain_id}/relations/{relation_id}",
            json={"expected_revision": domain_revision},
        )
        if self._api("GET", f"{project_base}/mdm/domains/{domain_id}/relations?offset=0&limit=20").json()["total"] != 0:
            raise RuntimeError("La relación revertida continúa activa.")
        golden = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/golden-records?offset=0&limit=20").json()
        if golden["total"] != 1:
            raise RuntimeError("La confirmación humana no creó exactamente un Golden Record.")
        master = golden["records"][0]
        if (master["member_count"] != 2 or master["attributes"]["supplier_name"]["value"] != "Parts International"
                or master["attributes"]["supplier_name"]["provenance"]["strategy"] != "dictionary"):
            raise RuntimeError("El Golden Record perdió miembros, canonicalización o procedencia de diccionario.")
        members = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/golden-records/{master['master_id']}/members?offset=0&limit=20",
        ).json()
        if members["total"] != 2:
            raise RuntimeError("La trazabilidad a registros originales no recuperó ambos miembros.")
        published = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/publish",
            json={"expected_revision": domain_revision},
        ).json()
        published_source_id = published["publication"]["source_id"]
        master_preview = self._api(
            "GET", f"{project_base}/sources/{published_source_id}/preview?page=1&page_size=10",
        ).json()
        if master_preview["rows"] != 1 or master_preview["records"][0]["supplier_name"] != "Parts International":
            raise RuntimeError("La fuente maestra publicada no contiene el Golden Record confirmado.")
        if self._api(
            "GET", f"{project_base}/mdm/domains", company_id=OTHER_COMPANY_ID, expected=(403, 404),
        ).status_code not in {403, 404}:
            raise RuntimeError("La segunda empresa pudo consultar dominios MDM ajenos.")
        if self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/golden-records", company_id=OTHER_COMPANY_ID,
            expected=(403, 404),
        ).status_code not in {403, 404}:
            raise RuntimeError("La segunda empresa pudo consultar Golden Records ajenos.")
        if (self._api("GET", f"{project_base}/sources/{source_ids['Productos']}/preview?page=1&page_size=10").json() != original_products
                or self._api("GET", f"{project_base}/sources/{source_ids['Proveedores']}/preview?page=1&page_size=10").json() != original_suppliers):
            raise RuntimeError("La resolución MDM modificó fuentes originales.")
        incremental = self._verify_mdm_incremental_reconciliation(project_base)
        self.mdm_snapshot = {
            "domain_id": domain_id, "domain_revision": domain_revision, "run_id": run["run_id"],
            "candidate_ids": [item["candidate_id"] for item in candidates], "master_id": master["master_id"],
            "member_count": members["total"], "dictionary_entry_id": dictionary["entry_id"],
            "deactivated_dictionary_entry_id": temporary_dictionary_entry["entry_id"],
            "observed_execution_stages": sorted(stage for stage in observed_stages if stage),
            "published_source_id": published_source_id, "publication": published["publication"],
            "preview": master_preview, "original_products": original_products, "original_suppliers": original_suppliers,
            "alias_relation_id": relation_id, "reverted_decision": relation_decision,
            "incremental_reconciliation": incremental,
        }
        return self.mdm_snapshot

    def _wait_for_mdm_run(self, project_base: str, domain_id: str, revision: int,
                          submitted_run: dict[str, Any] | None = None) -> tuple[dict[str, Any], set[str]]:
        run = submitted_run or self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs", expected=(202,),
            json={"expected_revision": revision},
        ).json()
        observed_stages = {run.get("stage")}
        deadline = time.monotonic() + 120
        while run.get("status") in {"pending", "running", "cancellation_requested"}:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"El run MDM no terminó en 120 s; etapa={run.get('stage')} estado={run.get('status')}.")
            time.sleep(0.1)
            run = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/runs/{run['run_id']}").json()
            observed_stages.add(run.get("stage"))
        if run.get("status") != "completed":
            raise RuntimeError(f"El run MDM terminó con estado {run.get('status')}: {run.get('error')}.")
        return run, {stage for stage in observed_stages if stage}

    def _verify_mdm_incremental_reconciliation(self, project_base: str) -> dict[str, Any]:
        self._phase = "Fase 6.1 MDM: fingerprints estables, bajas y nuevas fuentes"

        def add_source(logical_name: str, rows: list[list[str]]) -> str:
            content = _csv_bytes(["RecordID", "Code", "Label"], rows)
            response = self._api(
                "POST", f"{project_base}/sources", expected=(201,),
                files=[("files", (f"{logical_name}.csv", content, "text/csv"))],
                data={"selections": json.dumps([{
                    "file_index": 0, "logical_name": logical_name,
                    "header_row": 1, "delimiter": ",", "encoding": "utf-8-sig",
                }])},
            ).json()["sources"]
            return response[0]["source_id"]

        source_a = add_source("MDM incremental fuente A", [["A1", "P-001", "Filtro Alpha"], ["A2", "P-002", "Bomba Beta"]])
        source_b = add_source("MDM incremental fuente B", [["B1", "P-001", "Filtro Alpha"], ["B2", "P-003", "Pastilla Gamma"]])
        attributes = [
            {"attribute_id": "code", "name": "Código", "data_type": "reference", "required": True,
             "business_key": True, "weight": 2, "comparison": "normalized", "threshold": 1,
             "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
             "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
             "survivorship": "source_priority"},
            {"attribute_id": "label", "name": "Descripción", "data_type": "text", "required": True,
             "business_key": False, "weight": 1, "comparison": "text_similarity", "threshold": 0.6,
             "blocking": True, "blocking_strategies": ["tokens"], "block_if_different": False,
             "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
             "survivorship": "most_complete"},
        ]

        def mapping(source_id: str) -> dict[str, Any]:
            return {"source_id": source_id, "priority": 10, "record_key_columns": ["RecordID"],
                    "attributes": {"code": "Code", "label": "Label"}}

        definition = {
            "expected_revision": 0, "domain_id": str(uuid4()), "name": "MDM incremental aislado",
            "domain_type": "products", "description": "Dominio sintético sin dependencias de los otros módulos.",
            "attributes": attributes, "source_mappings": [mapping(source_a), mapping(source_b)],
            "match_threshold": 0.9, "review_threshold": 0.5, "max_candidates": 100,
            "max_block_size": 50, "max_comparisons": 1_000,
        }
        domain = self._api("POST", f"{project_base}/mdm/domains", expected=(201,), json=definition).json()
        domain_id, revision = domain["domain_id"], domain["revision"]
        first_run, _ = self._wait_for_mdm_run(project_base, domain_id, revision)
        first_candidates = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{first_run['run_id']}/candidates?offset=0&limit=20",
        ).json()["candidates"]
        if first_run["metrics"].get("records_added") != 4 or first_run["metrics"].get("records_unchanged") != 0:
            raise RuntimeError("El primer snapshot MDM no clasificó correctamente los cuatro registros nuevos.")
        duplicate = next((item for item in first_candidates if item["left"]["attributes"]["code"] == "P-001"
                          and item["right"]["attributes"]["code"] == "P-001"), None)
        if not duplicate:
            raise RuntimeError("El conjunto de datos incremental no produjo el duplicado etiquetado P-001.")
        filtered_candidates = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{first_run['run_id']}/candidates"
            f"?offset=0&limit=20&status=pending&source_id={source_a}&strategy=exact"
            "&has_contradiction=false&min_score=0&max_score=1",
        ).json()
        if not any(item["candidate_id"] == duplicate["candidate_id"] for item in filtered_candidates["candidates"]):
            raise RuntimeError("Los filtros SQL tipados de la bandeja MDM no devolvieron el candidato autorizado.")
        self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs/{first_run['run_id']}/candidates/{duplicate['candidate_id']}/decision",
            json={"expected_revision": revision, "decision": "duplicate",
                  "reason": "Misma referencia sintética en dos fuentes.", "conditions": {}},
        )
        reuse_submitted = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/runs", expected=(202,),
            json={"expected_revision": revision},
        ).json()
        reused_run, _ = self._wait_for_mdm_run(project_base, domain_id, revision, reuse_submitted)
        reused_candidates = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{reused_run['run_id']}/candidates?offset=0&limit=20",
        ).json()["candidates"]
        preserved_decision = next((item for item in reused_candidates
                                   if item["decision"] and item["decision"].get("decision") == "duplicate"), None)
        if (reused_run["metrics"].get("candidate_refresh") != "incremental_candidate_reuse"
                or reused_run["metrics"].get("candidates_reused") != len(first_candidates)
                or not preserved_decision
                or reused_run["metrics"].get("records_unchanged") != 4):
            raise RuntimeError("El run sin cambios no reutilizó candidatos y decisiones humanas del snapshot compatible.")
        cancel_run_id = str(uuid4())
        self.modules["mdm_storage"].create_pending_run(
            self.project_id, domain_id, cancel_run_id, self.owner_id, MAIN_COMPANY_ID, self.owner_id,
            revision, self.modules["mdm_service"].ALGORITHM_VERSION,
            self.modules["mdm_jobs"].mdm_jobs.instance_id,
        )
        self.modules["mdm_storage"].request_run_cancellation(
            self.project_id, domain_id, cancel_run_id, self.owner_id, MAIN_COMPANY_ID,
            self.owner_id, "certificación de ausencia de resultados parciales",
        )
        self.modules["mdm_storage"].finish_run_cancelled(
            self.project_id, domain_id, cancel_run_id, self.owner_id, MAIN_COMPANY_ID,
            self.owner_id, "certificación de cancelación cooperativa",
            {"stage": "cancelled", "cancel_reason": "certificación local"},
        )
        cancelled_run = self.modules["mdm_storage"].get_run(
            self.project_id, domain_id, cancel_run_id, self.owner_id, MAIN_COMPANY_ID,
        )
        with self.modules["postgres_storage"].transaction(self.owner_id, MAIN_COMPANY_ID) as (db, _):
            cancelled_candidates = db.execute(
                "select count(*) from arex_agent.mdm_candidates where project_id=%s and domain_id=%s and run_id=%s",
                (self.project_id, domain_id, cancel_run_id),
            ).fetchone()[0]
        if cancelled_run["status"] != "cancelled" or cancelled_candidates != 0:
            raise RuntimeError("La cancelación MDM no conservó un run sin candidatos parciales.")
        master_before = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/golden-records?offset=0&limit=20").json()
        if master_before["total"] != 1:
            raise RuntimeError("La decisión humana incremental no creó un Golden Record.")
        master_id = master_before["records"][0]["master_id"]
        published = self._api(
            "POST", f"{project_base}/mdm/domains/{domain_id}/publish",
            json={"expected_revision": revision, "logical_name": "Maestro MDM incremental"},
        ).json()

        self._api("DELETE", f"{project_base}/sources/{source_b}", expected=(204,))
        update = {key: value for key, value in definition.items() if key not in {"expected_revision", "domain_id"}}
        update["expected_revision"] = revision
        update["source_mappings"] = [mapping(source_a)]
        domain = self._api("PUT", f"{project_base}/mdm/domains/{domain_id}", json=update).json()
        revision = domain["revision"]
        deleted_run, _ = self._wait_for_mdm_run(project_base, domain_id, revision)
        conflicted = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/golden-records?offset=0&limit=20").json()
        stale_publication = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/publication").json()["publication"]
        if (deleted_run["metrics"].get("records_deleted") != 2
                or deleted_run["metrics"].get("records_unchanged") != 2
                or deleted_run["metrics"].get("decisions_for_removed_sources_recorded_in_audit", 0) < 1
                or conflicted["records"][0]["master_id"] != master_id
                or conflicted["records"][0]["status"] != "conflict"
                or stale_publication["source_id"] != published["publication"]["source_id"]
                or stale_publication["is_current"]):
            raise RuntimeError(
                "La baja de una fuente no conservó la identidad ni marcó conflicto para revisión: "
                f"metrics={deleted_run['metrics']}; master_id={conflicted['records'][0]['master_id'] if conflicted['records'] else None}; "
                f"status={conflicted['records'][0]['status'] if conflicted['records'] else None}; publication={stale_publication}."
            )

        source_c = add_source("MDM incremental fuente C", [["C1", "P-001", "Filtro Alpha"], ["C2", "P-004", "Bujía Delta"]])
        update["expected_revision"] = revision
        update["source_mappings"] = [mapping(source_a), mapping(source_c)]
        domain = self._api("PUT", f"{project_base}/mdm/domains/{domain_id}", json=update).json()
        revision = domain["revision"]
        added_run, _ = self._wait_for_mdm_run(project_base, domain_id, revision)
        after_add = self._api("GET", f"{project_base}/mdm/domains/{domain_id}/golden-records?offset=0&limit=20").json()
        new_candidates = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/runs/{added_run['run_id']}/candidates?offset=0&limit=20",
        ).json()
        existing_members = self._api(
            "GET", f"{project_base}/mdm/domains/{domain_id}/golden-records/{master_id}/members?offset=0&limit=20",
        ).json()
        if (added_run["metrics"].get("records_added") != 2
                or added_run["metrics"].get("records_unchanged") != 2
                or after_add["records"][0]["member_count"] != 2
                or new_candidates["total"] != 1
                or any(member["source_id"] == source_c for member in existing_members["members"])
                or added_run["metrics"].get("candidate_refresh") != "full_domain_rebuild"):
            raise RuntimeError("La fuente nueva se fusionó automáticamente o el reconciliador incremental no fue consistente.")
        return {
            "domain_id": domain_id, "first_run_id": first_run["run_id"],
            "deletion_run_id": deleted_run["run_id"], "addition_run_id": added_run["run_id"],
            "first_metrics": first_run["metrics"], "deletion_metrics": deleted_run["metrics"],
            "reuse_run_id": reused_run["run_id"], "reuse_metrics": reused_run["metrics"],
            "addition_metrics": added_run["metrics"], "golden_record_id": master_id,
            "cancelled_run_id": cancel_run_id, "cancelled_run_status": cancelled_run["status"],
            "cancelled_run_candidate_rows": cancelled_candidates,
            "published_source_id": published["publication"]["source_id"],
            "source_a_id": source_a, "removed_source_b_id": source_b, "source_c_id": source_c,
            "source_count_after": len(self._api("GET", f"{project_base}/sources").json()["sources"]),
            "golden_status_after_deletion": conflicted["records"][0]["status"],
            "golden_member_count_after_new_source": existing_members["total"],
            "new_source_auto_merged": False,
        }

    def _mdm_walkthrough(self, page: Any) -> None:
        self._phase = "Chromium autenticado: Datos Maestros"
        page.get_by_role("tab", name="Datos Maestros", exact=True).click()
        page.locator(".consolidation-mdm").wait_for(timeout=20000)
        page.get_by_role("tab", name="Registros maestros", exact=True).click()
        master_id = self.mdm_snapshot["master_id"]
        row = page.locator(".mdm-table tbody tr").filter(has_text=master_id)
        row.click(timeout=10000)
        page.get_by_text("Parts International", exact=False).wait_for(timeout=10000)
        page.get_by_role("tab", name="Coincidencias", exact=True).click()
        page.get_by_role("button", name="Posponer", exact=True).first.wait_for(timeout=10000)
        page.get_by_role("tab", name="Alias y equivalencias", exact=True).click()
        page.get_by_role("cell", name="Parts International", exact=True).wait_for(timeout=10000)
        page.get_by_role("tab", name="Auditoría", exact=True).click()
        page.get_by_role("cell", name="candidate_decided", exact=True).first.wait_for(timeout=10000)

    def _create_pipeline(self, name: str, source_ids: list[str], operations: list[dict[str, Any]]) -> str:
        configuration = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        body = {
            "expected_revision": configuration["revision"], "name": name,
            "source_ids": source_ids, "depends_on": [], "operations": operations,
        }
        result = self._api(
            "POST", f"/api/v1/consolidation/projects/{self.project_id}/pipelines", expected=(201,), json=body,
        ).json()
        return result["pipeline"]["pipeline_id"]

    def _run_pipeline(self, pipeline_id: str) -> dict[str, Any]:
        configuration = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        pipeline_name = next(
            (item["name"] for item in configuration["pipelines"] if item["pipeline_id"] == pipeline_id),
            pipeline_id,
        )
        submitted = self._api(
            "POST", f"/api/v1/consolidation/projects/{self.project_id}/pipelines/{pipeline_id}/execute",
            expected=(202,),
        ).json()
        self.execution_ids.append(submitted["execution_id"])
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            current = self._api(
                "GET", f"/api/v1/consolidation/projects/{self.project_id}/executions/{submitted['execution_id']}"
            ).json()
            if current["status"] in {"completed", "failed", "cancelled"}:
                if current["status"] != "completed":
                    error = current.get("error") or {}
                    raise RuntimeError(
                        f"Pipeline {pipeline_name} terminó como {current['status']}; "
                        f"paso={current.get('current_step') or 'no indicado'}: "
                        f"{error.get('code', 'sin_código')}: {str(error.get('message', 'sin detalle'))[:400]}"
                    )
                return current
            time.sleep(0.1)
        raise RuntimeError(f"La ejecución {pipeline_id} excedió el timeout E2E local.")

    def _create_pipeline_graph(self, source_ids: dict[str, str]) -> dict[str, str]:
        self._phase = "pipeline DAG, vista previa y resultados esperados"
        roots = {
            "products": self._create_pipeline("Productos tipados", [source_ids["Productos"]], [
                _step("Costo numérico", "cast_column", {"column": "UnitCost", "target_type": "number"}),
                _step("Activo booleano", "cast_column", {"column": "Active", "target_type": "boolean"}),
            ]),
            "inventory": self._create_pipeline("Inventario tipado", [source_ids["Inventario"]], [
                _step("Stock entero", "cast_column", {"column": "Stock", "target_type": "integer"}),
            ]),
            "sales": self._create_pipeline("Ventas agregadas", [source_ids["Ventas"]], [
                _step("Normalizar SKU", "trim", {"column": "SKU"}),
                _step("Cantidad entera", "cast_column", {"column": "Qty", "target_type": "integer"}),
                _step("Importe numérico", "cast_column", {"column": "Amount", "target_type": "number"}),
                _step("Agrupar ventas", "group_by", {"columns": ["SKU", "Period"], "aggregations": [
                    {"column": "Qty", "function": "sum", "name": "SoldQty"},
                    {"column": "Amount", "function": "sum", "name": "SalesAmount"},
                ]}),
            ]),
            "purchases": self._create_pipeline("Compras agregadas", [source_ids["Compras"]], [
                _step("Cantidad entera", "cast_column", {"column": "Qty", "target_type": "integer"}),
                _step("Agrupar compras", "group_by", {"columns": ["SKU", "Period"], "aggregations": [
                    {"column": "Qty", "function": "sum", "name": "BoughtQty"},
                ]}),
            ]),
            "calendar": self._create_pipeline("Calendario tipado", [source_ids["Calendario"]], [
                _step("Fecha", "cast_column", {"column": "Date", "target_type": "date"}),
                _step("Día hábil", "cast_column", {"column": "IsWorkingDay", "target_type": "boolean"}),
            ]),
        }
        outputs = {key: self._run_pipeline(identifier)["result_source_id"] for key, identifier in roots.items()}
        target_operations = [
            _step("Unir productos", "join", {"right_source_id": outputs["products"],
                "left_columns": ["SKU"], "right_columns": ["SKU"], "how": "left",
                "columns": ["Producto", "UnitCost", "DecimalCost", "Active", "Family", "SupplierID"]}),
            _step("Unir ventas", "join", {"right_source_id": outputs["sales"],
                "left_columns": ["SKU", "Period"], "right_columns": ["SKU", "Period"], "how": "left",
                "columns": ["SoldQty", "SalesAmount"]}),
            _step("Unir compras", "join", {"right_source_id": outputs["purchases"],
                "left_columns": ["SKU", "Period"], "right_columns": ["SKU", "Period"], "how": "left",
                "columns": ["BoughtQty"]}),
            _step("Unir proveedores", "join", {"right_source_id": source_ids["Proveedores"],
                "left_columns": ["SupplierID"], "right_columns": ["SupplierID"], "how": "left",
                "columns": ["SupplierName"]}),
            _step("Unir calendario", "join", {"right_source_id": outputs["calendar"],
                "left_columns": ["Period"], "right_columns": ["Period"], "how": "left",
                "columns": ["Date", "IsWorkingDay"]}),
            _step("Calcular valor de inventario", "calculated_column",
                  {"new_name": "InventoryValue", "expression": "Stock * UnitCost"}),
        ]
        target = self._create_pipeline("Inventario consolidado E2E", [
            outputs["inventory"], outputs["products"], outputs["sales"], outputs["purchases"],
            source_ids["Proveedores"], outputs["calendar"],
        ], target_operations)
        graph = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        target_definition = next(item for item in graph["pipelines"] if item["pipeline_id"] == target)
        if set(target_definition["depends_on"]) != set(roots.values()):
            raise RuntimeError("El backend no infirió las dependencias de las cinco fuentes derivadas.")
        outputs["target_pipeline"] = target
        outputs["target_source"] = ""
        outputs["pipeline_ids"] = roots
        return outputs

    def _configure_browser(self, page: Any) -> None:
        def intercept(route: Any) -> None:
            parsed = urlparse(route.request.url)
            if parsed.hostname == "127.0.0.1" and parsed.path == "/config.js":
                settings = {
                    "apiBaseUrl": "", "supabaseUrl": SUPABASE_URL,
                    "supabaseAnonKey": self.anon_key, "authRedirectUrl": f"{APP_URL}/",
                }
                route.fulfill(
                    status=200, content_type="application/javascript; charset=utf-8",
                    body=f"window.AREX_CONFIG = Object.freeze({json.dumps(settings)});",
                )
            elif parsed.hostname in {"127.0.0.1", "localhost", APPROVED_CDN_HOST}:
                route.continue_()
            else:
                self.external_hosts.add(parsed.hostname or "unknown")
                route.abort()

        def capture_page_error(error: Exception) -> None:
            message = str(error)
            if self.anon_key:
                message = message.replace(self.anon_key, "[redacted]")
            self.page_errors.append(message[:500])

        def capture_api_error(response: Any) -> None:
            if "/api/v1/consolidation/" not in response.url or response.status < 400:
                return
            request_body = response.request.post_data or ""
            detail = response.text()[:500]
            self.api_errors.append(
                f"{urlparse(response.url).path}:{response.status}; request={request_body[:300]!r}; response={detail!r}"
            )

        page.route("**/*", intercept)
        page.on("pageerror", capture_page_error)
        page.on("console", lambda message: self.console_errors.append(message.type) if message.type == "error" else None)
        page.on("response", capture_api_error)
        page.on(
            "request",
            lambda request: self.api_posts.append(f"{request.method} {urlparse(request.url).path}")
            if request.method == "POST" and "/api/v1/consolidation/" in request.url else None,
        )
        response = page.goto(f"{APP_URL}/#/login", wait_until="domcontentloaded", timeout=30000)
        email_input = page.locator('input[name="email"]')
        try:
            email_input.wait_for(timeout=20000)
        except Exception as exc:
            body = page.locator("body").inner_text()[:800]
            raise RuntimeError(
                f"No se renderizó el formulario Auth; HTTP={response.status if response else 'none'}, "
                f"title={page.title()!r}, body={body!r}, page_errors={self.page_errors}, "
                f"console_errors={self.console_errors}, blocked_hosts={sorted(self.external_hosts)}"
            ) from exc
        email_input.fill(self.email)
        page.locator('input[name="password"]').fill(self.auth_password)
        page.get_by_role("button", name="Iniciar sesión", exact=True).click()
        page.locator(".app-shell").wait_for(timeout=30000)
        page.wait_for_function(
            "document.querySelector('.workspace-copy')?.innerText.includes('Empresa activa:')", timeout=20000,
        )

    def _ensure_active_company(self, page: Any, company_name: str) -> None:
        self._navigate(page, "usuarios")
        row = page.locator(".company-membership").filter(has_text=company_name)
        row.wait_for(timeout=15000)
        action = row.get_by_role("button").first
        if action.inner_text().strip() != "Empresa activa":
            action.click()
        page.wait_for_function(
            "name => document.querySelector('.workspace-copy')?.innerText.includes('Empresa activa: ' + name)",
            arg=company_name, timeout=15000,
        )

    def _verify_isolation(self, execution_id: str, pipeline_id: str, source_id: str) -> None:
        self._phase = "aislamiento multiempresa por identificadores directos"
        project_base = f"/api/v1/consolidation/projects/{self.project_id}"
        for suffix in ("", "/sources", "/relationships", "/model", "/pipelines", "/quality/rules"):
            response = self._api("GET", project_base + suffix, company_id=OTHER_COMPANY_ID, expected=(404,))
            if response.status_code != 404:
                raise RuntimeError("Una lectura directa expuso un recurso bajo la segunda empresa.")
        for suffix in ("/analytics/catalog", "/analytics/indicators", "/analytics/saved-queries"):
            response = self._api("GET", project_base + suffix, company_id=OTHER_COMPANY_ID, expected=(404,))
            if response.status_code != 404:
                raise RuntimeError("El catálogo semántico o las consultas guardadas se filtraron a otra empresa.")
        if self.analytics_snapshot:
            analytics_read = self._api(
                "POST", project_base + "/analytics/query", company_id=OTHER_COMPANY_ID,
                expected=(404,), json=self.analytics_snapshot["query"],
            )
            if analytics_read.status_code != 404:
                raise RuntimeError("La segunda empresa pudo ejecutar una consulta analítica ajena.")
            analytics_write = self._api(
                "POST", project_base + "/analytics/saved-queries", company_id=OTHER_COMPANY_ID,
                expected=(403, 404), json={
                    "expected_revision": self.analytics_snapshot["revision"],
                    "name": "Referencia analítica no autorizada",
                    "query": self.analytics_snapshot["query"],
                },
            )
            if analytics_write.status_code not in {403, 404}:
                raise RuntimeError("La segunda empresa pudo guardar una consulta sobre un proyecto ajeno.")
        if self.analytics_drill_snapshot:
            denied_drill = self._api(
                "POST", project_base + "/analytics/drill-through", company_id=OTHER_COMPANY_ID,
                expected=(404,), json=self.analytics_drill_snapshot["request"],
            )
            if denied_drill.status_code != 404:
                raise RuntimeError("La segunda empresa accedió a un drill-through ajeno.")
        if self.mdm_snapshot:
            mdm_domain_id = self.mdm_snapshot["domain_id"]
            mdm_run_id = self.mdm_snapshot["run_id"]
            mdm_candidate_id = self.mdm_snapshot["candidate_ids"][0]
            incremental_domain_id = self.mdm_snapshot["incremental_reconciliation"]["domain_id"]
            mdm_reads = (
                f"{project_base}/mdm/domains",
                f"{project_base}/mdm/domains/{mdm_domain_id}/runs/{mdm_run_id}",
                f"{project_base}/mdm/domains/{mdm_domain_id}/runs/{mdm_run_id}/candidates?offset=0&limit=10",
                f"{project_base}/mdm/domains/{mdm_domain_id}/golden-records?offset=0&limit=10",
                f"{project_base}/mdm/domains/{mdm_domain_id}/relations?offset=0&limit=10",
                f"{project_base}/mdm/domains/{mdm_domain_id}/dictionary?offset=0&limit=10",
                f"{project_base}/mdm/domains/{mdm_domain_id}/audit?offset=0&limit=10",
                f"{project_base}/mdm/domains/{mdm_domain_id}/publication",
                f"{project_base}/mdm/domains/{incremental_domain_id}/golden-records?offset=0&limit=10",
                f"{project_base}/sources/{self.mdm_snapshot['incremental_reconciliation']['published_source_id']}/preview?page=1&page_size=5",
                f"{project_base}/sources/{self.mdm_snapshot['published_source_id']}/preview?page=1&page_size=5",
            )
            if any(self._api("GET", path, company_id=OTHER_COMPANY_ID, expected=(404,)).status_code != 404
                   for path in mdm_reads):
                raise RuntimeError("La segunda empresa leyó recursos MDM, auditoría, fingerprints o publicación ajenos.")
            denied_mdm_writes = (
                self._api("POST", f"{project_base}/mdm/domains/{mdm_domain_id}/runs",
                          company_id=OTHER_COMPANY_ID, expected=(403, 404),
                          json={"expected_revision": self.mdm_snapshot["domain_revision"]}),
                self._api("POST", f"{project_base}/mdm/domains/{mdm_domain_id}/runs/{mdm_run_id}/cancel",
                          company_id=OTHER_COMPANY_ID, expected=(403, 404),
                          json={"reason": "intento desde empresa ajena"}),
                self._api("POST", f"{project_base}/mdm/domains/{mdm_domain_id}/runs/{mdm_run_id}/candidates/{mdm_candidate_id}/decision",
                          company_id=OTHER_COMPANY_ID, expected=(403, 404),
                          json={"expected_revision": self.mdm_snapshot["domain_revision"], "decision": "duplicate",
                                "reason": "no autorizado", "conditions": {}}),
                self._api("POST", f"{project_base}/mdm/domains/{mdm_domain_id}/publish",
                          company_id=OTHER_COMPANY_ID, expected=(403, 404),
                          json={"expected_revision": self.mdm_snapshot["domain_revision"]}),
            )
            if any(response.status_code not in {403, 404} for response in denied_mdm_writes):
                raise RuntimeError("La segunda empresa modificó, ejecutó, canceló o publicó recursos MDM ajenos.")
        for case in self.analytics_additional_cases:
            denied = self._api(
                "POST", project_base + "/analytics/query", company_id=OTHER_COMPANY_ID,
                expected=(404,), json=case["query"],
            )
            if denied.status_code != 404:
                raise RuntimeError(f"La segunda empresa accedió a la consulta analítica {case['name']}.")
        for path in (
            f"{project_base}/sources/{source_id}/preview?page=1&page_size=5",
            f"{project_base}/sources/{source_id}/profile",
            f"{project_base}/executions/{execution_id}",
        ):
            response = self._api("GET", path, company_id=OTHER_COMPANY_ID, expected=(404,))
            if response.status_code != 404:
                raise RuntimeError("Un recurso derivado o estado de ejecución se filtró a la segunda empresa.")
        write_response = self._api(
            "POST", f"{project_base}/pipelines/{pipeline_id}/execute", company_id=OTHER_COMPANY_ID,
            expected=(403, 404),
        )
        if write_response.status_code not in {403, 404}:
            raise RuntimeError("La segunda empresa pudo ejecutar el pipeline ajeno.")
        configuration = self._api("GET", project_base + "/pipelines").json()
        target = next(item for item in configuration["pipelines"] if item["pipeline_id"] == pipeline_id)
        denied_writes = (
            self._api(
                "PUT", f"{project_base}/pipelines/{pipeline_id}", company_id=OTHER_COMPANY_ID,
                expected=(403, 404),
                json={"expected_revision": configuration["revision"], "name": target["name"],
                      "source_ids": target["source_ids"], "depends_on": target["depends_on"],
                      "operations": target["operations"]},
            ),
            self._api(
                "POST", f"{project_base}/executions/{execution_id}/cancel", company_id=OTHER_COMPANY_ID,
                expected=(403, 404),
            ),
            self._api(
                "POST", project_base + "/pipelines", company_id=OTHER_COMPANY_ID, expected=(403, 404),
                json={"expected_revision": configuration["revision"], "name": "Referencia cruzada no autorizada",
                      "source_ids": [source_id], "depends_on": [], "operations": []},
            ),
        )
        if any(response.status_code not in {403, 404} for response in denied_writes):
            raise RuntimeError("La segunda empresa modificó o creó dependencias sobre un pipeline ajeno.")
        openapi = self.client.get(f"{APP_URL}/openapi.json").json()["paths"]
        self.download_api_available = any(
            "download" in path.lower() or "snapshot" in path.lower() for path in openapi
        )
        with self.modules["postgres_storage"].transaction(self.owner_id, OTHER_COMPANY_ID) as (db, _):
            assert db.execute(
                "select count(*) from arex_agent.consolidation_projects where id=%s", (self.project_id,),
            ).fetchone()[0] == 0
            assert db.execute(
                "select count(*) from arex_agent.consolidation_sources where project_id=%s", (self.project_id,),
            ).fetchone()[0] == 0
            assert db.execute(
                "select count(*) from arex_agent.mdm_record_fingerprints where project_id=%s", (self.project_id,),
            ).fetchone()[0] == 0

    def _database_hashes(self) -> dict[str, dict[str, str]]:
        with self.modules["postgres_storage"].transaction(self.owner_id, MAIN_COMPANY_ID) as (db, _):
            rows = db.execute(
                "select source_id::text, metadata, artifact from arex_agent.consolidation_sources where project_id=%s",
                (self.project_id,),
            ).fetchall()
        return {
            source_id: {
                "artifact_sha256": hashlib.sha256(bytes(artifact)).hexdigest(),
                "semantic_sha256": metadata["semantic_sha256"],
                "format": metadata["artifact_format"],
            }
            for source_id, metadata, artifact in rows
        }

    def _ui_walkthrough(self, page: Any, source_ids: dict[str, str], outputs: dict[str, Any]) -> str:
        self._phase = "Chromium aplicación autenticada"
        page.reload(wait_until="domcontentloaded")
        page.locator(".app-shell").wait_for(timeout=20000)
        self._navigate(page, "consolidacion-datos")
        page.locator(".consolidation-project-copy strong").filter(has_text=self.project_name).wait_for(timeout=20000)
        self._wait_ui_idle(page)

        for label in ("Fuentes de Datos", "Relaciones Inteligentes", "Modelador de Datos"):
            page.get_by_role("tab", name=label, exact=True).click()
            page.locator(".consolidation-panel h2").first.wait_for()
        visible = page.locator(".page-content").inner_text()
        if any(name not in visible for name in ("Productos", "Inventario", "Ventas", "Compras", "Proveedores", "Calendario")):
            raise RuntimeError("No se representaron las seis fuentes en los paneles de la aplicación.")

        page.get_by_role("tab", name="Transformaciones", exact=True).click()
        self._wait_ui_idle(page)
        create_name = "Pipeline creado desde Chromium"
        create_form = page.locator(".consolidation-pipeline-create")
        submit_state = create_form.evaluate("""(form, values) => {
          form.elements.namedItem('pipeline_name').value = values.name;
          form.elements.namedItem('source_id').value = values.sourceId;
          const button = form.querySelector('button[type="submit"]');
          const event = new Event('submit', { bubbles: true, cancelable: true });
          const dispatchResult = form.dispatchEvent(event);
          return { dispatchResult, defaultPrevented: event.defaultPrevented, valid: form.checkValidity(),
                   buttonDisabled: button?.disabled, name: values.name,
                   sourceId: values.sourceId };
        }""", {"name": create_name, "sourceId": source_ids["Productos"]})
        try:
            page.get_by_role("heading", name=create_name, exact=True).wait_for(timeout=15000)
        except Exception as exc:
            configuration = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
            saved = any(item["name"] == create_name for item in configuration["pipelines"])
            panel = page.locator(".consolidation-module").inner_text()
            raise RuntimeError(
                f"El pipeline UI no quedó seleccionado; existe_en_API={saved}, "
                f"panel={panel[:800]!r} … {panel[-800:]!r}, "
                f"posts={self.api_posts!r}, "
                f"submit_state={submit_state!r}, "
                f"api_errors={self.api_errors}, page_errors={self.page_errors}"
            ) from exc

        target_id = outputs["target_pipeline"]
        target_button = page.locator(".consolidation-pipeline-choice").filter(has_text="Inventario consolidado E2E")
        target_button.click()
        page.get_by_role("button", name="Vista previa", exact=True).click()
        try:
            page.get_by_text("Vista previa calculada: 3 filas", exact=False).wait_for(timeout=20000)
        except Exception as exc:
            project_path = f"/api/v1/consolidation/projects/{self.project_id}"
            response = self.client.post(
                f"{APP_URL}{project_path}/pipelines/{target_id}/preview",
                headers={"X-AREX-Company": MAIN_COMPANY_ID}, json={"offset": 0, "limit": 50}, timeout=30,
            )
            panel = page.locator(".consolidation-module").inner_text()[-1200:]
            raise RuntimeError(
                f"La vista previa falló; API HTTP={response.status_code}, "
                f"detail={response.text[:600]!r}, panel={panel!r}, api_errors={self.api_errors}"
            ) from exc
        page.get_by_role("button", name="Ejecutar y materializar", exact=True).click()
        page.get_by_text("Ejecución completed", exact=False).wait_for(timeout=45000)
        status = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        target = next(item for item in status["pipelines"] if item["pipeline_id"] == target_id)
        if target["status"] != "completed" or not target.get("last_run_source_id"):
            raise RuntimeError("La ejecución iniciada desde la aplicación no publicó el resultado esperado.")
        outputs["target_source"] = target["last_run_source_id"]
        execution = target.get("last_execution") or {}
        outputs["target_execution"] = str(execution.get("execution_id", ""))
        preview_before = self._api(
            "GET", f"/api/v1/consolidation/projects/{self.project_id}/sources/{outputs['target_source']}/preview"
            "?page=1&page_size=10",
        ).json()
        if preview_before["rows"] != 3:
            raise RuntimeError("La consolidación final cambió la granularidad de inventario.")
        outputs["target_preview"] = preview_before

        page.get_by_role("tab", name="Calidad de Datos", exact=True).click()
        page.locator('select[name="quality_source"]').select_option(outputs["inventory_source"])
        page.locator('input[name="rule_name"]').fill("SKU obligatorio E2E")
        page.locator('select[name="rule_type"]').select_option("required")
        page.locator('select[name="rule_column"]').select_option("SKU")
        page.get_by_role("button", name="Agregar regla", exact=True).click()
        page.get_by_text("SKU obligatorio E2E", exact=True).wait_for(timeout=15000)
        page.locator('input[name="rule_name"]').fill("Stock mínimo E2E")
        page.locator('select[name="rule_type"]').select_option("range")
        page.locator('select[name="rule_column"]').select_option("Stock")
        page.locator('input[name="minimum"]').fill("4")
        page.get_by_role("button", name="Agregar regla", exact=True).click()
        page.get_by_text("Stock mínimo E2E", exact=True).wait_for(timeout=15000)
        page.get_by_role("button", name="Ejecutar diagnóstico completo", exact=True).click()
        try:
            page.get_by_text("Análisis completo: 3 filas y 1 reglas con incumplimientos.", exact=True).wait_for(timeout=20000)
        except Exception as exc:
            panel = page.locator(".consolidation-module").inner_text()[-1600:]
            raise RuntimeError(
                f"El diagnóstico UI no coincidió; panel={panel!r}, api_errors={self.api_errors}, "
                f"page_errors={self.page_errors}"
            ) from exc

        # A controlled 100-step job keeps the real UI cancellation control observable.
        cancel_steps = [_step("Convertir cantidad", "cast_column", {"column": "Qty", "target_type": "integer"})]
        repeated_expression = "Qty" + " + 1" * 30
        cancel_steps.extend(
            _step(f"Campo temporal {index:03d}", "calculated_column",
                  {"new_name": f"CertField{index:03d}", "expression": repeated_expression})
            for index in range(99)
        )
        cancel_pipeline_id = self._create_pipeline("Cancelación cooperativa UI", [source_ids["Ventas"]], cancel_steps)
        page.reload(wait_until="domcontentloaded")
        page.locator(".app-shell").wait_for(timeout=20000)
        self._navigate(page, "consolidacion-datos")
        page.get_by_role("tab", name="Transformaciones", exact=True).click()
        page.locator(".consolidation-pipeline-choice").filter(has_text="Cancelación cooperativa UI").click()
        page.get_by_role("button", name="Ejecutar y materializar", exact=True).click()
        cancel_button = page.get_by_role("button", name="Cancelar ejecución", exact=True)
        cancel_button.wait_for(timeout=10000)
        if not page.locator(".consolidation-execution-panel progress").count():
            raise RuntimeError("La UI no mostró el progreso por pasos de la ejecución.")
        cancel_button.click()
        page.get_by_text("Ejecución cancelled", exact=False).wait_for(timeout=30000)
        cancelled_state = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        cancelled_pipeline = next(item for item in cancelled_state["pipelines"] if item["pipeline_id"] == cancel_pipeline_id)
        if (cancelled_pipeline.get("last_execution") or {}).get("status") != "cancelled":
            raise RuntimeError("La solicitud de cancelación desde Chromium no llegó al estado terminal esperado.")

        # Editing an upstream definition invalidates the dependent result but preserves its snapshot.
        configuration = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        sales = next(item for item in configuration["pipelines"] if item["name"] == "Ventas agregadas")
        self._api(
            "PUT", f"/api/v1/consolidation/projects/{self.project_id}/pipelines/{sales['pipeline_id']}",
            json={"expected_revision": configuration["revision"], "name": "Ventas agregadas v2",
                  "source_ids": sales["source_ids"], "depends_on": sales["depends_on"], "operations": sales["operations"]},
        )
        configuration = self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines").json()
        target = next(item for item in configuration["pipelines"] if item["pipeline_id"] == target_id)
        if target["status"] != "stale" or target["last_run_source_id"] != outputs["target_source"]:
            raise RuntimeError("La invalidación no conservó el último resultado correcto.")
        page.reload(wait_until="domcontentloaded")
        page.locator(".app-shell").wait_for(timeout=20000)
        self._navigate(page, "consolidacion-datos")
        page.get_by_role("tab", name="Transformaciones", exact=True).click()
        page.locator(".consolidation-pipeline-choice").filter(has_text="Inventario consolidado E2E").wait_for()
        if "stale" not in page.locator(".consolidation-pipeline-choice").filter(
            has_text="Inventario consolidado E2E"
        ).inner_text():
            raise RuntimeError("La interfaz no reflejó el resultado desactualizado.")
        return outputs["target_execution"]

    def _verify_api_context(self) -> tuple[str, str]:
        self._phase = "contexto Auth y membresías"
        context = self._api("GET", "/api/v1/companies/context", company_id=None).json()
        companies = {item["id"]: item.get("nombre_comercial") or item["nombre"] for item in context["companies"]}
        if not {MAIN_COMPANY_ID, OTHER_COMPANY_ID}.issubset(companies):
            raise RuntimeError("La sesión local no recuperó sus dos membresías activas.")
        return companies[MAIN_COMPANY_ID], companies[OTHER_COMPANY_ID]

    def run(self) -> None:
        self._verify_local_stack()
        self._apply_local_mdm_execution_migration()
        self._create_identity_and_login()
        self._run_postgres_integration()
        self._start_server()
        self.access_token = httpx.post(
            f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
            headers={"apikey": self.anon_key, "Authorization": f"Bearer {self.anon_key}"},
            json={"email": self.email, "password": self.auth_password}, timeout=20,
        ).json()["access_token"]
        self._new_api_client()
        self.modules["postgres_storage"] = __import__("backend.services.arex_agent.storage", fromlist=["*"])
        self.modules["executions"] = __import__("backend.services.consolidation.executions", fromlist=["*"])
        self.modules["projects"] = __import__("backend.services.consolidation.projects", fromlist=["*"])
        self.modules["consolidation_storage"] = __import__("backend.services.consolidation.storage", fromlist=["*"])
        self.modules["mdm_storage"] = __import__("backend.services.consolidation.mdm_storage", fromlist=["*"])
        self.modules["mdm_service"] = __import__("backend.services.consolidation.mdm", fromlist=["*"])
        self.modules["mdm_jobs"] = __import__("backend.services.consolidation.mdm_jobs", fromlist=["*"])

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            try:
                self._configure_browser(page)
                main_name, other_name = self._verify_api_context()
                self._create_project_in_ui(page, main_name)
                source_ids = self._create_sources()
                source_ids["Products"] = source_ids["Productos"]
                source_ids["inventory"] = source_ids["Inventario"]
                self._configure_model_and_relationship(source_ids)
                self._configure_analytics(source_ids)

                roots = self._create_pipeline_graph(source_ids)
                roots["inventory_source"] = roots["inventory"]
                self._ui_walkthrough(page, source_ids, roots)
                self._analytics_walkthrough(page, source_ids)
                self._configure_mdm(source_ids)
                self._mdm_walkthrough(page)
                completed_execution_id = roots["target_execution"]
                self._ensure_active_company(page, other_name)
                self._navigate(page, "consolidacion-datos")
                empty_company_view = page.locator(".consolidation-module")
                empty_company_view.wait_for(timeout=15000)
                empty_text = empty_company_view.inner_text()
                if self.project_name in empty_text or "Crea un proyecto para comenzar." not in empty_text:
                    raise RuntimeError("El cambio de empresa no limpió el proyecto anterior en la interfaz.")
                self._verify_isolation(completed_execution_id, roots["target_pipeline"], roots["target_source"])
                self._ensure_active_company(page, main_name)

                self._phase = "ejecución MDM pendiente antes del reinicio"
                orphan_run_id = str(uuid4())
                self.modules["mdm_storage"].create_pending_run(
                    self.project_id, self.mdm_snapshot["domain_id"], orphan_run_id,
                    self.owner_id, MAIN_COMPANY_ID, self.owner_id,
                    self.mdm_snapshot["domain_revision"], self.modules["mdm_service"].ALGORITHM_VERSION,
                    self.modules["mdm_jobs"].mdm_jobs.instance_id,
                )
                self.modules["mdm_storage"].update_run_progress(
                    self.project_id, self.mdm_snapshot["domain_id"], orphan_run_id,
                    self.owner_id, MAIN_COMPANY_ID, stage="scoring", progress=0.4,
                    processed_count=20, total_count=50,
                    execution_state={"stage": "scoring", "processed": 20, "total": 50},
                )
                self.mdm_snapshot["orphan_run_id"] = orphan_run_id

                self._phase = "hashes antes de reinicio real"
                self._api("GET", f"/api/v1/consolidation/projects/{self.project_id}/pipelines")
                before_hashes = self._database_hashes()
                expected_snapshot_count = self.mdm_snapshot["incremental_reconciliation"]["source_count_after"]
                if len(before_hashes) != expected_snapshot_count:
                    raise RuntimeError(
                        f"Se esperaban {expected_snapshot_count} snapshots persistidos incluyendo los recursos MDM, "
                        f"se hallaron {len(before_hashes)}."
                    )
                pending_pipeline_id = self._create_pipeline(
                    "Ejecución interrumpida por reinicio", [source_ids["Inventario"]], [],
                )
                pending = self.modules["executions"].submit(
                    self.project_id, self.owner_id, MAIN_COMPANY_ID, pending_pipeline_id,
                )
                self.execution_ids.append(pending["execution_id"])

                self._phase = "reinicio autorizado de Uvicorn"
                self._stop_server()
                self._start_server()
                self._new_api_client()
                project_base = f"/api/v1/consolidation/projects/{self.project_id}"
                recovered_project = self._api("GET", project_base).json()
                recovered_sources = self._api("GET", project_base + "/sources").json()["sources"]
                recovered_relationships = self._api("GET", project_base + "/relationships").json()["relationships"]
                recovered_model = self._api("GET", project_base + "/model").json()
                recovered_processing = self._api("GET", project_base + "/pipelines").json()
                recovered_rules = self._api("GET", project_base + "/quality/rules").json()["rules"]
                recovered_analytics = self._api("GET", project_base + "/analytics/catalog").json()
                recovered_mdm_domains = self._api("GET", project_base + "/mdm/domains").json()["domains"]
                recovered_mdm_domain = next(
                    (item for item in recovered_mdm_domains if item["domain_id"] == self.mdm_snapshot["domain_id"]), None,
                )
                if not recovered_mdm_domain or recovered_mdm_domain["revision"] != self.mdm_snapshot["domain_revision"]:
                    raise RuntimeError("El dominio MDM o su revisión no se recuperaron tras el reinicio.")
                incremental = self.mdm_snapshot["incremental_reconciliation"]
                recovered_incremental_domain = next(
                    (item for item in recovered_mdm_domains if item["domain_id"] == incremental["domain_id"]), None,
                )
                if not recovered_incremental_domain:
                    raise RuntimeError("El dominio incremental MDM no se recuperó tras el reinicio.")
                recovered_incremental_run = self._api(
                    "GET", f"{project_base}/mdm/domains/{incremental['domain_id']}/runs/{incremental['addition_run_id']}",
                ).json()
                recovered_incremental_golden = self._api(
                    "GET", f"{project_base}/mdm/domains/{incremental['domain_id']}/golden-records?offset=0&limit=20",
                ).json()
                incremental_fingerprints = self._psql(
                    f"SELECT count(*) FROM arex_agent.mdm_record_fingerprints "
                    f"WHERE project_id='{self.project_id}'::uuid AND domain_id='{incremental['domain_id']}'::uuid"
                )
                removed_source_fingerprints = self._psql(
                    f"SELECT count(*) FROM arex_agent.mdm_record_fingerprints "
                    f"WHERE project_id='{self.project_id}'::uuid AND domain_id='{incremental['domain_id']}'::uuid "
                    f"AND source_id='{incremental['removed_source_b_id']}'::uuid"
                )
                if (recovered_incremental_run["status"] != "completed"
                        or recovered_incremental_run["metrics"].get("records_added") != 2
                        or recovered_incremental_golden["records"][0]["status"] != "conflict"
                        or incremental_fingerprints != "4" or removed_source_fingerprints != "0"):
                    raise RuntimeError("Los cambios incrementales, el conflicto o sus fingerprints no se recuperaron en frío.")
                recovered_mdm_runs = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/runs",
                ).json()["runs"]
                recovered_mdm_run = next(
                    (item for item in recovered_mdm_runs if item["run_id"] == self.mdm_snapshot["run_id"]), None,
                )
                if not recovered_mdm_run or recovered_mdm_run["status"] != "completed":
                    raise RuntimeError("El run MDM no se recuperó como completado.")
                interrupted_mdm_run = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/runs/"
                    f"{self.mdm_snapshot['orphan_run_id']}",
                ).json()
                if (interrupted_mdm_run["status"] != "failed"
                        or interrupted_mdm_run["error"].get("code") != "server_restart"):
                    raise RuntimeError("El run MDM pendiente no quedó marcado explícitamente tras el reinicio.")
                recovered_mdm_candidates = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/runs/"
                    f"{self.mdm_snapshot['run_id']}/candidates?offset=0&limit=100",
                ).json()["candidates"]
                if {item["candidate_id"] for item in recovered_mdm_candidates} != set(self.mdm_snapshot["candidate_ids"]):
                    raise RuntimeError("Los candidatos y decisiones MDM no se recuperaron íntegramente.")
                recovered_mdm_golden = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/golden-records?offset=0&limit=20",
                ).json()
                recovered_master = next(
                    (item for item in recovered_mdm_golden["records"] if item["master_id"] == self.mdm_snapshot["master_id"]), None,
                )
                if (recovered_mdm_golden["total"] != 1 or not recovered_master
                        or recovered_master["member_count"] != self.mdm_snapshot["member_count"]
                        or recovered_master["attributes"]["supplier_name"]["value"] != "Parts International"):
                    raise RuntimeError("El Golden Record, sus miembros o la canonicalización no se recuperaron.")
                recovered_mdm_dictionary = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/dictionary?offset=0&limit=20",
                ).json()
                if (recovered_mdm_dictionary["total"] != 1
                        or recovered_mdm_dictionary["entries"][0]["entry_id"] != self.mdm_snapshot["dictionary_entry_id"]):
                    raise RuntimeError("El diccionario activo no se recuperó tras el reinicio.")
                deactivated_status = self._psql(
                    f"SELECT status FROM arex_agent.mdm_dictionary_entries WHERE project_id='{self.project_id}'::uuid "
                    f"AND entry_id='{self.mdm_snapshot['deactivated_dictionary_entry_id']}'::uuid"
                )
                if deactivated_status != "inactive":
                    raise RuntimeError("La entrada de diccionario desactivada no preservó su estado histórico.")
                recovered_mdm_audit = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/audit?offset=0&limit=100",
                ).json()
                audit_actions = {item["action"] for item in recovered_mdm_audit["events"]}
                if not {"candidate_run_completed", "candidate_decided", "dictionary_entry_deactivated",
                        "relation_reverted", "master_dataset_published"}.issubset(audit_actions):
                    raise RuntimeError("Faltan decisiones o eventos de auditoría MDM después del reinicio.")
                recovered_mdm_relations = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/relations?offset=0&limit=20",
                ).json()
                recovered_mdm_publication = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/publication",
                ).json()["publication"]
                if (recovered_mdm_relations["total"] != 0 or recovered_mdm_publication is None
                        or not recovered_mdm_publication["is_current"]
                        or recovered_mdm_publication["source_id"] != self.mdm_snapshot["published_source_id"]):
                    raise RuntimeError("La reversión de relación o el puntero publicado no se recuperaron.")
                recovered_master_preview = self._api(
                    "GET", f"{project_base}/sources/{self.mdm_snapshot['published_source_id']}/preview?page=1&page_size=10",
                ).json()
                if recovered_master_preview != self.mdm_snapshot["preview"]:
                    raise RuntimeError("El snapshot del maestro cambió tras el reinicio.")
                if (self._api("GET", f"{project_base}/sources/{source_ids['Productos']}/preview?page=1&page_size=10").json()
                        != self.mdm_snapshot["original_products"]
                        or self._api("GET", f"{project_base}/sources/{source_ids['Proveedores']}/preview?page=1&page_size=10").json()
                        != self.mdm_snapshot["original_suppliers"]):
                    raise RuntimeError("La recuperación MDM alteró fuentes originales.")
                denied_mdm = self._api(
                    "GET", f"{project_base}/mdm/domains/{self.mdm_snapshot['domain_id']}/golden-records",
                    company_id=OTHER_COMPANY_ID, expected=(403, 404),
                )
                if denied_mdm.status_code not in {403, 404}:
                    raise RuntimeError("La segunda empresa pudo leer Golden Records tras el reinicio.")
                recovered_target = next(
                    item for item in recovered_processing["pipelines"] if item["pipeline_id"] == roots["target_pipeline"]
                )
                recovered_probe = next(
                    item for item in recovered_processing["pipelines"] if item["pipeline_id"] == pending_pipeline_id
                )
                if (recovered_project["storage_mode"] != "persistent"
                        or len(recovered_sources) != incremental["source_count_after"]
                        or incremental["removed_source_b_id"] in {item["source_id"] for item in recovered_sources}):
                    raise RuntimeError("El proyecto o sus datasets no se recuperaron tras el reinicio.")
                if not recovered_relationships or len(recovered_model["model"]["tables"]) != 6:
                    raise RuntimeError("Las relaciones o el modelo visual no se recuperaron.")
                if len(recovered_rules) != 2 or set(recovered_target["depends_on"]) != {
                    *roots["pipeline_ids"].values(),
                }:
                    raise RuntimeError("Las reglas o dependencias no se recuperaron íntegramente.")
                if self.analytics_snapshot is None or self.analytics_query_id not in {
                    item["query_id"] for item in recovered_analytics["catalog"]["saved_queries"]
                }:
                    raise RuntimeError("El catálogo o la consulta semántica no se recuperaron tras el reinicio.")
                recovered_saved = self._api("GET", project_base + "/analytics/saved-queries").json()
                rolling_query_after_restart = next(
                    (item["query"] for item in recovered_saved["queries"] if item["query_id"] == self.rolling_saved_query_id), None,
                )
                if rolling_query_after_restart is None or rolling_query_after_restart.get("rolling_window") != self.analytics_additional_cases[1]["query"]["rolling_window"]:
                    raise RuntimeError("La consulta rolling guardada no se recuperó tras el reinicio.")
                recovered_rolling_saved_result = self._api(
                    "POST", project_base + "/analytics/query", json=rolling_query_after_restart,
                ).json()
                if (recovered_rolling_saved_result["records"] != self.analytics_additional_cases[1]["result"]["records"]
                        or recovered_rolling_saved_result["totals"] != self.analytics_additional_cases[1]["result"]["totals"]):
                    raise RuntimeError("La consulta rolling guardada no reprodujo el mismo resultado tras el reinicio.")
                configured_after_restart = next(
                    (item for item in recovered_analytics["catalog"]["measures"]
                     if item.get("system_template_id") == "sales.units"), None,
                )
                if (configured_after_restart is None
                        or configured_after_restart.get("system_template_version") != 1
                        or configured_after_restart.get("template_inputs") != {"value": "phase5-sales-units"}):
                    raise RuntimeError("La medida de plantilla o sus mapeos no se recuperaron íntegramente.")
                recovered_query = self._api(
                    "POST", project_base + "/analytics/query", json=self.analytics_snapshot["query"],
                ).json()
                expected_analytics = self.analytics_snapshot["result"]
                for field in ("columns", "records", "totals", "total_rows"):
                    if recovered_query[field] != expected_analytics[field]:
                        raise RuntimeError(f"El resultado analítico cambió tras el reinicio: {field}.")
                for case in self.analytics_additional_cases:
                    recovered_case = self._api("POST", project_base + "/analytics/query", json=case["query"]).json()
                    expected_case = case["result"]
                    for field in ("columns", "records", "totals", "total_rows", "comparison", "matrix", "rolling_window"):
                        if recovered_case.get(field) != expected_case.get(field):
                            raise RuntimeError(f"La consulta {case['name']} cambió tras el reinicio: {field}.")
                if self.analytics_drill_snapshot:
                    recovered_drill_request = {
                        **self.analytics_drill_snapshot["request"],
                        "expected_revision": recovered_analytics["revision"],
                    }
                    recovered_drill = self._api(
                        "POST", project_base + "/analytics/drill-through", json=recovered_drill_request,
                    ).json()
                    if recovered_drill != self.analytics_drill_snapshot["result"]:
                        raise RuntimeError("El drill-through filtrado/paginado cambió tras el reinicio.")
                probe_state = recovered_probe.get("last_execution") or {}
                if probe_state.get("status") != "failed" or (probe_state.get("error") or {}).get("code") != "server_restart":
                    raise RuntimeError("La ejecución pendiente no se marcó como interrumpida por reinicio.")
                after_hashes = self._database_hashes()
                if before_hashes != after_hashes:
                    raise RuntimeError("Los hashes de los snapshots cambiaron tras el reinicio.")
                target_preview_after = self._api(
                    "GET", f"{project_base}/sources/{roots['target_source']}/preview?page=1&page_size=10",
                ).json()
                expected_preview = roots["target_preview"]
                if target_preview_after != expected_preview:
                    raise RuntimeError("La vista recuperada no conserva filas, columnas y valores del resultado exitoso.")
                self._verify_isolation(completed_execution_id, roots["target_pipeline"], roots["target_source"])

                self._phase = "recuperación en Chromium tras reinicio"
                page.reload(wait_until="domcontentloaded")
                page.locator(".app-shell").wait_for(timeout=20000)
                self._navigate(page, "consolidacion-datos")
                page.locator(".consolidation-project-copy strong").filter(has_text=self.project_name).wait_for(timeout=20000)
                page.get_by_role("tab", name="Transformaciones", exact=True).click()
                if "stale" not in page.locator(".consolidation-pipeline-choice").filter(
                    has_text="Inventario consolidado E2E"
                ).inner_text():
                    raise RuntimeError("La aplicación no recuperó el estado desactualizado tras el reinicio.")
                page.get_by_role("tab", name="Análisis de Datos", exact=True).click()
                page.get_by_role("button", name="Consultas guardadas", exact=True).click()
                rolling_saved_card = page.locator(".analytics-saved-query").filter(has_text="Rolling 12 meses — certificación").first
                rolling_saved_card.get_by_role("button", name="Ejecutar", exact=True).click()
                page.locator(".analytics-result-table table").wait_for(timeout=15000)
                if "2025-12" not in page.locator(".analytics-result-table table").inner_text():
                    raise RuntimeError("Chromium no pudo recuperar y ejecutar la consulta rolling guardada tras el reinicio.")
                page.get_by_role("tab", name="Datos Maestros", exact=True).click()
                page.locator(".consolidation-mdm").wait_for(timeout=15000)
                golden_metric = page.locator(".mdm-overview .consolidation-metric").filter(has_text="Golden Records")
                golden_metric.get_by_text("1", exact=True).wait_for(timeout=15000)
                page.get_by_role("tab", name="Registros maestros", exact=True).click()
                page.get_by_text("supplier_name: Parts International", exact=False).wait_for(timeout=15000)

                self._phase = "limpieza exclusiva del proyecto sintético"
                self._api("DELETE", project_base, expected=(204,))
                with self.modules["postgres_storage"].transaction(self.owner_id, MAIN_COMPANY_ID) as (db, _):
                    assert db.execute(
                        "select count(*) from arex_agent.consolidation_projects where id=%s", (self.project_id,),
                    ).fetchone()[0] == 0
                    assert db.execute(
                        "select count(*) from arex_agent.consolidation_sources where project_id=%s", (self.project_id,),
                    ).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_domains where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_runs where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_candidates where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_golden_records where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_golden_members where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_dictionary_entries where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_relations where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_record_fingerprints where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_publications where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                    assert db.execute("select count(*) from arex_agent.mdm_audit where project_id=%s", (self.project_id,)).fetchone()[0] == 0
                if any(host.endswith(".supabase.co") for host in self.external_hosts):
                    raise RuntimeError("Se detectó un intento del navegador de contactar Supabase remoto.")
                if self.page_errors:
                    raise RuntimeError(f"Chromium registró {len(self.page_errors)} errores JavaScript.")
                print("PASS Auth local sin rol global; dos membresías locales; login PostgreSQL de mínimo privilegio.")
                print("PASS Chromium aplicación completa: proyecto, seis fuentes, relaciones, Modelador, Transformación, Calidad y Análisis de Datos.")
                print("PASS Fase 5: catálogo, medidas, agregación por período, consulta guardada, recuperación fría y aislamiento de empresa.")
                print("PASS Fase 5.3: hechos conformados, subtotales, YoY agrupado, snapshot semiaditivo, matriz paginada y drill por clave estable.")
                print("PASS Fase 5.4: biblioteca versionada, preview/guardado de indicador, ventana móvil y drill-through paginado multiempresa.")
                print("PASS Fase 6 MDM: diccionario, candidato explicado, confirmación humana, Golden Record, alias reversible, publicación derivada, RLS y recuperación fría.")
                incremental = self.mdm_snapshot["incremental_reconciliation"]
                print(
                    "PASS Fase 6.1 MDM: cambios añadidos/modificados/eliminados/intactos; "
                    f"cancelación={incremental['cancelled_run_status']} con {incremental['cancelled_run_candidate_rows']} candidatos; "
                    f"publicación {incremental['published_source_id']} invalidada y Golden Record en conflicto; "
                    f"fuente nueva fusionada automáticamente={incremental['new_source_auto_merged']}."
                )
                print("PASS Pipeline DAG ejecutado desde la UI; preview de 3 filas, diagnóstico de calidad y cancelación cooperativa UI.")
                print("PASS RLS/API antes y después del reinicio; lecturas, edición, ejecución, cancelación y referencia cruzada negativas.")
                print("PASS snapshots/hash idénticos y ejecución pendiente marcada server_restart.")
                print(f"Rutas explícitas de descarga de snapshots: {'disponibles' if self.download_api_available else 'no existen; se valida preview + RLS'}.")
                print("PASS limpieza verificada: 0 proyectos ni fuentes residuales; empresas locales conservadas.")
                print(f"Proyecto sintético certificado: {self.project_id}; Chromium page errors: 0; hosts Supabase remotos: 0.")
            finally:
                browser.close()

    def cleanup(self) -> None:
        self._stop_server()
        if self.client:
            self.client.close()
            self.client = None
        if self.modules.get("executions"):
            with self.modules["executions"]._lock:
                for execution_id in self.execution_ids:
                    job = self.modules["executions"]._jobs.pop(execution_id, None)
                    if job and job["state"]["status"] in {"pending", "running", "cancellation_requested"}:
                        self.modules["executions"]._active_scopes.pop(job["scope"], None)
        if self.modules.get("projects") and self.project_id:
            with self.modules["projects"]._lock:
                self.modules["projects"]._projects.pop(self.project_id, None)
        if self.modules.get("postgres_storage") and self.dsn:
            pool_factory = self.modules["postgres_storage"]._pool
            pool_factory(self.dsn).dispose()
            pool_factory.cache_clear()
        try:
            cleanup_sql = "BEGIN;"
            if self.project_id:
                cleanup_sql += f"\nDELETE FROM arex_agent.consolidation_projects WHERE id='{self.project_id}'::uuid;"
            if self.owner_id:
                cleanup_sql += f"\nDELETE FROM auth.users WHERE id='{self.owner_id}'::uuid;"
            if self.login:
                cleanup_sql += (
                    f"\nSELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename='{self.login}' "
                    "AND pid<>pg_backend_pid();"
                    f"\nDROP ROLE IF EXISTS {self.login};"
                )
            cleanup_sql += "\nCOMMIT;"
            self._psql(cleanup_sql)
            if self.project_id and self.owner_id and self.login:
                cleanup_verification = self._psql(f"""
                BEGIN TRANSACTION READ ONLY;
                SELECT 'CLEANUP_OK'
                WHERE NOT EXISTS (SELECT 1 FROM arex_agent.consolidation_projects WHERE id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_domains WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_runs WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_candidates WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_golden_records WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_golden_members WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_dictionary_entries WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_relations WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_record_fingerprints WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM arex_agent.mdm_publications WHERE project_id='{self.project_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM auth.users WHERE id='{self.owner_id}'::uuid)
                  AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='{self.login}')
                  AND (SELECT count(*) FROM public.empresas WHERE id IN
                       ('{MAIN_COMPANY_ID}'::uuid,'{OTHER_COMPANY_ID}'::uuid))=2;
                ROLLBACK;
                """)
                if cleanup_verification != "CLEANUP_OK":
                    raise RuntimeError("La consulta de solo lectura detectó datos sintéticos residuales o empresas locales alteradas.")
        except Exception as exc:
            self.cleanup_error = type(exc).__name__
            print("WARNING: la limpieza PostgreSQL automática no pudo confirmarse; revisar solo los recursos temporales de esta sesión.")
        for key, previous in self.parent_environment.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous
        self.database_password = ""
        self.auth_password = ""
        self.anon_key = ""
        self.dsn = ""


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="backslashreplace")
    runner = LocalCertification()
    result = 0
    try:
        runner.run()
    except Exception as exc:
        result = 1
        details = traceback.format_exc()
        for secret in (runner.database_password, runner.auth_password, runner.anon_key, runner.dsn):
            if secret:
                details = details.replace(secret, "[redacted]")
        print(f"FAIL en {runner._phase}: {type(exc).__name__}: {exc}")
        print(details)
    finally:
        runner.cleanup()
    if runner.cleanup_error:
        print(f"FAIL: limpieza pendiente ({runner.cleanup_error}); revisar solo los recursos temporales de esta certificación.")
        result = 1
    return result


if __name__ == "__main__":
    raise SystemExit(main())