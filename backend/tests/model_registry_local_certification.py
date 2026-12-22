"""E2E local de publicación y consumo de modelos; no usa Supabase remoto."""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.tests.local_preflight import (
    LocalPreflightError,
    browser_request_allowed,
    sanitize_destination,
    validate_local_test_targets,
)

DB_CONTAINER = "supabase_db_agent-lab-20261217"
AUTH_CONTAINER = "supabase_auth_agent-lab-20261217"
SUPABASE_URL = "http://127.0.0.1:54321"
APP_URL = "http://127.0.0.1:18011"
MAIN_COMPANY_ID = "372ea3e8-4d94-485c-9605-f34dbe00646a"
OTHER_COMPANY_ID = "b4fb4699-5e2e-4afa-b22a-02661af0b57f"
ENVIRONMENT_KEYS = (
    "AREX_AGENT_DATABASE_URL", "AREX_AGENT_REQUIRE_DATABASE", "SUPABASE_URL", "SUPABASE_ANON_KEY",
    "SUPABASE_REDIRECT_URL", "AREX_MODEL_REGISTRY_INTEGRATION_TESTS",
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


class ModelRegistryCertification:
    def __init__(self) -> None:
        suffix = uuid4().hex
        self.owner_id = ""
        self.email = f"arex-registry-{suffix}@example.test"
        self.auth_password = secrets.token_urlsafe(24) + "Aa1!"
        self.login = "arex_registry_" + suffix[:12]
        self.database_password = secrets.token_urlsafe(32)
        self.anon_key = ""
        self.dsn = ""
        self.access_token = ""
        self.project_id = ""
        self.model_id = ""
        self.dashboard_id = ""
        self.project_name = f"AREX Model Registry {suffix[:8]}"
        self.artifact_hashes: set[str] = set()
        self.server: subprocess.Popen | None = None
        self.server_log_path: Path | None = None
        self.server_log_handle = None
        self.client: httpx.Client | None = None
        self.external_hosts: set[str] = set()
        self.network_destinations: set[str] = set()
        self.unauthorized_destinations: set[str] = set()
        self.dashboard_save_statuses: list[int] = []
        self.page_errors: list[str] = []
        self.console_errors: list[str] = []
        self.local_config_seen = False
        self.parent_environment = {key: os.environ.get(key) for key in ENVIRONMENT_KEYS}
        self.company_name = ""
        self.other_company_name = ""
        self._phase = "inicio"

    def _preflight(self) -> None:
        """Valida los destinos antes de cualquier autenticación o navegador."""
        self._phase = "preflight de destinos locales"
        try:
            destinations = validate_local_test_targets(
                auth_url=SUPABASE_URL,
                database_url="postgresql://preflight:unused@127.0.0.1:54322/postgres?sslmode=disable",
                app_url=APP_URL,
            )
        except LocalPreflightError as exc:
            raise RuntimeError("Preflight rechazó un destino de certificación no local.") from exc
        self.network_destinations.update(destinations)

    def _docker_json(self, container: str) -> dict[str, Any]:
        result = subprocess.run(["docker", "inspect", container], capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(f"No se puede inspeccionar el recurso local {container}.")
        info = json.loads(result.stdout)[0]
        if info.get("State", {}).get("Running") is not True:
            raise RuntimeError(f"El contenedor local {container} no está ejecutándose.")
        return info

    def _verify_local_stack(self, *, infrastructure_only: bool = False) -> None:
        self._phase = "validación del stack aislado"
        db = self._docker_json(DB_CONTAINER)
        auth = self._docker_json(AUTH_CONTAINER)
        mappings = db.get("NetworkSettings", {}).get("Ports", {}).get("5432/tcp", [])
        if not any(item.get("HostIp") == "127.0.0.1" and item.get("HostPort") == "54322" for item in mappings):
            raise RuntimeError("PostgreSQL no está publicado exclusivamente en el loopback esperado.")
        for port in (54321, 54322):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1):
                    pass
            except OSError as exc:
                raise RuntimeError(f"El servicio local loopback {port} no responde.") from exc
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
            raise RuntimeError("El puerto 18011 no está libre; no se detendrá ningún proceso existente.") from exc
        finally:
            probe.close()
        if infrastructure_only:
            return
        baseline = self._psql(
            "BEGIN TRANSACTION READ ONLY; "
            "SELECT id::text || '|' || nombre FROM public.empresas WHERE id IN "
            f"('{MAIN_COMPANY_ID}'::uuid,'{OTHER_COMPANY_ID}'::uuid) ORDER BY id; ROLLBACK;"
        ).splitlines()
        if len(baseline) != 2 or not any(MAIN_COMPANY_ID in item for item in baseline) \
                or not any(OTHER_COMPANY_ID in item for item in baseline):
            raise RuntimeError("No se confirmaron las dos empresas sintéticas locales esperadas.")
        self.company_name = next(item.split("|", 1)[1] for item in baseline if MAIN_COMPANY_ID in item)
        self.other_company_name = next(item.split("|", 1)[1] for item in baseline if OTHER_COMPANY_ID in item)
        for migration_name in (
            "20261221000100_model_registry.sql",
            "20261221000200_dashboard_saved_definitions.sql",
        ):
            migration = ROOT / "supabase" / "migrations" / migration_name
            self._psql(migration.read_text(encoding="utf-8"))

    def _psql(self, sql: str, *, read_only: bool = False) -> str:
        if read_only and "BEGIN TRANSACTION READ ONLY" not in sql.upper():
            raise RuntimeError("Las verificaciones de lectura deben declarar la transacción como READ ONLY.")
        result = subprocess.run(
            ["docker", "exec", "-i", DB_CONTAINER, "psql", "-X", "-qAt", "-v", "ON_ERROR_STOP=1",
             "-U", "postgres", "-d", "postgres"],
            input=sql, capture_output=True, text=True, timeout=60, check=False,
        )
        if result.returncode:
            raise RuntimeError("Falló una operación SQL local de preparación, validación o limpieza.")
        return result.stdout.strip()

    def _create_identity_and_login(self) -> None:
        self._phase = "identidad Auth y login mínimo locales"
        response = httpx.post(
            f"{SUPABASE_URL}/auth/v1/signup",
            headers={"apikey": self.anon_key, "Authorization": f"Bearer {self.anon_key}"},
            json={"email": self.email, "password": self.auth_password,
                  "data": {"full_name": "AREX Model Registry Synthetic"}},
            timeout=20,
        )
        if response.status_code not in {200, 201}:
            raise RuntimeError(f"Supabase Auth local rechazó la identidad temporal: HTTP {response.status_code}.")
        auth_result = response.json()
        self.owner_id = str((auth_result.get("user") or {}).get("id", ""))
        if not self.owner_id or not auth_result.get("access_token"):
            raise RuntimeError("Supabase Auth local no devolvió una sesión para el usuario sintético.")
        sql = f"""
        CREATE ROLE {self.login} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS
            PASSWORD '{self.database_password}';
        GRANT arex_agent_runtime TO {self.login};
        INSERT INTO public.perfiles (usuario_id,nombre_completo,email)
        VALUES ('{self.owner_id}'::uuid,'AREX Model Registry Synthetic','{self.email}')
        ON CONFLICT (usuario_id) DO NOTHING;
        INSERT INTO public.empresa_usuarios (empresa_id,usuario_id,rol_id,activo)
        SELECT '{MAIN_COMPANY_ID}'::uuid,'{self.owner_id}'::uuid,id,true
        FROM public.roles WHERE codigo='admin_empresa'
        ON CONFLICT (empresa_id,usuario_id) DO UPDATE
          SET rol_id=excluded.rol_id,activo=true,updated_at=now();
        SELECT 'IDENTITY_OK' WHERE EXISTS (
            SELECT 1 FROM auth.users u LEFT JOIN public.perfiles p ON p.usuario_id=u.id
            WHERE u.id='{self.owner_id}'::uuid AND u.email_confirmed_at IS NOT NULL
              AND p.rol_global_id IS NULL
              AND NOT COALESCE((to_jsonb(u)->>'is_super_admin')::boolean,false)
        );
        SELECT 'MEMBERSHIP_OK' WHERE EXISTS (
            SELECT 1 FROM public.empresa_usuarios eu JOIN public.roles r ON r.id=eu.rol_id
            WHERE eu.usuario_id='{self.owner_id}'::uuid AND eu.empresa_id='{MAIN_COMPANY_ID}'::uuid
              AND eu.activo AND r.codigo='admin_empresa'
        );
        SELECT 'LOGIN_OK' WHERE EXISTS (
            SELECT 1 FROM pg_roles r WHERE r.rolname='{self.login}' AND r.rolcanlogin
              AND NOT r.rolsuper AND NOT r.rolbypassrls AND NOT r.rolcreatedb AND NOT r.rolcreaterole
              AND pg_has_role(r.rolname,'arex_agent_runtime','MEMBER')
        );
        """
        checks = set(self._psql(sql).splitlines())
        if not {"IDENTITY_OK", "MEMBERSHIP_OK", "LOGIN_OK"}.issubset(checks):
            raise RuntimeError("La cuenta o el login temporal no cumplen las restricciones autorizadas.")
        self.dsn = f"postgresql://{self.login}:{self.database_password}@127.0.0.1:54322/postgres?sslmode=disable"
        try:
            self.network_destinations.update(validate_local_test_targets(
                auth_url=SUPABASE_URL, database_url=self.dsn, app_url=APP_URL,
            ))
        except LocalPreflightError as exc:
            raise RuntimeError("El DSN temporal no pasó el preflight local.") from exc
        os.environ.update({
            "AREX_AGENT_DATABASE_URL": self.dsn,
            "AREX_AGENT_REQUIRE_DATABASE": "1",
            "SUPABASE_URL": SUPABASE_URL,
            "SUPABASE_ANON_KEY": self.anon_key,
            "SUPABASE_REDIRECT_URL": f"{APP_URL}/",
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

    def _start_server(self) -> None:
        if self.server and self.server.poll() is None:
            raise RuntimeError("El Uvicorn dedicado ya está activo.")
        self._phase = "Uvicorn local dedicado"
        self.server_log_path = ROOT / "backend" / "tests" / f".model-registry-uvicorn-{uuid4().hex}.log"
        self.server_log_handle = self.server_log_path.open("w", encoding="utf-8")
        self.server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", "18011"],
            cwd=ROOT, env=self._server_environment(), stdin=subprocess.DEVNULL,
            stdout=self.server_log_handle, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        with httpx.Client(timeout=1) as client:
            for _ in range(120):
                if self.server.poll() is not None:
                    raise RuntimeError(f"El Uvicorn de prueba terminó al arrancar: {self._server_log_tail()}")
                try:
                    response = client.get(f"{APP_URL}/openapi.json")
                    paths = response.json().get("paths", {}) if response.status_code == 200 else {}
                    if "/api/v1/consolidation/models/{model_id}/publish" in paths:
                        return
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(0.25)
        raise RuntimeError(f"Uvicorn no respondió en el puerto dedicado: {self._server_log_tail()}")

    def _server_log_tail(self) -> str:
        if not self.server_log_path or not self.server_log_path.exists():
            return ""
        text = self.server_log_path.read_text(encoding="utf-8", errors="replace")[-6000:]
        for secret in (self.database_password, self.dsn, self.anon_key, self.auth_password):
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    def _stop_server(self) -> None:
        process, self.server = self.server, None
        if process and process.poll() is None:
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
        if self.server_log_handle:
            self.server_log_handle.close()
            self.server_log_handle = None
        if self.server_log_path:
            self.server_log_path.unlink(missing_ok=True)
            self.server_log_path = None

    def _login(self) -> None:
        self._phase = "sesión de Auth local"
        response = httpx.post(
            f"{SUPABASE_URL}/auth/v1/token?grant_type=password",
            headers={"apikey": self.anon_key, "Authorization": f"Bearer {self.anon_key}"},
            json={"email": self.email, "password": self.auth_password}, timeout=20,
        )
        if response.status_code != 200 or not response.json().get("access_token"):
            raise RuntimeError("No se pudo autenticar la identidad de prueba en Supabase Auth local.")
        self.access_token = response.json()["access_token"]
        self.client = httpx.Client(base_url=APP_URL, timeout=40, headers={"Authorization": f"Bearer {self.access_token}"})

    def _api(self, method: str, path: str, *, company_id: str | None = MAIN_COMPANY_ID,
             expected: tuple[int, ...] = (200,), **kwargs: Any) -> httpx.Response:
        if not self.client:
            raise RuntimeError("El cliente E2E no está autenticado.")
        headers = dict(kwargs.pop("headers", {}))
        if company_id:
            headers["X-AREX-Company"] = company_id
        response = self.client.request(method, path, headers=headers, **kwargs)
        if response.status_code not in expected:
            detail = response.text[:1200]
            if response.status_code >= 500:
                detail += "\n" + self._server_log_tail()
            for secret in (self.auth_password, self.database_password, self.dsn, self.anon_key):
                if secret:
                    detail = detail.replace(secret, "[redacted]")
            raise RuntimeError(f"{method} {path}: HTTP {response.status_code}, esperado {expected}: {detail}")
        return response

    def _create_project_and_sources(self) -> dict[str, str]:
        self._phase = "proyecto y siete fuentes sintéticas"
        created = self._api("POST", "/api/v1/consolidation/projects", json={
            "name": self.project_name, "description": "E2E sintético de Model Registry 7.1",
        }, expected=(201,)).json()
        self.project_id = created["project_id"]
        datasets = {
            "Artículos": _csv_bytes(
                ["SKU", "Product", "Family", "FamilyID", "UnitCost"],
                [[" 000001 ", "Filtro — Cobre", "Filtración", "F01", "2.50"], ["000002", "Bujía", "Encendido", "F02", "3.25"]],
            ),
            "Ventas": _csv_bytes(
                ["SaleID", "SKU", "CustomerID", "SellerID", "Qty", "Amount", "SaleDate"],
                [["S1", " 000001 ", "C1", "R1", "2", "20.50", "2026-01-03"],
                 ["S2", "000002", "C2", "R2", "1", "12.00", "2026-01-08"],
                 ["S3", " 000001 ", "C1", "R2", "3", "30.75", "2026-02-02"]],
            ),
            "Clientes": _csv_bytes(["CustomerID", "CustomerName"], [["C1", "Taller Uno"], ["C2", "Taller Dos"]]),
            "Vendedores": _csv_bytes(["SellerID", "SellerName"], [["R1", "Ana"], ["R2", "Luis"]]),
            "Inventario": _csv_bytes(
                ["SKU", "Warehouse", "Stock"],
                [[" 000001 ", "B1", "8"], [" 000001 ", "B2", "3"], ["000002", "B1", "4"]],
            ),
            "Proveedores": _csv_bytes(["SupplierID", "SupplierName"], [["P1", "Proveedor Norte"], ["P2", "Proveedor Sur"]]),
            "Compras": _csv_bytes(["PurchaseID", "SKU", "SupplierID", "Qty", "Amount"],
                                   [["P-1", " 000001 ", "P1", "3", "7.50"],
                                    ["P-2", " 000001 ", "P1", "1", "2.50"],
                                    ["P-3", "000002", "P2", "2", "6.50"]]),
        }
        self._extend_fixture(datasets)
        selections = [
            {"file_index": index, "logical_name": name, "header_row": 1, "delimiter": ",", "encoding": "utf-8-sig"}
            for index, name in enumerate(datasets)
        ]
        files = [("files", (f"{name}.csv", content, "text/csv")) for name, content in datasets.items()]
        result = self._api(
            "POST", f"/api/v1/consolidation/projects/{self.project_id}/sources",
            data={"selections": json.dumps(selections, ensure_ascii=False)}, files=files, expected=(201,),
        ).json()
        source_map = {source["logical_name"]: source["source_id"] for source in result["sources"]}
        if set(source_map) != set(datasets):
            raise RuntimeError("El proyecto no recibió exactamente las siete fuentes sintéticas.")
        return source_map

    def _extend_fixture(self, datasets):
        """Permite ampliar el escenario sin cambiar el conjunto base."""

    def _configure_relationships(self, source: dict[str, str]) -> None:
        self._phase = "validación y confirmación de relaciones"
        definitions = [
            ("Ventas", ["SKU"], "Artículos", ["SKU"], "N:1"),
            ("Ventas", ["CustomerID"], "Clientes", ["CustomerID"], "N:1"),
            ("Ventas", ["SellerID"], "Vendedores", ["SellerID"], "N:1"),
            ("Inventario", ["SKU"], "Artículos", ["SKU"], "N:1"),
            ("Compras", ["SKU"], "Artículos", ["SKU"], "N:1"),
            ("Compras", ["SupplierID"], "Proveedores", ["SupplierID"], "N:1"),
        ]
        for left, left_columns, right, right_columns, cardinality in definitions:
            relationship = self._api(
                "POST", f"/api/v1/consolidation/projects/{self.project_id}/relationships",
                json={"source_id": source[left], "source_columns": left_columns,
                      "target_id": source[right], "target_columns": right_columns,
                      "cardinality": cardinality, "filter_direction": "single"},
                expected=(201,),
            ).json()
            check = self._api(
                "POST", f"/api/v1/consolidation/projects/{self.project_id}/relationships/{relationship['relationship_id']}/validate",
            ).json()
            if not check.get("valid"):
                raise RuntimeError(f"La relación sintética {left}–{right} no superó validación completa.")
            confirmed = self._api(
                "POST", f"/api/v1/consolidation/projects/{self.project_id}/relationships/{relationship['relationship_id']}/decision",
                json={"decision": "confirm"},
            ).json()
            if confirmed.get("status") != "confirmed":
                raise RuntimeError("El backend no confirmó la relación validada.")

    def _run_pipeline(self, source: dict[str, str]) -> dict[str, Any]:
        self._phase = "pipeline declarativo y regla de calidad"
        base = f"/api/v1/consolidation/projects/{self.project_id}"
        configuration = self._api("GET", base + "/pipelines").json()
        pipeline = self._api(
            "POST", base + "/pipelines",
            json={"expected_revision": configuration["revision"], "name": "Normalizar referencia de producto",
                  "source_ids": [source["Artículos"]], "depends_on": [],
                  "operations": [{"step_id": str(uuid4()), "name": "Quitar espacios externos", "type": "trim",
                                  "parameters": {"column": "SKU"}, "enabled": True}]},
            expected=(201,),
        ).json()["pipeline"]
        execution = self._api("POST", f"{base}/pipelines/{pipeline['pipeline_id']}/execute", expected=(202,)).json()
        end = time.monotonic() + 60
        final = None
        while time.monotonic() < end:
            final = self._api("GET", f"{base}/executions/{execution['execution_id']}").json()
            if final["status"] in {"completed", "failed", "cancelled"}:
                break
            time.sleep(0.2)
        if not final or final["status"] != "completed":
            raise RuntimeError(f"La ejecución sintética de transformaciones no completó: {final}")
        configuration = self._api("GET", base + "/pipelines").json()
        rules = [
            {"rule_id": str(uuid4()), "name": "SKU obligatorio", "description": "Código requerido",
             "source_id": source["Artículos"], "type": "required", "columns": ["SKU"],
             "severity": "blocking", "active": True},
        ]
        self._api("PUT", base + "/quality/rules", json={
            "expected_revision": configuration["revision"], "rules": rules,
        })
        return final

    def _configure_catalog_and_model(self, source: dict[str, str]) -> None:
        self._phase = "catálogo semántico y modelador"
        base = f"/api/v1/consolidation/projects/{self.project_id}"
        context = self._api("GET", base + "/analytics/catalog").json()
        classification = {
            "Artículos": "dimension", "Ventas": "fact", "Clientes": "dimension",
            "Vendedores": "dimension", "Inventario": "fact", "Proveedores": "dimension", "Compras": "fact",
        }
        tables = [{
            "source_id": source[name], "name": name, "classification": kind,
            "grain": {"Ventas": "una fila por línea de venta", "Inventario": "una fila por artículo y almacén",
                      "Compras": "una fila por línea de compra"}.get(name, "una fila por entidad"),
        } for name, kind in classification.items()]
        catalog = context["catalog"]
        dimensions = [
            {"dimension_id": "product", "name": "Artículo", "source_id": source["Artículos"],
             "column": "Product", "key_column": "SKU", "description": "Catálogo sintético de artículos"},
            {"dimension_id": "family", "name": "Familia", "source_id": source["Artículos"],
             "column": "Family", "key_column": "FamilyID"},
            {"dimension_id": "customer", "name": "Cliente", "source_id": source["Clientes"],
             "column": "CustomerName", "key_column": "CustomerID"},
        ]
        measures = [
            {"measure_id": "total_sales", "name": "Ventas totales", "description": "Importe de ventas sintéticas",
             "category": "Ventas", "expression": "SUM(Amount)", "source_id": source["Ventas"],
             "result_type": "number", "aggregation_type": "additive", "unit": "importe", "currency": "USD",
             "format": "number", "decimals": 2, "null_policy": "ignore", "active": True},
        ]
        self._api("PUT", base + "/analytics/catalog", json={
            "expected_revision": context["revision"], "tables": tables, "dimensions": dimensions,
            "hierarchies": [], "measures": measures, "calendar": None,
            "saved_queries": catalog.get("saved_queries", []),
        })
        model = self._api("GET", base + "/model").json()
        layouts = [{"source_id": source[name], "x": float(index * 280), "y": float((index % 2) * 180),
                    "expanded": True, "classification": classification[name]}
                   for index, name in enumerate(classification)]
        self._api("PUT", base + "/model", json={
            "expected_revision": model["revision"], "tables": layouts,
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        })

    def _save_and_publish(self) -> tuple[dict[str, Any], dict[str, Any]]:
        self._phase = "persistencia y publicación versionada"
        base = f"/api/v1/consolidation/projects/{self.project_id}"
        saved = self._api("POST", base + "/save").json()
        model = self._api("POST", "/api/v1/consolidation/models/projects/" + self.project_id, json={
            "expected_project_revision": saved["version"], "name": "Modelo empresarial de repuestos",
            "description": "Ventas, artículos, clientes, vendedores, inventario, proveedores y compras",
            "category": "operaciones",
        }, expected=(201,)).json()
        self.model_id = model["model_id"]
        validated = self._api("POST", f"/api/v1/consolidation/models/{self.model_id}/validate", json={
            "expected_revision": model["revision"],
        }).json()
        if not validated["validation"]["valid"]:
            raise RuntimeError(f"El modelo de aceptación no superó validación: {validated['validation']['blockers']}")
        published = self._api("POST", f"/api/v1/consolidation/models/{self.model_id}/publish", json={
            "expected_revision": validated["revision"], "accept_warnings": True,
        }).json()
        version_one = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/1").json()
        if version_one["snapshot"]["semantic_catalog"]["measures"][0]["measure_id"] != "total_sales":
            raise RuntimeError("La versión no conservó la medida semántica configurada.")
        if len(version_one["snapshot"]["sources"]) < 7 or len(version_one["snapshot"]["relationships"]) != 6:
            raise RuntimeError("El snapshot publicado no conservó fuentes y relaciones del escenario.")
        self.artifact_hashes.update(item["artifact_sha256"] for item in version_one["snapshot"]["sources"])
        catalog_list = self._api("GET", "/api/v1/consolidation/models", params={"search": "repuestos", "status": "published"}).json()
        if not any(item["model_id"] == self.model_id for item in catalog_list["items"]):
            raise RuntimeError("El modelo publicado no aparece en el catálogo autorizado.")
        for company in (OTHER_COMPANY_ID,):
            response = self._api("GET", "/api/v1/consolidation/models", company_id=company, expected=(403, 404))
            if response.status_code not in {403, 404}:
                raise RuntimeError("El catálogo reveló modelos al cambiar a otra empresa.")
        self._api("PATCH", base, json={"description": "Revisión 2 — metadata actualizada"})
        stale = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}").json()
        if stale["status"] != "stale":
            raise RuntimeError("El cambio del proyecto no marcó la publicación anterior como desactualizada.")
        validated_two = self._api("POST", f"/api/v1/consolidation/models/{self.model_id}/validate", json={
            "expected_revision": stale["revision"],
        }).json()
        if not validated_two["validation"]["valid"]:
            raise RuntimeError(f"La segunda revisión no se pudo validar: {validated_two['validation']['blockers']}")
        published_two = self._api("POST", f"/api/v1/consolidation/models/{self.model_id}/publish", json={
            "expected_revision": validated_two["revision"], "accept_warnings": True,
        }).json()
        version_one_after = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/1").json()
        version_two = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/2").json()
        if published_two["version"] != 2 or version_one_after["snapshot_sha256"] != version_one["snapshot_sha256"]:
            raise RuntimeError("La publicación de v2 sobrescribió o alteró la versión inmutable v1.")
        if version_two["snapshot_sha256"] == version_one["snapshot_sha256"]:
            raise RuntimeError("La nueva versión no registró el cambio del proyecto de origen.")
        self.artifact_hashes.update(item["artifact_sha256"] for item in version_two["snapshot"]["sources"])
        context = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/2/context").json()
        if context["model"]["version"] != 2 or "records" in context:
            raise RuntimeError("El Data Context no es metadata-only o no identifica la versión fijada.")
        return published, published_two

    def _consume_api(self, source_id: str) -> str:
        self._phase = "preview paginado y consumo en Datos Lineal"
        path = f"/api/v1/consolidation/models/{self.model_id}/versions/2/sources/{source_id}"
        preview = self._api("GET", path + "/preview", params={"offset": 0, "limit": 2}).json()
        if preview["rows"] < 2 or len(preview["records"]) != 2 or preview["provenance"]["model_version"] != 2:
            raise RuntimeError("El preview no respetó paginación o procedencia de la versión fijada.")
        consumed = self._api("POST", path + "/consume", expected=(201,)).json()
        query = self._api("POST", "/api/v1/data/query", json={
            "dataset_id": consumed["dataset_id"], "search": "", "page": 1, "page_size": 10,
        }).json()
        if query["total_rows"] < 2 or not query["records"]:
            raise RuntimeError("Datos Lineal no pudo consultar la copia derivada de la publicación.")
        self._api("DELETE", f"/api/v1/data/{consumed['dataset_id']}", expected=(204,))
        return preview["provenance"]["snapshot_sha256"]

    def _test_dashboard_api(self, source: dict[str, str], version: int = 2) -> dict[str, Any]:
        self._phase = "Dashboard con versión publicada y Analytical Engine"
        base = f"/api/v1/dashboard/models/{self.model_id}/versions/{version}"
        context = self._api("GET", base).json()
        digest = context["model"]["snapshot_sha256"]
        published_source_ids = {item.get("source_id") for item in context.get("sources", [])}
        missing_originals = set(source.values()) - published_source_ids
        if context["model"]["version"] != version or missing_originals:
            raise RuntimeError(
                "Dashboard no recibió el contexto de la versión publicada esperada: "
                f"model_version={context.get('model', {}).get('version')!r}, "
                f"missing_original_source_count={len(missing_originals)}, "
                f"published_source_count={len(published_source_ids)}."
            )
        if not any(item["measure_id"] == "total_sales" for item in context["measures"]):
            raise RuntimeError("El modelo publicado no expone la medida comercial configurada.")

        kpi_query = {
            "measure_ids": ["total_sales"], "dimension_ids": [], "filters": [], "limit": 20,
            "visualization": {"type": "kpi", "measure_id": "total_sales"},
        }
        kpi_samples_ms = []
        kpi = None
        for _ in range(3):
            started = time.perf_counter()
            kpi = self._api("POST", base + "/query", json={
                "expected_snapshot_sha256": digest, "query": kpi_query,
            }).json()
            kpi_samples_ms.append((time.perf_counter() - started) * 1000)
        if float(kpi["result"]["totals"]["Ventas totales"]) != 63.25:
            raise RuntimeError(f"El KPI publicado no coincide con el total independiente 63.25: {kpi['result'].get('totals')}")

        grouped_query = {
            "measure_ids": ["total_sales"], "dimension_ids": ["family"], "filters": [], "limit": 20,
            "visualization": {"type": "bar_horizontal", "dimension_id": "family", "measure_id": "total_sales"},
        }
        started = time.perf_counter()
        grouped = self._api("POST", base + "/query", json={
            "expected_snapshot_sha256": digest, "query": grouped_query,
        }).json()
        grouped_ms = (time.perf_counter() - started) * 1000
        grouped_values = {row["Familia"]: float(row["Ventas totales"]) for row in grouped["result"]["records"]}
        if grouped_values != {"Filtración": 51.25, "Encendido": 12.0}:
            raise RuntimeError(f"La agrupación por familia no coincide con los valores independientes: {grouped_values}")

        first_row = grouped["result"]["records"][0]
        started = time.perf_counter()
        drill = self._api("POST", base + "/drillthrough", json={
            "expected_snapshot_sha256": digest, "measure_id": "total_sales", "query": grouped_query,
            "dimension_keys": first_row["dimension_keys"], "columns": [], "offset": 0, "limit": 10,
        }).json()
        drill_ms = (time.perf_counter() - started) * 1000
        if drill["version"] != version or not drill["detail"].get("components"):
            raise RuntimeError("El drill-through no devolvió componentes trazables de la versión fijada.")

        saved = self._api("POST", "/api/v1/dashboard/saved", json={
            "model_id": self.model_id, "version": version, "expected_snapshot_sha256": digest,
            "name": "Dashboard de ventas sintéticas", "definition": {
                "widgets": [{"widget_id": "sales-kpi", "title": "Ventas totales", "query": kpi_query}],
                "layout": [{"widget_id": "sales-kpi", "x": 0, "y": 0, "width": 12, "height": 3}],
            },
        }, expected=(201,)).json()
        self.dashboard_id = saved["dashboard_id"]
        updated = self._api("PUT", f"/api/v1/dashboard/saved/{self.dashboard_id}", json={
            "model_id": self.model_id, "version": version, "expected_snapshot_sha256": digest,
            "name": "Dashboard de ventas sintéticas v2", "expected_revision": saved["revision"],
            "definition": saved["definition"],
        }).json()
        if updated["revision"] != saved["revision"] + 1:
            raise RuntimeError("El control optimista no incrementó la revisión del dashboard guardado.")
        self._api("PUT", f"/api/v1/dashboard/saved/{self.dashboard_id}", json={
            "model_id": self.model_id, "version": version, "expected_snapshot_sha256": digest,
            "name": "Escritura obsoleta", "expected_revision": saved["revision"],
            "definition": saved["definition"],
        }, expected=(409,))
        listing = self._api("GET", "/api/v1/dashboard/saved", params={"model_id": self.model_id}).json()
        if not any(item["dashboard_id"] == self.dashboard_id for item in listing["items"]):
            raise RuntimeError("La configuración guardada no apareció en el catálogo autorizado.")
        self._api("POST", base + "/query", company_id=OTHER_COMPANY_ID, json={
            "expected_snapshot_sha256": digest, "query": kpi_query,
        }, expected=(403, 404))
        self._api("GET", f"/api/v1/dashboard/saved/{self.dashboard_id}",
                  company_id=OTHER_COMPANY_ID, expected=(403, 404))
        stale_hash = "0" * 64 if digest != "0" * 64 else "1" * 64
        self._api("POST", base + "/query", json={
            "expected_snapshot_sha256": stale_hash, "query": kpi_query,
        }, expected=(409,))
        return {"dashboard_id": self.dashboard_id, "digest": digest, "kpi": kpi["result"]["totals"],
                "grouped": grouped_values, "version": version,
                "kpi_samples_ms": kpi_samples_ms, "grouped_ms": grouped_ms, "drillthrough_ms": drill_ms}

    def _open_browser(self, source_id: str, expected_hash: str, *, dashboard_digest: str,
                      after_restart: bool = False) -> None:
        from playwright.sync_api import sync_playwright

        if not self.dsn or not self.anon_key:
            raise RuntimeError("El navegador requiere una sesión de prueba y configuración local prevalidada.")
        try:
            self.network_destinations.update(validate_local_test_targets(
                auth_url=SUPABASE_URL, database_url=self.dsn, app_url=APP_URL,
            ))
        except LocalPreflightError as exc:
            raise RuntimeError("Preflight impidió iniciar Chromium con destinos no locales.") from exc
        self._phase = "Chromium autenticado" + (" tras reinicio" if after_restart else "")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            browser_context = browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
            page = browser_context.new_page()
            page.add_init_script("""(() => {
              const original = Element.prototype.replaceChildren
              Element.prototype.replaceChildren = function (...children) {
                if (this.classList?.contains('dashboard-intelligence-host') && children.length === 0) {
                  window.__dashboardHostClearStack = new Error().stack
                }
                return original.apply(this, children)
              }
            })()""")
            page.on("pageerror", lambda exc: self.page_errors.append(str(exc)))
            page.on("console", lambda message: self.console_errors.append(message.text)
                    if message.type == "error" else None)
            page.on("response", lambda response: self.dashboard_save_statuses.append(response.status)
                    if "/api/v1/dashboard/saved" in urlparse(response.url).path else None)
            def record_request(request):
                destination = sanitize_destination(request.url)
                self.network_destinations.add(destination)
                host = urlparse(request.url).hostname or ""
                if host not in {"127.0.0.1", "localhost"}:
                    self.external_hosts.add(host)

            page.on("request", record_request)

            def enforce_local_network(route):
                request_url = route.request.url
                destination = sanitize_destination(request_url)
                self.network_destinations.add(destination)
                if not browser_request_allowed(
                    request_url, route.request.all_headers(), app_url=APP_URL, auth_url=SUPABASE_URL,
                ):
                    self.unauthorized_destinations.add(destination)
                    host = urlparse(request_url).hostname or ""
                    if host:
                        self.external_hosts.add(host)
                    route.abort()
                    return
                parsed = urlparse(request_url)
                if parsed.hostname == "127.0.0.1" and parsed.port == 18011 and parsed.path == "/config.js":
                    self.local_config_seen = True
                    local_config = {
                        "apiBaseUrl": APP_URL, "supabaseUrl": SUPABASE_URL,
                        "supabaseAnonKey": self.anon_key, "authRedirectUrl": f"{APP_URL}/",
                    }
                    body = f"window.AREX_CONFIG = Object.freeze({json.dumps(local_config)});"
                    route.fulfill(status=200, content_type="application/javascript", body=body)
                    return
                route.continue_()

            page.route("**/*", enforce_local_network)
            try:
                page.goto(APP_URL, wait_until="domcontentloaded", timeout=20000)
                email_input = page.locator("input[name=email]")
                try:
                    email_input.wait_for(timeout=15000)
                except Exception as exc:
                    body = page.locator("body").inner_text()[:1000]
                    raise RuntimeError(
                        f"No se renderizó el formulario local; config_local={self.local_config_seen}, "
                        f"body={body!r}, page_errors={self.page_errors[:5]}, "
                        f"console_errors={self.console_errors[:5]}, hosts={sorted(self.external_hosts)}",
                    ) from exc
                email_input.fill(self.email)
                page.locator("input[name=password]").fill(self.auth_password)
                page.get_by_role("button", name="Iniciar sesión", exact=True).click()
                try:
                    page.locator("nav.primary-nav").wait_for(timeout=20000)
                except Exception as exc:
                    feedback = page.locator(".auth-feedback").inner_text() if page.locator(".auth-feedback").count() else ""
                    raise RuntimeError(
                        f"La autenticación Chromium local no alcanzó el shell; feedback={feedback!r}, "
                        f"page_errors={self.page_errors[:3]}, external_hosts={sorted(self.external_hosts)}",
                    ) from exc
                page.get_by_role("link", name="Usuarios y empresas").click(timeout=10000)
                row = page.locator(".company-membership").filter(has_text=self.company_name)
                row.wait_for(timeout=15000)
                active = row.get_by_role("button").first
                if active.inner_text().strip() != "Empresa activa":
                    active.click()
                page.wait_for_function(
                    "name => document.querySelector('.workspace-copy')?.innerText.includes('Empresa activa: ' + name)",
                    arg=self.company_name, timeout=15000,
                )
                page.get_by_role("link", name="Consolidación de Datos").click(timeout=10000)
                page.get_by_role("tab", name="Modelos Guardados", exact=True).click(timeout=10000)
                page.get_by_text("Modelo empresarial de repuestos", exact=True).first.wait_for(timeout=20000)
                page.locator(".registry-browser .native-data-table-row--interactive").filter(
                    has_text="Modelo empresarial de repuestos",
                ).click(timeout=10000)
                page.locator(".registry-detail h3").filter(has_text="Versión 2").first.wait_for(timeout=15000)
                if not after_restart:
                    page.get_by_role("link", name="Datos lineal").click(timeout=10000)
                    page.get_by_role("button", name="Buscar modelos", exact=False).click(timeout=15000)
                    page.locator('select[name="published-model"]').select_option(self.model_id)
                    with page.expect_response(lambda response: "/versions/2/sources" in response.url and response.status == 200):
                        page.locator('select[name="published-version"]').select_option("2")
                    page.wait_for_function(
                        "sourceId => Array.from(document.querySelector('select[name=published-source]')?.options ?? [])"
                        ".some(option => option.value === sourceId)",
                        arg=source_id, timeout=10000,
                    )
                    page.locator('select[name="published-source"]').select_option(source_id)
                    page.get_by_role("button", name="Ver muestra", exact=True).click(timeout=10000)
                    try:
                        page.get_by_text(expected_hash, exact=False).wait_for(timeout=15000)
                    except Exception as exc:
                        visible_registry = page.locator(".data-native-registry").inner_text()[:2500]
                        raise RuntimeError(
                            f"La muestra publicada no se mostró en Datos Lineal; panel={visible_registry!r}, "
                            f"page_errors={self.page_errors[:3]}, console_errors={self.console_errors[:3]}"
                        ) from exc
                    page.get_by_role("button", name="Usar en Datos Lineal", exact=True).click(timeout=10000)
                    page.get_by_text("Origen publicado:", exact=False).wait_for(timeout=20000)
                page.locator('nav.primary-nav a[href="#/dashboard"]').click(force=True, timeout=10000)
                page.locator('select[name="dashboard-source-mode"]').select_option("published")
                page.get_by_text("Constructor analítico", exact=True).wait_for(timeout=20000)
                page.locator('select[name="published-model"]').select_option(self.model_id)
                page.wait_for_function(
                    "digest => document.querySelector('.dashboard-intelligence-publication-meta')?.innerText.includes(digest)",
                    arg=dashboard_digest[:16], timeout=15000,
                )
                page.locator('select[name="measure"]').select_option("total_sales")
                page.locator('select[name="dimension"]').select_option("family")
                page.locator('select[name="visualization"]').select_option("kpi")
                page.locator('input[name="widget-title"]').fill("Ventas verificadas")
                page.get_by_role("button", name="Agregar visualización", exact=True).click(timeout=10000)
                page.get_by_role("button", name="Ejecutar dashboard", exact=True).click(timeout=10000)
                page.get_by_text("63.25", exact=True).wait_for(timeout=20000)
                page.locator(".dashboard-intelligence-result-table tbody tr").first.click(timeout=10000)
                page.get_by_text("Detalle autorizado", exact=True).wait_for(timeout=15000)
                detail_columns = page.locator('select[name="detail-columns"]')
                detail_columns.select_option(["SKU", "Amount"])
                page.get_by_role("button", name="Aplicar columnas", exact=True).click(timeout=10000)
                page.get_by_role("columnheader", name="Amount", exact=True).wait_for(timeout=15000)
                page.get_by_role("button", name="Volver a resultados", exact=True).click(timeout=10000)
                page.locator('input[name="dashboard-name"]').fill("Dashboard E2E publicado")
                page.get_by_role("button", name="Guardar dashboard", exact=True).click(timeout=10000)
                try:
                    page.get_by_text("guardado en la versión", exact=False).wait_for(timeout=15000)
                except Exception as exc:
                    visible_state = page.locator(".dashboard-intelligence-host").inner_text()[:1800]
                    body_text = page.locator("body").inner_text()[:2200]
                    source_mode_value = page.locator('select[name="dashboard-source-mode"]').input_value()
                    clear_stack = page.evaluate("window.__dashboardHostClearStack || ''")
                    raise RuntimeError(
                        "El guardado de Dashboard no concluyó en la UI: "
                        f"statuses={self.dashboard_save_statuses}, source_mode={source_mode_value!r}, "
                        f"host_count={page.locator('.dashboard-intelligence-host').count()}, "
                        f"hash={page.url.rsplit('#', 1)[-1]!r}, host={visible_state!r}, body={body_text!r}, "
                        f"clear_stack={clear_stack!r}, page_errors={self.page_errors[:3]}"
                    ) from exc
                if self.page_errors:
                    raise RuntimeError(f"Chromium registró errores de página: {self.page_errors[:5]}")
                if not self.local_config_seen:
                    raise RuntimeError("La navegación no recibió la configuración local interceptada.")
                if self.unauthorized_destinations:
                    raise RuntimeError(
                        "El navegador intentó usar destinos no autorizados: "
                        + ", ".join(sorted(self.unauthorized_destinations))
                    )
            finally:
                browser.close()

    def run(self) -> None:
        self._preflight()
        self._verify_local_stack()
        self._create_identity_and_login()
        self._start_server()
        self._login()
        api_context = self._api("GET", "/api/v1/companies/context", company_id=None).json()
        if not any(item["id"] == MAIN_COMPANY_ID for item in api_context["companies"]):
            raise RuntimeError("La cuenta Auth no recuperó la membresía local autorizada.")
        source = self._create_project_and_sources()
        self._configure_relationships(source)
        execution = self._run_pipeline(source)
        self._configure_catalog_and_model(source)
        published_one, published_two = self._save_and_publish()
        sku_source = source["Artículos"]
        preview_hash = self._consume_api(sku_source)
        dashboard_result = self._test_dashboard_api(source)
        self._open_browser(sku_source, preview_hash, dashboard_digest=dashboard_result["digest"])
        self._phase = "recuperación fría tras reinicio autorizado"
        self._stop_server()
        self._start_server()
        self._login()
        recovered = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/2").json()
        versions = self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions").json()
        if recovered["snapshot_sha256"] != published_two["snapshot_sha256"] or [item["version"] for item in versions] != [2, 1]:
            raise RuntimeError("El catálogo o las versiones no se recuperaron tras el reinicio real.")
        self._api("GET", f"/api/v1/consolidation/models/{self.model_id}/versions/1")
        self._api("GET", "/api/v1/consolidation/models", company_id=OTHER_COMPANY_ID, expected=(403, 404))
        dashboard_recovered = self._api(
            "GET", f"/api/v1/dashboard/models/{self.model_id}/versions/2",
        ).json()
        if dashboard_recovered["model"]["snapshot_sha256"] != dashboard_result["digest"]:
            raise RuntimeError("Dashboard no recuperó el mismo hash publicado tras el reinicio.")
        self._open_browser(sku_source, preview_hash, dashboard_digest=dashboard_result["digest"], after_restart=True)
        print("PASS PostgreSQL/RLS local: siete fuentes, seis relaciones, pipeline trim y regla blocking completa.")
        print("PASS Model Registry: validación, dos versiones inmutables, SHA-256, catálogo, snapshot y Data Context.")
        print("PASS Datos Lineal: preview paginado, copia derivada, consulta de registros y trazabilidad del modelo.")
        print(f"PASS Dashboard: KPI {dashboard_result['kpi']['Ventas totales']}; familia {dashboard_result['grouped']}; drill-through y configuración v{dashboard_result['version']} guardada.")
        print("Latencia API Dashboard (ms): "
              f"KPI frío/repeticiones={dashboard_result['kpi_samples_ms']}, "
              f"agrupación={dashboard_result['grouped_ms']:.2f}, "
              f"drill-through={dashboard_result['drillthrough_ms']:.2f}.")
        print("PASS Chromium autenticado antes y después de reiniciar únicamente Uvicorn 127.0.0.1:18011.")
        print(f"PASS aislamiento: empresa secundaria rechazada; proyecto sintético {self.project_id}; hosts remotos de Auth={sum(host.endswith('.supabase.co') for host in self.external_hosts)}.")
        print(f"Ejecución ETL sintética: {execution['execution_id']}; versiones {published_one['version']} y {published_two['version']}.")

    def cleanup(self) -> None:
        self._stop_server()
        if self.client:
            self.client.close()
            self.client = None
        try:
            self._psql("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename='" + self.login + "' AND pid<>pg_backend_pid();")
            statements = ["BEGIN;"]
            if self.model_id:
                statements.append(f"DELETE FROM arex_agent.published_models WHERE model_id='{self.model_id}'::uuid;")
            if self.project_id:
                statements.append(f"DELETE FROM arex_agent.consolidation_projects WHERE id='{self.project_id}'::uuid;")
            if self.owner_id:
                statements.append(f"DELETE FROM auth.users WHERE id='{self.owner_id}'::uuid;")
            statements.append(f"DROP ROLE IF EXISTS {self.login};")
            statements.append("COMMIT;")
            self._psql("\n".join(statements))
            checks = ["BEGIN TRANSACTION READ ONLY;"]
            if self.project_id:
                checks.append(f"SELECT count(*) FROM arex_agent.consolidation_projects WHERE id='{self.project_id}'::uuid;")
            if self.model_id:
                checks.append(f"SELECT count(*) FROM arex_agent.published_models WHERE model_id='{self.model_id}'::uuid;")
            if self.owner_id:
                checks.append(f"SELECT count(*) FROM auth.users WHERE id='{self.owner_id}'::uuid;")
                checks.append(f"SELECT count(*) FROM public.perfiles WHERE usuario_id='{self.owner_id}'::uuid;")
                checks.append(f"SELECT count(*) FROM public.empresa_usuarios WHERE usuario_id='{self.owner_id}'::uuid;")
            if self.login:
                checks.append(f"SELECT count(*) FROM pg_roles WHERE rolname='{self.login}';")
            hashes = sorted(self.artifact_hashes)
            if hashes:
                escaped = ",".join("'" + item + "'" for item in hashes)
                checks.append(f"SELECT count(*) FROM arex_agent.published_model_artifacts WHERE artifact_sha256 IN ({escaped});")
            checks.append(
                "SELECT count(*) FROM public.empresas WHERE id IN "
                f"('{MAIN_COMPANY_ID}'::uuid,'{OTHER_COMPANY_ID}'::uuid);"
            )
            checks.append("ROLLBACK;")
            counts = [int(value) for value in self._psql("\n".join(checks), read_only=True).splitlines()]
            if any(counts[:-1]) or counts[-1] != 2:
                raise RuntimeError("La verificación de limpieza encontró recursos residuales o empresas alteradas.")
            print("PASS limpieza: modelo, versiones, snapshots, proyecto, cuenta, membresía, login y dataset temporal eliminados.")
        except Exception as exc:
            print(f"WARNING limpieza automática incompleta ({type(exc).__name__}); conservar únicamente recursos identificados de esta certificación.")
        for key, previous in self.parent_environment.items():
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous
        self.auth_password = ""
        self.database_password = ""
        self.dsn = ""
        self.anon_key = ""
        self.access_token = ""
        print("Destinos de red de certificación (sanitizados): "
              + (", ".join(sorted(self.network_destinations)) if self.network_destinations else "ninguno"))
        if self.unauthorized_destinations:
            print("Destinos bloqueados: " + ", ".join(sorted(self.unauthorized_destinations)))


def main() -> int:
    runner = ModelRegistryCertification()
    result = 0
    try:
        runner.run()
    except Exception as exc:
        result = 1
        message = f"Model Registry local certification failed during {runner._phase}: {type(exc).__name__}: {exc}"
        for secret in (runner.auth_password, runner.database_password, runner.dsn, runner.anon_key):
            if secret:
                message = message.replace(secret, "[redacted]")
        print(message, file=sys.stderr)
    finally:
        runner.cleanup()
    return result


if __name__ == "__main__":
    raise SystemExit(main())