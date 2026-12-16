"""Conexiones SQL temporales y operaciones de solo lectura para relaciones."""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from threading import RLock
from time import monotonic
from typing import Iterator
from uuid import uuid4

import numpy as np
import pandas as pd
from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from database import conexion as legacy_connection
from database import relaciones as relation_logic
from database.consultas import (
    contar_registros,
    consultar_pagina,
    listar_esquemas,
    listar_tablas,
    obtener_columnas,
)
from backend.config import get_allowed_database_endpoints

CONNECTION_TTL_SECONDS = 15 * 60
MAX_ACTIVE_CONNECTIONS = 12
MAX_USER_CONNECTIONS = 3
MAX_TABLE_PREVIEW_ROWS = 100
DEFAULT_TABLE_PREVIEW_COLUMNS = 50
MAX_TABLE_PREVIEW_COLUMNS = 100
MAX_JOIN_PREVIEW_ROWS = 200
MAX_SAFE_JSON_INTEGER = 9_007_199_254_740_991


class RelatedConnectionError(RuntimeError):
    def __init__(self, detail: str, status_code: int = 404):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@dataclass
class RelatedConnection:
    connection_id: str
    owner_id: str
    motor: str
    label: str
    engine: Engine
    expires_at: float
    manual_relations: list[dict] = field(default_factory=list)
    reflected_tables: dict = field(default_factory=dict)
    catalog_cache: dict = field(default_factory=dict)
    active_requests: int = 0
    pending_delete: bool = False
    company_id: str | None = None
    lock: RLock = field(default_factory=RLock)


_connections: OrderedDict[str, RelatedConnection] = OrderedDict()
_lock = RLock()


def _dispose(connection: RelatedConnection) -> None:
    try:
        connection.engine.dispose()
    except Exception:
        pass


def _remove_expired(now: float) -> None:
    for connection_id, connection in list(_connections.items()):
        if (connection.expires_at <= now or connection.pending_delete) and connection.active_requests == 0:
            _connections.pop(connection_id, None)
            _dispose(connection)


def purge_expired_connections() -> int:
    with _lock:
        before = len(_connections)
        _remove_expired(monotonic())
        return before - len(_connections)


def _register_engine(owner_id: str, motor: str, engine: Engine, label: str, company_id=None) -> dict[str, str]:
    now = monotonic()
    with _lock:
        _remove_expired(now)
        user_connections = [item for item in _connections.values() if item.owner_id == owner_id]
        if len(_connections) >= MAX_ACTIVE_CONNECTIONS or len(user_connections) >= MAX_USER_CONNECTIONS:
            raise RelatedConnectionError("Se alcanzó el límite de conexiones temporales. Cierra una conexión e inténtalo de nuevo.", 503)
        connection_id = uuid4().hex
        connection = RelatedConnection(
            connection_id=connection_id,
            owner_id=owner_id,
            motor=motor,
            label=label[:160], company_id=company_id,
            engine=engine,
            expires_at=now + CONNECTION_TTL_SECONDS,
        )
        _connections[connection_id] = connection
    return {"connection_id": connection_id, "motor": motor, "label": connection.label}


def register_test_engine(owner_id: str, engine: Engine, label: str = "SQLite de prueba") -> str:
    """Registra un motor de prueba; no está expuesto como endpoint público."""
    return _register_engine(owner_id, "SQLite", engine, label)["connection_id"]


def create_connection(owner_id: str, payload) -> dict[str, str]:
    """Prueba y registra una conexión sin devolver ni persistir sus credenciales."""
    allowed_endpoints = get_allowed_database_endpoints()
    normalized_host = payload.host.rstrip(".").casefold()
    if not allowed_endpoints:
        raise RelatedConnectionError("El backend aún no tiene configurada AREX_DB_ENDPOINT_ALLOWLIST.", 503)
    if (normalized_host, payload.port) not in allowed_endpoints:
        raise RelatedConnectionError("El servidor y puerto indicados no están autorizados por el backend.", 403)
    try:
        engine = legacy_connection.crear_engine(
            payload.motor,
            payload.host,
            payload.port,
            payload.database,
            payload.username,
            payload.password.get_secret_value(),
            payload.extra,
            pool_size=1,
            max_overflow=1,
            pool_timeout=10,
        )
    except Exception as exc:
        detail = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else "No está disponible el controlador SQL solicitado."
        raise RelatedConnectionError(detail, 422) from exc

    try:
        legacy_connection.probar_engine(engine)
        return _register_engine(owner_id, payload.motor, engine, f"{payload.motor} · {payload.database}", payload.company_id)
    except RelatedConnectionError:
        _dispose(RelatedConnection("", owner_id, payload.motor, "", engine, 0))
        raise
    except Exception as exc:
        _dispose(RelatedConnection("", owner_id, payload.motor, "", engine, 0))
        raise RelatedConnectionError(
            "No se pudo establecer la conexión. Verifica servidor, puerto, base de datos, credenciales y controlador.",
            422,
        ) from exc


@contextmanager
def access_connection(connection_id: str, owner_id: str) -> Iterator[RelatedConnection]:
    now = monotonic()
    with _lock:
        _remove_expired(now)
        connection = _connections.get(connection_id)
        if connection is None or connection.owner_id != owner_id or connection.pending_delete:
            raise RelatedConnectionError("La conexión no existe, venció o no pertenece a esta cuenta.")
        connection.active_requests += 1
        connection.expires_at = now + CONNECTION_TTL_SECONDS
        _connections.move_to_end(connection_id)
    try:
        yield connection
    finally:
        dispose = False
        with _lock:
            connection.active_requests = max(connection.active_requests - 1, 0)
            if connection.pending_delete and connection.active_requests == 0:
                if _connections.get(connection_id) is connection:
                    _connections.pop(connection_id, None)
                    dispose = True
            else:
                connection.expires_at = monotonic() + CONNECTION_TTL_SECONDS
        if dispose:
            _dispose(connection)


def list_connections(owner_id: str) -> list[dict[str, str]]:
    with _lock:
        _remove_expired(monotonic())
        return [
            {"connection_id": item.connection_id, "motor": item.motor, "label": item.label}
            for item in _connections.values()
            if item.owner_id == owner_id and not item.pending_delete
        ]


def delete_connection(connection_id: str, owner_id: str) -> None:
    with _lock:
        _remove_expired(monotonic())
        connection = _connections.get(connection_id)
        if connection is None or connection.owner_id != owner_id:
            raise RelatedConnectionError("La conexión no existe, venció o no pertenece a esta cuenta.")
        if connection.active_requests:
            raise RelatedConnectionError("La conexión está procesando una consulta; vuelve a intentarlo en unos segundos.", 409)
        _connections.pop(connection_id, None)
    _dispose(connection)


def delete_owner_connections(owner_id: str) -> int:
    """Dispose de los motores SQL propios al cerrar sesión, tras terminar consultas activas."""
    dispose = []
    with _lock:
        targets = [item for item in _connections.values() if item.owner_id == owner_id]
        for connection in targets:
            if connection.active_requests:
                connection.pending_delete = True
            else:
                _connections.pop(connection.connection_id, None)
                dispose.append(connection)
    for connection in dispose:
        _dispose(connection)
    return len(targets)


def relation_id(relation: dict) -> str:
    signature = repr(relation_logic.firma(relation)).encode("utf-8")
    return hashlib.sha256(signature).hexdigest()[:24]


def _normal_schema(engine: Engine, schema: str | None, schemas: list[str] | None = None) -> str | None:
    default = relation_logic.esquema_defecto(engine)
    if schema in (None, "", "(predeterminado)", default):
        return None
    if schemas is not None and schema not in schemas:
        raise ValueError("El esquema seleccionado no existe en esta conexión.")
    return schema


def _catalog(connection: RelatedConnection, schema: str | None) -> dict:
    engine = connection.engine
    schemas = listar_esquemas(engine)
    normalized_schema = _normal_schema(engine, schema, schemas)
    cached = connection.catalog_cache.get(normalized_schema)
    if cached and cached[0] > monotonic():
        return cached[1]
    tables = listar_tablas(engine, normalized_schema)
    views = set(inspect(engine).get_view_names(schema=normalized_schema))

    try:
        declared = relation_logic.detectar_relaciones(engine, normalized_schema)
        detection_error = None
    except Exception:
        declared = []
        detection_error = "No se pudieron leer las claves foráneas con los permisos disponibles."

    with connection.lock:
        manual = [
            item.copy()
            for item in connection.manual_relations
            if item.get("esq_o") == normalized_schema and item.get("esq_d") == normalized_schema
        ]
    known = {relation_logic.firma(item) for item in declared}
    relations = declared + [item for item in manual if relation_logic.firma(item) not in known]
    relations = [{**item, "id": relation_id(item)} for item in relations]
    result = {
        "connection_id": connection.connection_id,
        "motor": connection.motor,
        "label": connection.label,
        "schema": normalized_schema,
        "schemas": schemas,
        "tables": [{"name": name, "kind": "view" if name in views else "table"} for name in tables],
        "relations": relations,
        "foreign_key_error": detection_error,
        "table_count": len(tables),
        "declared_count": sum(item.get("origen") == "declarada" for item in relations),
        "manual_count": sum(item.get("origen") == "manual" for item in relations),
    }
    connection.catalog_cache[normalized_schema] = (monotonic() + 30, result)
    return result


def get_catalog(connection_id: str, owner_id: str, schema: str | None = None) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        return _catalog(connection, schema)


def refresh_catalog(connection_id: str, owner_id: str, schema: str | None = None) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        with connection.lock:
            connection.catalog_cache.clear()
            connection.reflected_tables.clear()
        return _catalog(connection, schema)


def get_table_columns(connection_id: str, owner_id: str, table: str, schema: str | None = None) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, schema)
        if table not in {item["name"] for item in catalog["tables"]}:
            raise ValueError("La tabla indicada no existe en el esquema seleccionado.")
        columns = obtener_columnas(connection.engine, table, catalog["schema"])
        return {"table": table, "schema": catalog["schema"], "columns": json.loads(columns.to_json(orient="records"))}


def _json_records(dataframe: pd.DataFrame) -> list[dict]:
    def serialize(value):
        if value is None:
            return None
        if isinstance(value, (pd.Timestamp, datetime, date, time)):
            return None if pd.isna(value) else value.isoformat()
        if isinstance(value, (np.bool_, bool)):
            return bool(value)
        if isinstance(value, (np.integer, int)):
            number = int(value)
            return str(number) if abs(number) > MAX_SAFE_JSON_INTEGER else number
        if isinstance(value, (np.floating, float)):
            number = float(value)
            return number if np.isfinite(number) else None
        if isinstance(value, Decimal):
            return str(value)
        try:
            missing = pd.isna(value)
            if isinstance(missing, (bool, np.bool_)) and missing:
                return None
        except (TypeError, ValueError):
            pass
        if isinstance(value, (str, bool, list, dict)):
            return value
        return str(value)

    return [{str(column): serialize(value) for column, value in row.items()} for row in dataframe.to_dict(orient="records")]


def get_table_rows(
    connection_id: str,
    owner_id: str,
    table: str,
    schema: str | None = None,
    search: str = "",
    page: int = 1,
    page_size: int = 25,
    columns: list[str] | None = None,
) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, schema)
        if table not in {item["name"] for item in catalog["tables"]}:
            raise ValueError("La tabla indicada no existe en el esquema seleccionado.")
        available_columns = obtener_columnas(connection.engine, table, catalog["schema"])["Columna"].tolist()
        if columns is not None and not set(columns).issubset(available_columns):
            raise ValueError("Una o más columnas solicitadas no pertenecen a la tabla seleccionada.")
        selected_columns = columns if columns is not None else available_columns[:DEFAULT_TABLE_PREVIEW_COLUMNS]
        if len(selected_columns) > MAX_TABLE_PREVIEW_COLUMNS:
            raise ValueError(f"Selecciona como máximo {MAX_TABLE_PREVIEW_COLUMNS} columnas por consulta.")
        total_rows = contar_registros(connection.engine, table, catalog["schema"], buscar=search)
        dataframe = consultar_pagina(
            connection.engine,
            table,
            catalog["schema"],
            pagina=page,
            tamano=page_size,
            buscar=search,
            columnas=selected_columns,
        )
        total_pages = (total_rows + page_size - 1) // page_size
        return {
            "table": table,
            "schema": catalog["schema"],
            "records": _json_records(dataframe),
            "columns": [str(column) for column in dataframe.columns],
            "total_rows": total_rows,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "search": search,
        }


def query_table_for_analysis(
    connection_id: str,
    owner_id: str,
    table: str,
    schema: str | None = None,
    columns: list[str] | None = None,
    order_column: str | None = None,
    limit: int = 5_000,
) -> tuple[pd.DataFrame, bool, str]:
    """Lee una muestra acotada de una tabla validada, sin aceptar SQL del cliente."""
    if not 1 <= limit <= 5_000:
        raise ValueError("El análisis SQL admite como máximo 5.000 filas por consulta.")
    with access_connection(connection_id, owner_id) as connection:
        schemas = listar_esquemas(connection.engine)
        normalized_schema = _normal_schema(connection.engine, schema, schemas)
        if table not in listar_tablas(connection.engine, normalized_schema):
            raise ValueError("La tabla indicada no existe en el esquema seleccionado.")
        available_columns = obtener_columnas(connection.engine, table, normalized_schema)["Columna"].tolist()
        selected_columns = columns if columns is not None else available_columns[:MAX_TABLE_PREVIEW_COLUMNS]
        if not selected_columns or len(selected_columns) > MAX_TABLE_PREVIEW_COLUMNS:
            raise ValueError(f"Selecciona entre una y {MAX_TABLE_PREVIEW_COLUMNS} columnas para consultar.")
        if len(set(selected_columns)) != len(selected_columns) or not set(selected_columns).issubset(available_columns):
            raise ValueError("Una o más columnas solicitadas no pertenecen a la tabla seleccionada.")
        if order_column is not None and order_column not in selected_columns:
            raise ValueError("La columna de orden debe pertenecer a la selección.")

        dataframe = consultar_pagina(
            connection.engine,
            table,
            normalized_schema,
            pagina=1,
            tamano=limit + 1,
            ordenar=order_column,
            descendente=True,
            columnas=selected_columns,
        )
        more_rows = len(dataframe) > limit
        return dataframe.head(limit), more_rows, f"{connection.label} · {table}"


def navigate_related(
    connection_id: str,
    owner_id: str,
    table: str,
    filters: dict,
    schema: str | None = None,
) -> dict:
    if not filters or len(filters) > 8:
        raise ValueError("La navegación requiere entre una y ocho columnas llave.")
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, schema)
        if table not in {item["name"] for item in catalog["tables"]}:
            raise ValueError("La tabla indicada no existe en el esquema seleccionado.")
        column_names = set(obtener_columnas(connection.engine, table, catalog["schema"])["Columna"].tolist())
        if not set(filters).issubset(column_names):
            raise ValueError("Uno o más filtros no pertenecen a la tabla seleccionada.")
        dataframe = relation_logic.consultar_exacto(
            connection.engine,
            table,
            catalog["schema"],
            filters,
            MAX_TABLE_PREVIEW_ROWS,
            connection.reflected_tables,
        )
        return {
            "table": table,
            "schema": catalog["schema"],
            "filters": filters,
            "records": _json_records(dataframe),
            "columns": [str(column) for column in dataframe.columns],
            "limit": MAX_TABLE_PREVIEW_ROWS,
        }


def get_suggestions(connection_id: str, owner_id: str, schema: str | None = None) -> list[dict]:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, schema)
        relations = [{key: value for key, value in item.items() if key != "id"} for item in catalog["relations"]]
        suggestions = relation_logic.sugerir_relaciones(connection.engine, catalog["schema"], relations)
        return [{**item, "id": relation_id(item)} for item in suggestions]


def add_manual_relation(connection_id: str, owner_id: str, payload) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, payload.schema_name)
        table_names = {item["name"] for item in catalog["tables"]}
        if payload.source_table not in table_names or payload.target_table not in table_names:
            raise ValueError("Las tablas origen y destino deben existir en el esquema seleccionado.")
        if len(payload.source_columns) != len(payload.target_columns):
            raise ValueError("Selecciona el mismo número de columnas en origen y destino.")
        if len(set(payload.source_columns)) != len(payload.source_columns) or len(set(payload.target_columns)) != len(payload.target_columns):
            raise ValueError("No repitas columnas dentro de una relación.")

        source_columns = set(obtener_columnas(connection.engine, payload.source_table, catalog["schema"])["Columna"])
        target_columns = set(obtener_columnas(connection.engine, payload.target_table, catalog["schema"])["Columna"])
        if not set(payload.source_columns).issubset(source_columns) or not set(payload.target_columns).issubset(target_columns):
            raise ValueError("Una o más columnas no pertenecen a la tabla seleccionada.")

        relation = relation_logic.nueva_relacion(
            catalog["schema"], payload.source_table, payload.source_columns,
            catalog["schema"], payload.target_table, payload.target_columns,
            "manual", payload.cardinality, payload.name,
        )
        signatures = {relation_logic.firma(item) for item in catalog["relations"]}
        if relation_logic.firma(relation) in signatures:
            raise ValueError("Esa relación ya existe.")
        with connection.lock:
            connection.manual_relations.append(relation)
            connection.catalog_cache.pop(catalog["schema"], None)
        return {**relation, "id": relation_id(relation)}


def delete_manual_relation(connection_id: str, owner_id: str, relation_key: str, schema: str | None = None) -> None:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, schema)
        with connection.lock:
            for index, relation in enumerate(connection.manual_relations):
                if relation.get("esq_o") == catalog["schema"] and relation.get("esq_d") == catalog["schema"] and relation_id(relation) == relation_key:
                    connection.manual_relations.pop(index)
                    connection.catalog_cache.pop(catalog["schema"], None)
                    return
        raise ValueError("Solo puedes eliminar relaciones manuales de esta conexión.")


def preview_join(connection_id: str, owner_id: str, payload) -> dict:
    with access_connection(connection_id, owner_id) as connection:
        catalog = _catalog(connection, payload.schema_name)
        schema = catalog["schema"]
        table_names = {item["name"] for item in catalog["tables"]}
        if payload.table not in table_names:
            raise ValueError("La tabla base no existe en el esquema seleccionado.")
        base_columns_available = set(obtener_columnas(connection.engine, payload.table, schema)["Columna"])
        if not set(payload.columns).issubset(base_columns_available):
            raise ValueError("Una o más columnas base no pertenecen a la tabla seleccionada.")
        if len({item.relation_id for item in payload.joins}) != len(payload.joins):
            raise ValueError("No repitas una relación en la unión.")

        relations = [{key: value for key, value in item.items() if key != "id"} for item in catalog["relations"]]
        links = relation_logic.enlaces_de(payload.table, schema, relations)
        selected = {relation_id(item["rel"]): item for item in links}
        joins = []
        for selection in payload.joins:
            link = selected.get(selection.relation_id)
            if link is None:
                raise ValueError("Una relación seleccionada ya no está disponible para esta tabla.")
            target_table = link["otra_tab"]
            if target_table not in set(listar_tablas(connection.engine, link["otra_esq"])):
                raise ValueError("La tabla relacionada no está disponible en su esquema.")
            target_columns = set(obtener_columnas(connection.engine, target_table, link["otra_esq"])["Columna"])
            if not set(selection.columns).issubset(target_columns):
                raise ValueError("Una o más columnas de la unión no pertenecen a la tabla relacionada.")
            if not set(selection.aggregations).issubset(selection.columns):
                raise ValueError("Las agregaciones solo pueden aplicarse a las columnas seleccionadas.")
            if any(value not in relation_logic.AGREGACIONES for value in selection.aggregations.values()):
                raise ValueError("Una función de agregación seleccionada no es válida.")
            if selection.aggregations and not link["uno_a_muchos"]:
                raise ValueError("La agregación solo se admite para relaciones de uno a muchos.")
            joins.append({
                "otra_esq": link["otra_esq"],
                "otra_tab": target_table,
                "cols_base": link["cols_base"],
                "cols_otra": link["cols_otra"],
                "tipo": selection.join_type,
                "columnas": selection.columns,
                "agregar": selection.aggregations or None,
            })

        base = {"esquema": schema, "tabla": payload.table, "columnas": payload.columns}
        dataframe = relation_logic.ejecutar_union(
            connection.engine,
            base,
            joins,
            MAX_JOIN_PREVIEW_ROWS,
            connection.reflected_tables,
        )
        total_rows = relation_logic.contar_union(connection.engine, base, joins, connection.reflected_tables)
        base_rows = contar_registros(connection.engine, payload.table, schema)
        statement = relation_logic.sql_union(connection.engine, base, joins, MAX_JOIN_PREVIEW_ROWS, connection.reflected_tables)
        return {
            "table": payload.table,
            "records": _json_records(dataframe),
            "columns": [str(column) for column in dataframe.columns],
            "preview_limit": MAX_JOIN_PREVIEW_ROWS,
            "total_rows": total_rows,
            "base_rows": base_rows,
            "sql": statement,
            "row_limit": relation_logic.MAX_FILAS_UNION,
        }