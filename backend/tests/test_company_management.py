from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from backend.security import get_current_user
from backend.services import companies


COMPANY_A = "11111111-1111-4111-8111-111111111111"
COMPANY_B = "22222222-2222-4222-8222-222222222222"
ADMIN_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
MEMBER_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
USER = {"id": ADMIN_ID, "access_token": "synthetic-user-token"}


@dataclass
class _Response:
    data: object


class _Query:
    def __init__(self, client: "_Client", table: str) -> None:
        self.client = client
        self.table_name = table
        self.filters: dict[str, object] = {}
        self.in_filter: tuple[str, set] | None = None

    def select(self, _columns: str) -> "_Query":
        return self

    def eq(self, column: str, value: object) -> "_Query":
        self.filters[column] = value
        return self

    def in_(self, column: str, values: list) -> "_Query":
        self.in_filter = (column, set(values))
        return self

    def order(self, _column: str) -> "_Query":
        return self

    def execute(self) -> _Response:
        self.client.table_calls.append((self.table_name, dict(self.filters)))
        source = self.client.tables.get(self.table_name, [])
        result = list(source)
        for column, value in self.filters.items():
            result = [row for row in result if row.get(column) == value]
        if self.in_filter:
            column, values = self.in_filter
            result = [row for row in result if row.get(column) in values]
        if self.table_name == "empresa_usuarios" and not self.client.admin:
            result = [row for row in result if row.get("usuario_id") == self.client.user_id]
        return _Response(result)


class _Rpc:
    def __init__(self, client: "_Client", name: str, params: dict) -> None:
        self.client = client
        self.name = name
        self.params = params

    def execute(self) -> _Response:
        self.client.rpc_calls.append((self.name, dict(self.params)))
        if self.name == "arex_usuario_actual_bloqueado":
            return _Response(self.client.blocked)
        if self.name == "obtener_contexto_usuario":
            return _Response(self.client.context)
        if self.name == "es_superadministrador":
            return _Response(self.client.owner)
        if self.name == "arex_directorio_global":
            return _Response([{"id": OTHER_ID, "memberships": [{"company": "Hidden"}], "empresa": "Hidden"}])
        if self.name == "es_admin_empresa":
            return _Response(self.params.get("p_empresa_id") in self.client.admin_companies)
        if self.name == "es_miembro_empresa":
            company_id = self.params.get("p_empresa_id")
            return _Response(company_id in self.client.admin_companies or any(
                row["empresa_id"] == company_id and row["usuario_id"] == self.client.user_id
                and row["activo"] for row in self.client.tables["empresa_usuarios"]
            ))
        if self.name == "administrar_miembro_empresa":
            if self.client.manage_error:
                raise RuntimeError(self.client.manage_error)
            return _Response(self.client.manage_result)
        raise AssertionError(f"RPC inesperada: {self.name}")


class _Client:
    def __init__(self, *, admin: bool = True, blocked: bool = False) -> None:
        self.user_id = ADMIN_ID
        self.owner = False
        self.admin = admin
        self.blocked = blocked
        self.admin_companies = {COMPANY_A} if admin else set()
        self.context = {
            "bloqueado": False,
            "membresias": [{
                "empresa_id": COMPANY_A,
                "activo": True,
                "empresa": {"id": COMPANY_A, "nombre": "AREX Test", "pais": "Chile"},
                "rol": {"codigo": "admin_empresa", "nombre": "Administrador de empresa"},
            }],
            "rol_global": None,
            "empresas": [],
        }
        self.tables = {
            "empresa_usuarios": [
                {"empresa_id": COMPANY_A, "usuario_id": ADMIN_ID, "activo": True,
                 "created_at": "2026-01-01T00:00:00Z",
                 "roles": {"codigo": "admin_empresa", "nombre": "Administrador de empresa"}},
                {"empresa_id": COMPANY_A, "usuario_id": MEMBER_ID, "activo": True,
                 "created_at": "2026-02-01T00:00:00Z",
                 "roles": {"codigo": "analista", "nombre": "Analista"}},
                {"empresa_id": COMPANY_A, "usuario_id": OTHER_ID, "activo": False,
                 "created_at": "2026-03-01T00:00:00Z",
                 "roles": {"codigo": "usuario_estandar", "nombre": "Usuario estándar"}},
                {"empresa_id": COMPANY_B, "usuario_id": MEMBER_ID, "activo": True,
                 "created_at": "2026-02-01T00:00:00Z",
                 "roles": {"codigo": "admin_empresa", "nombre": "Administrador de empresa"}},
            ],
            "perfiles": [
                {"usuario_id": ADMIN_ID, "nombre_completo": "Administradora", "email": "admin@arex.test"},
                {"usuario_id": MEMBER_ID, "nombre_completo": "Analista", "email": "member@arex.test"},
                {"usuario_id": OTHER_ID, "nombre_completo": "Inactivo", "email": "inactive@arex.test"},
            ],
        }
        self.table_calls: list[tuple[str, dict]] = []
        self.rpc_calls: list[tuple[str, dict]] = []
        self.manage_error: str | None = None
        self.manage_result = MEMBER_ID

    def table(self, name: str) -> _Query:
        return _Query(self, name)

    def rpc(self, name: str, params: dict | None = None) -> _Rpc:
        return _Rpc(self, name, params or {})


def _use_client(monkeypatch, client: _Client) -> None:
    monkeypatch.setattr(companies, "_client_for_user", lambda _token: client)


def test_context_returns_only_active_authenticated_memberships(monkeypatch) -> None:
    client = _Client()
    client.context["membresias"].append({
        "empresa_id": COMPANY_B,
        "activo": False,
        "empresa": {"id": COMPANY_B, "nombre": "Otra empresa"},
        "rol": {"codigo": "analista", "nombre": "Analista"},
    })
    _use_client(monkeypatch, client)

    result = companies.get_company_context(USER)

    assert [company["id"] for company in result["companies"]] == [COMPANY_A]
    assert result["companies"][0]["role_code"] == "admin_empresa"
    assert ("obtener_contexto_usuario", {}) in client.rpc_calls


def test_global_owner_only_sees_direct_active_membership(monkeypatch) -> None:
    client = _Client()
    client.owner = True
    client.context["rol_global"] = {"codigo": "superadmin_arex", "nombre": "Superadministrador AREX"}
    client.context["empresas"] = [{"id": COMPANY_B, "nombre": "Empresa global"}]
    _use_client(monkeypatch, client)

    result = companies.get_company_context(USER)

    assert [company["id"] for company in result["companies"]] == [COMPANY_A]
    assert result["global_role"]["codigo"] == "superadmin_arex"
    assert result["companies"][0]["role_code"] == "admin_empresa"
    with pytest.raises(companies.CompanyManagementError) as denied:
        companies.list_company_members(USER, COMPANY_B)
    assert denied.value.status_code == 403

    client.context["membresias"] = []
    assert companies.get_company_context(USER)["companies"] == []


def test_two_active_memberships_fail_closed(monkeypatch):
    client = _Client()
    client.context["membresias"].append({
        "activo": True, "empresa": {"id": COMPANY_B}, "rol": {"codigo": "analista"},
    })
    _use_client(monkeypatch, client)
    with pytest.raises(companies.CompanyManagementError) as denied:
        companies.get_company_context(USER)
    assert denied.value.status_code == 403


def test_member_listing_is_company_scoped_and_summarizes_membership_state(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    result = companies.list_company_members(USER, COMPANY_A)

    assert len(result["members"]) == 3
    assert result["summary"] == {
        "total_members": 3,
        "active_users": 2,
        "inactive_users": 1,
        "administrators": 1,
        "analysts": 1,
    }
    assert all(member["user_id"] != COMPANY_B for member in result["members"])
    assert all(call[1].get("empresa_id") == COMPANY_A for call in client.table_calls if call[0] == "empresa_usuarios")


def test_non_admin_sees_only_rls_visible_members_and_no_company_totals(monkeypatch) -> None:
    client = _Client(admin=False)
    client.admin_companies = set()
    client.context["membresias"][0]["rol"] = {"codigo": "analista", "nombre": "Analista"}
    _use_client(monkeypatch, client)

    result = companies.list_company_members(USER, COMPANY_A)

    assert result["can_manage"] is False
    assert result["summary"] is None
    assert [member["user_id"] for member in result["members"]] == [ADMIN_ID]


def test_member_listing_rejects_another_tenant_before_reading_tables(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.list_company_members(USER, COMPANY_B)

    assert error.value.status_code == 403
    assert client.table_calls == []


def test_blocked_actor_cannot_read_company_context(monkeypatch) -> None:
    client = _Client(blocked=True)
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.get_company_context(USER)

    assert error.value.status_code == 403
    assert not any(name == "obtener_contexto_usuario" for name, _ in client.rpc_calls)


def test_add_existing_user_calls_authorized_rpc_with_normalized_email(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    result = companies.add_company_member(USER, COMPANY_A, "New.User@AREX.test", "analista")

    assert result == {"user_id": MEMBER_ID, "active": True, "role_code": "analista"}
    name, params = next(call for call in client.rpc_calls if call[0] == "administrar_miembro_empresa")
    assert name == "administrar_miembro_empresa"
    assert params == {
        "p_empresa_id": COMPANY_A,
        "p_email": "new.user@arex.test",
        "p_rol_codigo": "analista",
        "p_activo": True,
    }


def test_add_rejects_duplicate_membership_without_global_email_lookup(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.add_company_member(USER, COMPANY_A, "MEMBER@AREX.TEST", "analista")

    assert error.value.status_code == 409
    assert not any(name == "administrar_miembro_empresa" for name, _ in client.rpc_calls)
    assert not any(table == "auth.users" for table, _ in client.table_calls)


def test_non_admin_cannot_add_members_or_elevate_roles(monkeypatch) -> None:
    client = _Client(admin=False)
    client.admin_companies = set()
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.add_company_member(USER, COMPANY_A, "new@arex.test", "admin_empresa")

    assert error.value.status_code == 403
    assert not any(name == "administrar_miembro_empresa" for name, _ in client.rpc_calls)


def test_blocked_target_is_rejected_by_existing_membership_rpc(monkeypatch) -> None:
    client = _Client()
    client.manage_error = "La cuenta destino está bloqueada y no puede recibir una membresía activa."
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.add_company_member(USER, COMPANY_A, "blocked@arex.test", "analista")

    assert error.value.status_code == 422
    assert "bloqueada" in error.value.detail


@pytest.mark.parametrize(("role", "active"), [("analista", True), ("admin_empresa", False)])
def test_member_role_and_active_state_are_updated_by_existing_rpc(monkeypatch, role, active) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    result = companies.update_company_member(USER, COMPANY_A, "member@arex.test", role, active)

    assert result == {"user_id": MEMBER_ID, "active": active, "role_code": role}
    assert next(params for name, params in client.rpc_calls if name == "administrar_miembro_empresa")["p_activo"] is active


def test_member_updates_reject_users_outside_the_selected_company(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.update_company_member(USER, COMPANY_A, "member@other.test", "analista", True)

    assert error.value.status_code == 404
    assert not any(name == "administrar_miembro_empresa" for name, _ in client.rpc_calls)


def test_last_administrator_remains_protected_by_the_existing_rpc(monkeypatch) -> None:
    client = _Client()
    client.manage_error = "La empresa debe conservar al menos un administrador."
    _use_client(monkeypatch, client)

    with pytest.raises(companies.CompanyManagementError) as error:
        companies.update_company_member(USER, COMPANY_A, "member@arex.test", "analista", False)

    assert error.value.status_code == 409


def test_company_api_requires_authentication() -> None:
    response = TestClient(app).get(f"/api/v1/companies/{COMPANY_A}/members")

    assert response.status_code == 401


def test_company_api_returns_forbidden_for_cross_tenant_request(monkeypatch) -> None:
    client = _Client()
    _use_client(monkeypatch, client)
    app.dependency_overrides[get_current_user] = lambda: USER
    try:
        response = TestClient(app).get(f"/api/v1/companies/{COMPANY_B}/members")
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403


@pytest.mark.parametrize("body", [
    {"email": "not-an-email", "role_code": "analista"},
    {"email": "person@arex.test", "role_code": "superadmin_arex"},
    {"email": "person@arex.test", "role_code": "analista", "extra": "forbidden"},
    {"email": "person@arex.test", "role_code": "analista", "active": False},
])
def test_company_api_rejects_invalid_email_role_and_extra_fields(body) -> None:
    app.dependency_overrides[get_current_user] = lambda: USER
    try:
        response = TestClient(app).post(f"/api/v1/companies/{COMPANY_A}/members", json=body)
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 422


def test_membership_migration_checks_blocked_users_and_preserves_unique_upsert() -> None:
    migration = Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "20261218000100_company_membership_blocked_users.sql"
    source = migration.read_text(encoding="utf-8")

    assert "public.arex_usuario_actual_bloqueado()" in source
    assert "u.banned_until > pg_catalog.statement_timestamp()" in source
    assert "u.email_confirmed_at is not null" in source
    assert "on conflict (empresa_id, usuario_id) do update" in source
    assert "La empresa debe conservar al menos un administrador." in source


def test_role_label_alone_never_grants_global_access(monkeypatch):
    client = _Client()
    client.context["rol_global"] = {"codigo": "superadmin_arex"}
    client.context["empresas"] = [{"id": COMPANY_B, "nombre": "Otra"}]
    _use_client(monkeypatch, client)
    result = companies.get_company_context(USER)
    assert result["global_role"] is None
    assert [company["id"] for company in result["companies"]] == [COMPANY_A]


@pytest.mark.parametrize("blocked", [False, True])
def test_company_admin_cannot_read_or_block_global_users(monkeypatch, blocked):
    client = _Client(blocked=blocked)
    _use_client(monkeypatch, client)
    app.dependency_overrides[get_current_user] = lambda: USER
    try:
        api = TestClient(app)
        assert api.get("/api/v1/companies/global/users").status_code == 403
        assert api.patch(f"/api/v1/companies/global/users/{MEMBER_ID}/block",
                         json={"blocked": True}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert ("arex_directorio_global", {}) not in client.rpc_calls


def test_directory_includes_new_accounts_without_membership_and_protects_owner(monkeypatch):
    client = _Client()
    client.owner = True
    _use_client(monkeypatch, client)
    app.dependency_overrides[get_current_user] = lambda: USER
    try:
        api = TestClient(app)
        result = api.get("/api/v1/companies/global/users")
        assert result.status_code == 200
        assert "no-store" in result.headers["cache-control"]
        assert result.json()["users"] == [{"id": OTHER_ID}]
        assert api.patch(f"/api/v1/companies/global/users/{ADMIN_ID}/block",
                         json={"blocked": True}).status_code == 403
        assert api.patch(f"/api/v1/companies/global/users/{MEMBER_ID}/block",
                         json={"blocked": "false"}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("blocked", [True, False])
def test_owner_block_forwards_user_session_to_existing_function(monkeypatch, blocked):
    client = _Client()
    client.owner = True
    _use_client(monkeypatch, client)
    monkeypatch.setattr(companies, "get_supabase_credentials", lambda: ("https://example.invalid", "public"))

    def post(url, *, headers, json, timeout):
        assert url == "https://example.invalid/functions/v1/swift-responder"
        assert headers == {"apikey": "public", "Authorization": "Bearer synthetic-user-token"}
        assert json == {"usuario_id": MEMBER_ID, "bloquear": blocked}
        return companies.httpx.Response(200, json={"ok": True}, request=companies.httpx.Request("POST", url))

    monkeypatch.setattr(companies.httpx, "post", post)
    assert companies.set_global_block(USER, MEMBER_ID, blocked) == {"ok": True}
