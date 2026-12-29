"""Planificación y ejecución segura de consultas semánticas sobre DataFrames autorizados."""

from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import math
import re
from time import perf_counter
from typing import Any, Callable
from threading import BoundedSemaphore

import numpy as np
import pandas as pd

from backend.config import get_analytics_max_concurrent_queries
from . import cache
from .adapters import PANDAS_ADAPTER
from .expressions import (
    AnalyticsExpressionError,
    coerce_numeric_series,
    evaluate_expression,
    numeric_aggregate_columns,
    validate_expression,
)
from .temporal import TemporalConfigurationError, comparison_window, period_window

MAX_QUERY_ROWS = 1_000_000
MAX_QUERY_MEMORY_BYTES = 128 * 1024 * 1024
MAX_QUERY_GROUPS = 10_000
MAX_QUERY_TABLES = 12
_QUERY_SLOTS = BoundedSemaphore(get_analytics_max_concurrent_queries())


class AnalyticsQueryError(ValueError):
    """Consulta semántica inválida, ambigua o fuera de los límites seguros."""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


@contextmanager
def query_slot():
    """Admite una cantidad acotada de consultas API simultáneas por proceso."""
    if not _QUERY_SLOTS.acquire(blocking=False):
        raise AnalyticsQueryError("El motor analítico alcanzó su concurrencia local; inténtalo nuevamente.", 429)
    try:
        yield
    finally:
        _QUERY_SLOTS.release()


def _source_frame(source_loader: Callable[[str], pd.DataFrame], source_id: str) -> pd.DataFrame:
    frame = source_loader(source_id)
    if not isinstance(frame, pd.DataFrame) or not frame.columns.is_unique:
        raise AnalyticsQueryError("Una fuente no tiene una estructura tabular analizable.", 422)
    if len(frame) > MAX_QUERY_ROWS:
        raise AnalyticsQueryError(f"La fuente supera el límite analítico de {MAX_QUERY_ROWS:,} filas.", 413)
    return frame


def _unique_path(start: str, target: str, relationships: list[dict], tables: dict[str, dict]) -> list[tuple[str, str, dict]]:
    if start == target:
        return []
    graph: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    if tables.get(target, {}).get("classification") in {"fact", "transactional"} and target != start:
        raise AnalyticsQueryError("No se utilizan otras tablas de hechos como dimensiones de una consulta.")
    usable_cards = {"1:1", "1:N", "N:1"}
    for relation in relationships:
        if relation.get("status") != "confirmed" or relation.get("cardinality") not in usable_cards:
            continue
        if relation.get("filter_direction", "single") == "none":
            continue
        left, right = relation.get("source_id"), relation.get("target_id")
        if left not in tables or right not in tables:
            continue
        if not relation.get("source_columns") or len(relation.get("source_columns", [])) != len(relation.get("target_columns", [])):
            continue
        # La búsqueda parte del hecho, en sentido inverso a la propagación del filtro.
        # Para 1:1 single el Modelador propaga exclusivamente de origen a destino.
        if relation["cardinality"] != "1:1" or relation.get("filter_direction") == "both":
            graph[left].append((right, relation))
        graph[right].append((left, relation))

    paths: list[list[tuple[str, str, dict]]] = []
    explored = 0

    def walk(current: str, visited: set[str], path: list[tuple[str, str, dict]]) -> None:
        nonlocal explored
        explored += 1
        if explored > 10_000:
            raise AnalyticsQueryError("El grafo de relaciones es demasiado complejo para resolver una ruta segura.", 413)
        if len(paths) > 1:
            return
        if current == target:
            paths.append(path.copy())
            return
        for neighbour, relation in graph.get(current, []):
            if neighbour not in visited:
                walk(neighbour, visited | {neighbour}, [*path, (current, neighbour, relation)])

    walk(start, {start}, [])
    if len(paths) > 1:
        raise AnalyticsQueryError("Hay más de una ruta de relaciones entre la tabla de hechos y una dimensión; resuelve la ambigüedad en el Modelador.")
    if not paths:
        raise AnalyticsQueryError("No existe una ruta de filtrado confirmada y ejecutable para una dimensión solicitada.")
    if len(paths[0]) > MAX_QUERY_TABLES:
        raise AnalyticsQueryError("La ruta de relaciones supera el límite de tablas de una consulta.", 413)
    for current, neighbour, relation in paths[0]:
        cardinality = relation["cardinality"]
        if current == relation["source_id"]:
            valid_orientation = cardinality in {"N:1", "1:1"}
        else:
            valid_orientation = cardinality in {"1:N", "1:1"}
        if not valid_orientation:
            raise AnalyticsQueryError("La cardinalidad declarada no permite propagar filtros desde la dimensión hacia el hecho.")
        if relation.get("filter_direction", "single") not in {"single", "both"}:
            raise AnalyticsQueryError("La relación no está habilitada para propagación analítica.")
        if relation.get("filter_direction") == "both" and relation.get("cardinality") != "1:1":
            raise AnalyticsQueryError("La propagación bidireccional solo se admite para relaciones 1:1.")
    return paths[0]


def build_query_plan(catalog: dict, relationships: list[dict], sources: list[dict], request: dict) -> dict:
    source_by_id = {str(item["source_id"]): item for item in sources}
    dimension_by_id = {item["dimension_id"]: item for item in catalog.get("dimensions", [])}
    measure_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}
    measure_ids = request.get("measure_ids", [])
    dimension_ids = list(request.get("dimension_ids", []))
    rolling = request.get("rolling_window")
    if request.get("share_scope"):
        if request["share_scope"] not in {"general", "filtered", "parent"}:
            raise AnalyticsQueryError("El contexto de participación no es válido.")
        if request.get("share_measure_id") and request["share_measure_id"] not in measure_ids:
            raise AnalyticsQueryError("La medida de participación debe estar incluida en la consulta.")
        if rolling:
            raise AnalyticsQueryError("Desactiva la ventana móvil para calcular participación del período.")
    if rolling:
        if request.get("time_context"):
            raise AnalyticsQueryError("Una consulta no puede combinar rolling_window y time_context.")
        rolling_dimension = dimension_by_id.get(rolling.get("dimension_id"))
        if rolling_dimension is None or rolling_dimension.get("data_type") not in {"date", "datetime", "timestamp"}:
            raise AnalyticsQueryError("La ventana móvil requiere una dimensión tipada como fecha.")
        if rolling_dimension["dimension_id"] not in dimension_ids:
            dimension_ids.append(rolling_dimension["dimension_id"])
        if len(dimension_ids) > 10:
            raise AnalyticsQueryError("La dimensión temporal excede el límite de diez dimensiones.", 413)
        if request.get("include_subtotals") or request.get("matrix"):
            raise AnalyticsQueryError("Las ventanas móviles no admiten subtotales o matriz en esta versión.")
        try:
            date.fromisoformat(str(rolling.get("as_of", ""))[:10])
            window_size = int(rolling.get("window_size", 3))
        except (TypeError, ValueError) as exc:
            raise AnalyticsQueryError("La fecha de corte o tamaño de la ventana móvil no es válido.") from exc
        if not 1 <= window_size <= 366:
            raise AnalyticsQueryError("El tamaño de la ventana debe estar entre uno y 366 períodos.")
    drill_context = request.get("drill_context")
    if drill_context:
        hierarchy = next((item for item in catalog.get("hierarchies", []) if item.get("hierarchy_id") == drill_context.get("hierarchy_id")), None)
        levels = hierarchy.get("levels", []) if hierarchy else []
        level_index = int(drill_context.get("level_index", -1))
        path_values = drill_context.get("path", [])
        if (not hierarchy or level_index >= len(levels) or level_index < 0 or len(path_values) != level_index
                or any(level not in dimension_by_id for level in levels)):
            raise AnalyticsQueryError("La ruta de navegación no coincide con una jerarquía semántica disponible.")
        current_level_id = levels[level_index]
        if current_level_id not in dimension_ids:
            dimension_ids = [*dimension_ids, current_level_id]
        if len(dimension_ids) > 10:
            raise AnalyticsQueryError("La navegación jerárquica supera el límite de dimensiones.", 413)
        hierarchy_filters = [
            {"dimension_id": levels[index], "operator": "eq", "value": value}
            for index, value in enumerate(path_values)
        ]
        request = {**request, "dimension_ids": dimension_ids, "filters": [*request.get("filters", []), *hierarchy_filters]}
    if not measure_ids or len(measure_ids) > 20 or len(set(measure_ids)) != len(measure_ids):
        raise AnalyticsQueryError("Selecciona entre una y veinte medidas únicas.")
    if len(dimension_ids) > 10 or len(set(dimension_ids)) != len(dimension_ids):
        raise AnalyticsQueryError("Selecciona como máximo diez dimensiones únicas.")
    matrix = request.get("matrix")
    if matrix and (
        (matrix.get("column_dimension_id") and matrix.get("column_dimension_id") not in dimension_ids)
        or (matrix.get("measure_id") and matrix.get("measure_id") not in measure_ids)
    ):
        raise AnalyticsQueryError("La matriz debe usar una dimensión y una medida incluidas en la consulta.")
    visualization = request.get("visualization") or {"type": "table", "trend_direction": "neutral"}
    visualization_type = visualization.get("type", "table")
    if visualization_type == "matrix" and not matrix:
        raise AnalyticsQueryError("La visualización matricial necesita una configuración de matriz.")
    if visualization.get("dimension_id") and visualization["dimension_id"] not in dimension_ids:
        raise AnalyticsQueryError("La visualización solicita una dimensión que no está en la consulta.")
    if visualization.get("measure_id") and visualization["measure_id"] not in measure_ids:
        raise AnalyticsQueryError("La visualización solicita una medida que no está en la consulta.")
    if visualization_type == "stacked_bar":
        requested_visual_measures = [measure_by_id.get(identifier) for identifier in measure_ids]
        units = {(item.get("unit", ""), item.get("currency", "")) for item in requested_visual_measures if item}
        if len(units) > 1:
            raise AnalyticsQueryError("No se apilan medidas con unidades o monedas incompatibles.")
    measures: list[dict] = []
    for identifier in measure_ids:
        measure = measure_by_id.get(identifier)
        if measure is None or measure.get("active") is not True:
            raise AnalyticsQueryError("Una medida solicitada no existe o está inactiva.")
        measures.append(measure)
    measure_closure: dict[str, dict] = {}

    def add_measure_dependencies(measure: dict) -> None:
        identifier = measure["measure_id"]
        if identifier in measure_closure:
            return
        measure_closure[identifier] = measure
        for dependency_id in measure.get("dependencies", []):
            dependency = measure_by_id.get(dependency_id)
            if dependency is None or dependency.get("active") is not True:
                raise AnalyticsQueryError("Una medida depende de otra medida que no existe o está inactiva.")
            add_measure_dependencies(dependency)

    for measure in measures:
        add_measure_dependencies(measure)
    scope_by_id: dict[str, set[str]] = {}

    def measure_scope(identifier: str, visiting: set[str] | None = None) -> set[str]:
        if identifier in scope_by_id:
            return scope_by_id[identifier]
        visiting = visiting or set()
        if identifier in visiting:
            raise AnalyticsQueryError("Se detectó una dependencia circular entre medidas.")
        definition = measure_by_id[identifier]
        scope = {definition["source_id"]}
        for dependency_id in definition.get("dependencies", []):
            scope.update(measure_scope(dependency_id, visiting | {identifier}))
        scope_by_id[identifier] = scope
        return scope

    for identifier in measure_closure:
        measure_scope(identifier)
    source_local_measures = [
        item for identifier, item in measure_closure.items()
        if scope_by_id[identifier] == {item["source_id"]}
    ]
    fact_ids = {item["source_id"] for item in source_local_measures}
    requested_fact = request.get("fact_source_id")
    if requested_fact and requested_fact not in fact_ids:
        raise AnalyticsQueryError("La tabla de hechos seleccionada no contiene las medidas solicitadas.")
    if len(fact_ids) > 1:
        if requested_fact:
            raise AnalyticsQueryError("Para combinar medidas de varios hechos no selecciones un hecho único; las medidas se agregan por separado.")
        for identifier in measure_ids:
            if len(scope_by_id[identifier]) > 1:
                try:
                    parsed = validate_expression(measure_by_id[identifier]["expression"], source_by_id[measure_by_id[identifier]["source_id"]].get("columns", []), measure_by_id)
                except (KeyError, AnalyticsExpressionError) as exc:
                    raise AnalyticsQueryError(f"La medida compuesta «{measure_by_id[identifier]['name']}» no es válida.") from exc
                if parsed["columns"]:
                    raise AnalyticsQueryError("Una medida que combina hechos solo puede calcularse con expresiones escalares sobre medidas agregadas, no columnas de fila.")
        fact_plans = []
        for fact_source_id in sorted(fact_ids):
            fact_measure_ids = [item["measure_id"] for item in source_local_measures if item["source_id"] == fact_source_id]
            fact_request = {**request, "fact_source_id": fact_source_id, "measure_ids": fact_measure_ids,
                            "share_scope": None, "share_measure_id": None,
                            "matrix": None, "visualization": {"type": "table"}, "include_subtotals": False}
            fact_plans.append({**build_query_plan(catalog, relationships, sources, fact_request), "measure_ids": fact_measure_ids})
        return {
            "fact_source_id": None,
            "fact_source_ids": sorted(fact_ids),
            "fact_plans": fact_plans,
            "composition_measure_ids": [identifier for identifier in measure_ids if len(scope_by_id[identifier]) > 1],
            "engine": "pandas",
            "dimensions": [
                {"dimension_id": item["dimension_id"], "name": item["name"], "source_id": item["source_id"],
                 "column": item["column"], "key_column": item.get("key_column") or item["column"]}
                for item in (dimension_by_id.get(identifier) for identifier in dimension_ids) if item is not None
            ],
            "measures": [{"measure_id": item["measure_id"], "name": item["name"], "source_id": item["source_id"]} for item in measures],
            "execution_strategy": "independent_fact_aggregations",
            "filters": deepcopy(request.get("filters", [])),
            "drill_context": deepcopy(drill_context),
            "visualization": deepcopy(visualization),
            "diagnostics": [
                "Cada hecho se filtra y agrega independientemente mediante dimensiones conformadas; no se ejecutan joins entre hechos.",
                "Los grupos sin observaciones en un hecho se devuelven como nulos, no como cero.",
            ],
        }
    if len(fact_ids) != 1:
        raise AnalyticsQueryError("No se pudo determinar una tabla de hechos única para las medidas.")
    fact_id = next(iter(fact_ids))
    if fact_id not in source_by_id:
        raise AnalyticsQueryError("La tabla de hechos no pertenece a este proyecto.")
    semi_measures = [item for item in measure_closure.values() if item.get("aggregation_type") == "semi_additive"]
    dimensions: list[dict] = []
    for identifier in dimension_ids:
        dimension = dimension_by_id.get(identifier)
        if dimension is None:
            raise AnalyticsQueryError("Una dimensión solicitada no existe en el catálogo.")
        dimensions.append(dimension)
    filters = request.get("filters", [])
    if len(filters) > 20:
        raise AnalyticsQueryError("Una consulta admite hasta veinte filtros.", 413)
    filter_dimensions = []
    for item in filters:
        dimension = dimension_by_id.get(item.get("dimension_id"))
        if dimension is None:
            raise AnalyticsQueryError("Un filtro referencia una dimensión desconocida.")
        filter_dimensions.append(dimension)
    for measure in semi_measures:
        config = measure.get("semi_additive")
        if not config:
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» requiere una política explícita de snapshots.")
        requested_dimension_ids = {item["dimension_id"] for item in dimensions}
        if rolling and config.get("temporal_dimension_id") == rolling.get("dimension_id"):
            requested_dimension_ids.discard(config["temporal_dimension_id"])
        allowed_dimension_ids = set(config.get("additive_dimension_ids", [])) | set(config.get("entity_dimension_ids", []))
        if not requested_dimension_ids.issubset(allowed_dimension_ids):
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» no permite agregarse por todas las dimensiones seleccionadas.")
        required_ids = [config.get("temporal_dimension_id"), *config.get("entity_dimension_ids", [])]
        for identifier in required_ids:
            dimension = dimension_by_id.get(identifier)
            if dimension is None:
                raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» referencia una dimensión no disponible.")
            if dimension not in filter_dimensions:
                filter_dimensions.append(dimension)
    allowed_sort_fields = {item["name"] for item in dimensions} | {item["name"] for item in measures}
    sort_by = request.get("sort_by", [])
    if len(sort_by) > 5 or any(
        item.get("field") not in allowed_sort_fields or item.get("direction") not in {"asc", "desc"}
        for item in sort_by
    ):
        raise AnalyticsQueryError("El ordenamiento solicita un campo o dirección no permitidos.")
    temporal = request.get("time_context")
    if temporal:
        temporal_dimension = dimension_by_id.get(temporal.get("dimension_id"))
        if temporal_dimension is None or temporal_dimension.get("data_type") not in {"date", "datetime", "timestamp"}:
            raise AnalyticsQueryError("La ventana temporal requiere una dimensión tipada explícitamente como fecha.")
        if any(item.get("dimension_id") == temporal["dimension_id"] for item in request.get("filters", [])):
            raise AnalyticsQueryError("No combines un filtro manual sobre la dimensión temporal con time_context; usa una sola ventana temporal para mantener válida la comparación.")
        try:
            window = period_window(
                temporal["operation"], temporal["as_of"],
                fiscal_start_month=int((catalog.get("calendar") or {}).get("fiscal_start_month", 1)),
                count=int(temporal.get("count", 1)),
            )
            comparison = temporal.get("comparison")
            comparison = comparison_window(
                window,
                comparison,
                operation=temporal["operation"],
                mode=temporal.get("comparison_mode", "equivalent_to_date"),
                fiscal_start_month=int((catalog.get("calendar") or {}).get("fiscal_start_month", 1)),
            ) if comparison else None
        except (KeyError, TypeError, ValueError, TemporalConfigurationError) as exc:
            raise AnalyticsQueryError(str(exc)) from exc
        if temporal_dimension not in dimensions and temporal_dimension not in filter_dimensions:
            filter_dimensions.append(temporal_dimension)
    elif rolling:
        temporal_dimension = dimension_by_id[rolling["dimension_id"]]
        if any(item.get("dimension_id") == rolling["dimension_id"] for item in request.get("filters", [])):
            raise AnalyticsQueryError("No combines un filtro manual con la dimensión temporal de rolling_window.")
        for measure in semi_measures:
            if measure.get("semi_additive", {}).get("temporal_dimension_id") != rolling["dimension_id"]:
                raise AnalyticsQueryError("La dimensión temporal de rolling_window no coincide con los snapshots semiaditivos.")
            if rolling.get("operation") in {"rolling_sum", "cumulative_sum", "trailing_twelve_months"}:
                raise AnalyticsQueryError("No se suman snapshots semiaditivos en ventanas temporales.")
        window = None
        comparison = None
    else:
        window = None
        comparison = None
    for measure in semi_measures:
        config = measure["semi_additive"]
        if not ((temporal and temporal.get("dimension_id") == config["temporal_dimension_id"])
                or (rolling and rolling.get("dimension_id") == config["temporal_dimension_id"])):
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» necesita un contexto temporal sobre su dimensión de snapshots.")

    table_configs = {item["source_id"]: item for item in catalog.get("tables", [])}
    paths: dict[str, list[tuple[str, str, dict]]] = {}
    required_sources = {fact_id}
    for dimension in [*dimensions, *filter_dimensions]:
        source_id = dimension["source_id"]
        if source_id not in source_by_id:
            raise AnalyticsQueryError("La dimensión referencia una fuente no disponible.")
        paths.setdefault(source_id, _unique_path(fact_id, source_id, relationships, table_configs))
        required_sources.add(source_id)
        required_sources.update(edge[1] for edge in paths[source_id])
    if len(required_sources) > MAX_QUERY_TABLES:
        raise AnalyticsQueryError("La consulta requiere demasiadas tablas relacionadas.", 413)
    joins = []
    for source_id, path in paths.items():
        for current, target, relation in path:
            joins.append({
                "from_source_id": current,
                "to_source_id": target,
                "relationship_id": relation.get("relationship_id"),
                "cardinality": relation.get("cardinality"),
                "key_pairs": list(zip(relation.get("source_columns", []), relation.get("target_columns", []), strict=True)),
            })
    unique_joins = list({item["relationship_id"]: item for item in joins}.values())
    projection: dict[str, set[str]] = defaultdict(set)
    numeric_text_columns: dict[str, set[str]] = defaultdict(set)
    for measure in measure_closure.values():
        if scope_by_id[measure["measure_id"]] != {measure["source_id"]}:
            continue
        source_columns = source_by_id[measure["source_id"]].get("columns", [])
        try:
            parsed = validate_expression(measure["expression"], source_columns, measure_by_id)
        except AnalyticsExpressionError as exc:
            raise AnalyticsQueryError(f"Medida «{measure['name']}»: {exc}") from exc
        projection[measure["source_id"]].update(parsed["columns"])
        numeric_text_columns[measure["source_id"]].update(numeric_aggregate_columns(measure["expression"]))
    for dimension in [*dimensions, *filter_dimensions]:
        projection[dimension["source_id"]].update({dimension["column"], dimension.get("key_column") or dimension["column"]})
    for relation in {item["relationship_id"]: item for item in relationships if item.get("relationship_id") in {join["relationship_id"] for join in unique_joins}}.values():
        projection[relation["source_id"]].update(relation["source_columns"])
        projection[relation["target_id"]].update(relation["target_columns"])
    return {
        "fact_source_id": fact_id,
        "fact_grain": table_configs.get(fact_id, {}).get("grain", ""),
        "table_ids": sorted(required_sources),
        "projection": {source_id: sorted(columns) for source_id, columns in projection.items()},
        "numeric_text_columns": {source_id: sorted(columns) for source_id, columns in numeric_text_columns.items()},
        "joins": unique_joins,
        "dimensions": [{"dimension_id": item["dimension_id"], "name": item["name"], "source_id": item["source_id"],
                        "column": item["column"], "key_column": item.get("key_column") or item["column"]} for item in dimensions],
        "filters": deepcopy(filters),
        "time_window": window,
        "comparison_window": comparison,
        "rolling_window": deepcopy(rolling),
        "drill_context": deepcopy(drill_context),
        "visualization": deepcopy(visualization),
        "measures": [{"measure_id": item["measure_id"], "name": item["name"], "source_id": item["source_id"],
                      "aggregation_type": item.get("aggregation_type", "additive"), "unit": item.get("unit", ""),
                      "currency": item.get("currency", "")} for item in measures],
        "engine": "pandas",
        "diagnostics": [
            "Las medidas se agregan independientemente en la tabla de hechos de su granularidad.",
            "Los joins analíticos excluyen las claves nulas del lado dimensión para evitar coincidencias nulo-nulo de Pandas.",
            "Las dimensiones se agrupan por clave estable y se muestran con su etiqueta amigable.",
        ],
    }


def _serialize(value: Any) -> Any:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return str(value)


def _filter_mask(series: pd.Series, operator: str, value: Any) -> pd.Series:
    try:
        if operator == "eq":
            return series.eq(value).fillna(False)
        if operator == "ne":
            return series.ne(value).fillna(False) & series.notna()
        if operator == "gt":
            return series.gt(value).fillna(False)
        if operator == "gte":
            return series.ge(value).fillna(False)
        if operator == "lt":
            return series.lt(value).fillna(False)
        if operator == "lte":
            return series.le(value).fillna(False)
        if operator == "in" and isinstance(value, list):
            return series.isin(value) & series.notna()
        if operator == "contains":
            return series.astype("string").str.contains(str(value), regex=False, na=False)
        if operator == "between" and isinstance(value, list) and len(value) == 2:
            return series.ge(value[0]).fillna(False) & series.le(value[1]).fillna(False)
        if operator == "is_null":
            return series.isna()
        if operator == "not_null":
            return series.notna()
    except (TypeError, ValueError) as exc:
        raise AnalyticsQueryError("El valor de un filtro no es compatible con el tipo de la dimensión.") from exc
    raise AnalyticsQueryError("Operador o valor de filtro no permitido.")


def _coerce_filter_value(value: Any, data_type: str, operator: str) -> Any:
    if operator in {"is_null", "not_null"} or value is None:
        return value
    kind = (data_type or "").casefold()

    def convert(item: Any) -> Any:
        if kind in {"number", "integer", "int", "float", "decimal", "currency"}:
            try:
                return Decimal(str(item))
            except Exception as exc:
                raise AnalyticsQueryError("El valor del filtro no es un número válido.") from exc
        if kind in {"date", "datetime", "timestamp"}:
            try:
                return pd.Timestamp(item)
            except (TypeError, ValueError) as exc:
                raise AnalyticsQueryError("El valor del filtro no es una fecha válida.") from exc
        if kind in {"boolean", "bool"}:
            if item in {True, False}:
                return item
            normalized = str(item).casefold()
            if normalized in {"true", "1", "sí", "si"}:
                return True
            if normalized in {"false", "0", "no"}:
                return False
            raise AnalyticsQueryError("El valor del filtro no es booleano.")
        return item

    if operator == "in" and isinstance(value, list):
        return [convert(item) for item in value]
    if operator == "between" and isinstance(value, list):
        return [convert(item) for item in value]
    return convert(value)


def _join_key_names(relation: dict, current_id: str) -> tuple[list[str], list[str]]:
    if current_id == relation["source_id"]:
        return list(relation["source_columns"]), list(relation["target_columns"])
    return list(relation["target_columns"]), list(relation["source_columns"])


def _apply_time_window(frame: pd.DataFrame, column: str, window: dict[str, str]) -> pd.DataFrame:
    values = pd.to_datetime(frame[column], errors="coerce")
    lower = date.fromisoformat(window["start"])
    upper = date.fromisoformat(window["end"])
    try:
        calendar_dates = values.dt.date
        return PANDAS_ADAPTER.filter(frame, calendar_dates.ge(lower) & calendar_dates.le(upper))
    except (AttributeError, TypeError, ValueError) as exc:
        raise AnalyticsQueryError("La dimensión temporal contiene tipos incompatibles con la ventana solicitada.") from exc


def _measure_order(requested: list[dict], measures: dict[str, dict]) -> list[dict]:
    result: list[dict] = []
    visited: set[str] = set()

    def visit(measure: dict) -> None:
        identifier = measure["measure_id"]
        if identifier in visited:
            return
        for dependency in measure.get("dependencies", []):
            if dependency not in measures:
                raise AnalyticsQueryError("Una medida requerida depende de una medida eliminada.")
            visit(measures[dependency])
        visited.add(identifier)
        result.append(measure)

    for item in requested:
        visit(item)
    return result


def _result_value(measure: dict, frame: pd.DataFrame, all_measures: dict[str, dict]) -> Any:
    computed: dict[str, Any] = {}
    visiting: set[str] = set()

    def compute(identifier: str) -> Any:
        if identifier in computed:
            return computed[identifier]
        if identifier in visiting:
            raise AnalyticsQueryError("Ciclo inesperado en la definición de medidas.")
        definition = all_measures[identifier]
        visiting.add(identifier)
        for dependency in definition.get("dependencies", []):
            compute(dependency)
        try:
            value = evaluate_expression(definition["expression"], frame, computed)
        except AnalyticsExpressionError as exc:
            raise AnalyticsQueryError(f"Medida «{definition['name']}»: {exc}") from exc
        visiting.remove(identifier)
        if isinstance(value, pd.Series):
            raise AnalyticsQueryError(f"La medida «{definition['name']}» retorna filas sin agregar.")
        if _is_missing_or_nonfinite(value):
            if definition.get("null_policy") == "zero":
                value = 0
            elif definition.get("null_policy") == "error":
                raise AnalyticsQueryError(f"La medida «{definition['name']}» produjo un nulo con política de error.")
        computed[identifier] = value
        return value

    return compute(measure["measure_id"])


def _is_missing_or_nonfinite(value: Any) -> bool:
    try:
        missing = pd.isna(value)
        if isinstance(missing, (bool, np.bool_)) and missing:
            return True
    except (TypeError, ValueError):
        return False
    return isinstance(value, float) and not math.isfinite(value)


def _dimension_key(dimension: dict) -> str:
    return dimension.get("key_column") or dimension["column"]


def _dimension_key_label(dimension: dict) -> str | None:
    return f"{dimension['name']} · clave" if _dimension_key(dimension) != dimension["column"] else None


def _group_token(values: tuple[Any, ...]) -> str:
    return json.dumps([_serialize(value) for value in values], ensure_ascii=True, separators=(",", ":"), default=str)


def _labels_for_group(frame: pd.DataFrame, dimensions: list[dict], alias_for: dict) -> tuple[dict[str, Any], dict[str, Any]]:
    labels: dict[str, Any] = {}
    keys: dict[str, Any] = {}
    for dimension in dimensions:
        key_alias = alias_for[(dimension["source_id"], _dimension_key(dimension))]
        label_alias = alias_for[(dimension["source_id"], dimension["column"])]
        key_value = frame[key_alias].iloc[0] if not frame.empty else None
        label_value = frame[label_alias].iloc[0] if not frame.empty else None
        keys[dimension["dimension_id"]] = _serialize(key_value)
        labels[dimension["name"]] = _serialize(label_value)
    return labels, keys


def _measure_frame(frame: pd.DataFrame, fact_id: str, loaded: dict[str, pd.DataFrame], alias_for: dict) -> pd.DataFrame:
    columns = [alias_for[(fact_id, str(column))] for column in loaded[fact_id].columns]
    result = frame[columns].copy(deep=False)
    result.columns = loaded[fact_id].columns
    return result


def _aggregate_regular_measure(
    measure: dict,
    frame: pd.DataFrame,
    *,
    dimensions: list[dict],
    group_columns: list[str],
    fact_id: str,
    loaded: dict[str, pd.DataFrame],
    alias_for: dict,
    all_measures: dict[str, dict],
) -> tuple[dict[str, Any], dict[str, tuple[dict[str, Any], dict[str, Any]]]]:
    values: dict[str, Any] = {}
    labels: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    if not group_columns:
        values["[]"] = _serialize(_result_value(measure, _measure_frame(frame, fact_id, loaded, alias_for), all_measures))
        labels["[]"] = ({}, {})
        return values, labels
    if frame.empty:
        return values, labels
    simple_sum = re.fullmatch(r"\s*SUM\s*\(\s*([A-Za-z_]\w*)\s*\)\s*", measure["expression"], re.IGNORECASE)
    value_alias = alias_for[(fact_id, simple_sum.group(1))] if simple_sum else None
    if simple_sum and value_alias not in group_columns:
        label_aliases = list(dict.fromkeys(
            alias_for[(item["source_id"], item["column"])]
            for item in dimensions if alias_for[(item["source_id"], item["column"])] not in group_columns
        ))
        aggregate = frame.groupby(group_columns, sort=False, dropna=False)[value_alias].sum(min_count=1).reset_index()
        if label_aliases:
            group_labels = frame.drop_duplicates(group_columns, keep="first")[[*group_columns, *label_aliases]]
            aggregate = aggregate.merge(group_labels, on=group_columns, how="left", sort=False)
        for _, row in aggregate.iterrows():
            dimension_labels: dict[str, Any] = {}
            dimension_keys: dict[str, Any] = {}
            for dimension in dimensions:
                key_alias = alias_for[(dimension["source_id"], _dimension_key(dimension))]
                label_alias = alias_for[(dimension["source_id"], dimension["column"])]
                dimension_keys[dimension["dimension_id"]] = _serialize(row[key_alias])
                dimension_labels[dimension["name"]] = _serialize(row[label_alias])
            token = _group_token(tuple(dimension_keys[item["dimension_id"]] for item in dimensions))
            value = row[value_alias]
            if _is_missing_or_nonfinite(value):
                if measure.get("null_policy") == "zero":
                    value = 0
                elif measure.get("null_policy") == "error":
                    raise AnalyticsQueryError(f"La medida «{measure['name']}» produjo un nulo con política de error.")
                else:
                    value = None
            values[token] = _serialize(value)
            labels[token] = (dimension_labels, dimension_keys)
        return values, labels
    grouped = PANDAS_ADAPTER.group(frame, group_columns)
    for _, group_frame in grouped:
        dimension_labels, dimension_keys = _labels_for_group(group_frame, dimensions, alias_for)
        key_values = tuple(dimension_keys[item["dimension_id"]] for item in dimensions)
        token = _group_token(key_values)
        values[token] = _serialize(_result_value(measure, _measure_frame(group_frame, fact_id, loaded, alias_for), all_measures))
        labels[token] = (dimension_labels, dimension_keys)
    return values, labels


def _sum_entity_values(values: list[Any]) -> Any:
    usable = [value for value in values if not _is_missing_or_nonfinite(value)]
    if not usable:
        return None
    if all(isinstance(value, Decimal) for value in usable):
        return sum(usable, Decimal(0))
    return sum(usable)


def _semi_additive_values(
    measure: dict,
    frame: pd.DataFrame,
    *,
    dimensions: list[dict],
    group_columns: list[str],
    dimension_by_id: dict[str, dict],
    fact_id: str,
    loaded: dict[str, pd.DataFrame],
    alias_for: dict,
    all_measures: dict[str, dict],
    window: dict[str, str] | None,
    request: dict,
) -> tuple[dict[str, Any], dict[str, tuple[dict[str, Any], dict[str, Any]]]]:
    config = measure.get("semi_additive")
    if not config or not window:
        raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» necesita una ventana de snapshots configurada.")
    date_dimension = dimension_by_id[config["temporal_dimension_id"]]
    date_alias = alias_for[(date_dimension["source_id"], date_dimension["column"])]
    entity_dimensions = [dimension_by_id[identifier] for identifier in config["entity_dimension_ids"]]
    entity_aliases = [alias_for[(item["source_id"], _dimension_key(item))] for item in entity_dimensions]
    dates = pd.to_datetime(frame[date_alias], errors="coerce")
    calendar_dates = dates.dt.date
    if config["missing_date_policy"] == "error" and calendar_dates.isna().any():
        raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» contiene snapshots sin fecha.")
    if config["missing_entity_policy"] == "error" and frame[entity_aliases].isna().any(axis=None):
        raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» contiene claves de entidad nulas.")
    valid = calendar_dates.notna() & frame[entity_aliases].notna().all(axis=1)
    lower, upper = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
    eligible_mask = valid & calendar_dates.le(upper)
    eligible_tokens = {
        _group_token(tuple(_serialize(value) for value in row))
        for row in frame.loc[eligible_mask, entity_aliases].itertuples(index=False, name=None)
    }

    def tokens_for(selected_frame: pd.DataFrame) -> set[str]:
        return {
            _group_token(tuple(_serialize(value) for value in row))
            for row in selected_frame[entity_aliases].itertuples(index=False, name=None)
        }

    if config["snapshot_scope"] == "within_period":
        current_mask = eligible_mask & calendar_dates.ge(lower)
        current = frame.loc[current_mask]
        selected = current
        covered_entities = tokens_for(current)
        missing_entities = eligible_tokens - covered_entities
        if config["carry_forward"]:
            prior_frame = frame.loc[eligible_mask & calendar_dates.lt(lower)].copy()
            prior_frame["__arex_entity_token"] = [
                _group_token(tuple(_serialize(value) for value in row))
                for row in prior_frame[entity_aliases].itertuples(index=False, name=None)
            ]
            prior_frame = prior_frame.loc[prior_frame["__arex_entity_token"].isin(missing_entities)].copy()
            if not prior_frame.empty:
                prior_frame["__arex_snapshot_date"] = pd.to_datetime(prior_frame[date_alias], errors="coerce").dt.date
                latest_by_entity = prior_frame.groupby("__arex_entity_token", sort=False)["__arex_snapshot_date"].transform("max")
                prior_frame = prior_frame.loc[prior_frame["__arex_snapshot_date"].eq(latest_by_entity)]
                prior_frame = prior_frame.drop(columns=["__arex_entity_token", "__arex_snapshot_date"])
                selected = pd.concat([current, prior_frame], axis=0)
                covered_entities |= tokens_for(prior_frame)
                missing_entities = eligible_tokens - covered_entities
        if missing_entities and config["missing_entity_policy"] == "error":
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» tiene entidades sin snapshot dentro del período.")
    elif config["snapshot_scope"] == "until_cutoff":
        selected = frame.loc[eligible_mask]
    elif config["snapshot_scope"] == "exact_date":
        selected = frame.loc[valid & calendar_dates.eq(upper)]
        missing_entities = eligible_tokens - tokens_for(selected)
        if missing_entities and config["missing_entity_policy"] == "error":
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» tiene entidades sin snapshot en la fecha exacta de corte.")
    else:
        selected = frame.loc[eligible_mask]
    selected = selected.copy(deep=False)
    selected_dates = pd.to_datetime(selected[date_alias], errors="coerce").dt.date
    if config["snapshot_scope"] == "global_common_date" and not selected.empty:
        common_date = max(selected_dates)
        eligible_entities = eligible_tokens
        selected = selected.loc[selected_dates.eq(common_date)]
        selected_dates = pd.to_datetime(selected[date_alias], errors="coerce").dt.date
        common_entities = {
            _group_token(tuple(_serialize(value) for value in row))
            for row in selected[entity_aliases].itertuples(index=False, name=None)
        }
        if config["missing_entity_policy"] == "error" and eligible_entities - common_entities:
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» tiene entidades sin snapshot en la última fecha global común.")
    if not selected.empty and selected.duplicated([*entity_aliases, date_alias], keep=False).any():
        raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» tiene snapshots duplicados para una entidad y fecha.")

    entity_group_columns = list(dict.fromkeys([*group_columns, *entity_aliases]))
    policy = config["policy"]
    simple_sum = re.fullmatch(r"\s*SUM\s*\(\s*([A-Za-z_]\w*)\s*\)\s*", measure["expression"], re.IGNORECASE)
    if simple_sum and not selected.empty:
        values = _measure_frame(selected, fact_id, loaded, alias_for)[simple_sum.group(1)]
        if pd.api.types.is_numeric_dtype(values.dtype):
            work = selected.copy()
            work["__arex_semivalue"] = values.to_numpy()
            work["__arex_semidate"] = pd.to_datetime(work[date_alias], errors="coerce")
            ordered = work.sort_values("__arex_semidate", kind="stable")
            if policy == "snapshot_average":
                entity_values = work.groupby(entity_group_columns, sort=False, dropna=False)["__arex_semivalue"].mean().reset_index()
                label_columns = list(dict.fromkeys([
                    alias_for[(dimension["source_id"], dimension["column"])] for dimension in dimensions
                    if alias_for[(dimension["source_id"], dimension["column"])] not in entity_group_columns
                ]))
                if label_columns:
                    entity_labels = ordered.drop_duplicates(entity_group_columns, keep="last")[[*entity_group_columns, *label_columns]]
                    entity_values = entity_values.merge(entity_labels, on=entity_group_columns, how="left", sort=False)
            else:
                usable = ordered.dropna(subset=["__arex_semivalue"])
                keep = "first" if policy in {"first_non_null", "opening_balance"} else "last"
                entity_values = usable.drop_duplicates(entity_group_columns, keep=keep)
            if not group_columns:
                total = _sum_entity_values(entity_values["__arex_semivalue"].tolist())
                if total is None and measure.get("null_policy") == "zero":
                    total = 0
                elif total is None and measure.get("null_policy") == "error":
                    raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» produjo un nulo con política de error.")
                return {"[]": _serialize(total)}, {"[]": ({}, {})}
            grouped_values: dict[str, Any] = {}
            grouped_labels: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
            grouped = PANDAS_ADAPTER.group(entity_values, group_columns) if not entity_values.empty else []
            for _, group_frame in grouped:
                dimension_labels, dimension_keys = _labels_for_group(group_frame, dimensions, alias_for)
                token = _group_token(tuple(dimension_keys[item["dimension_id"]] for item in dimensions))
                total = _sum_entity_values(group_frame["__arex_semivalue"].tolist())
                if total is None and measure.get("null_policy") == "zero":
                    total = 0
                elif total is None and measure.get("null_policy") == "error":
                    raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» produjo un nulo con política de error.")
                grouped_values[token] = _serialize(total)
                grouped_labels[token] = (dimension_labels, dimension_keys)
            return grouped_values, grouped_labels

    entity_groups = [((), selected)] if not entity_group_columns and not selected.empty else (
        PANDAS_ADAPTER.group(selected, entity_group_columns) if not selected.empty else []
    )
    totals_by_group: dict[str, list[Any]] = defaultdict(list)
    labels: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for _, entity_frame in entity_groups:
        dimension_labels, dimension_keys = _labels_for_group(entity_frame, dimensions, alias_for) if dimensions else ({}, {})
        key_values = tuple(dimension_keys[item["dimension_id"]] for item in dimensions)
        token = _group_token(key_values)
        labels[token] = (dimension_labels, dimension_keys)
        entity_dates = pd.to_datetime(entity_frame[date_alias], errors="coerce")
        order = np.argsort(entity_dates.to_numpy(), kind="stable")
        ordered_frame = entity_frame.iloc[order]
        if simple_sum:
            measure_frame = _measure_frame(ordered_frame, fact_id, loaded, alias_for)
            values = measure_frame[simple_sum.group(1)].tolist()
        else:
            values = [
                _result_value(measure, _measure_frame(entity_frame.iloc[[int(index)]], fact_id, loaded, alias_for), all_measures)
                for index in order
            ]
        usable = [value for value in values if not _is_missing_or_nonfinite(value)]
        if policy == "snapshot_average":
            if usable:
                entity_value = sum(usable, Decimal(0)) / Decimal(len(usable)) if all(isinstance(value, Decimal) for value in usable) else sum(usable) / len(usable)
                totals_by_group[token].append(entity_value)
            elif measure.get("null_policy") == "zero":
                totals_by_group[token].append(0)
            elif measure.get("null_policy") == "error":
                raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» produjo un nulo con política de error.")
        elif usable:
            totals_by_group[token].append(usable[0] if policy in {"first_non_null", "opening_balance"} else usable[-1])
        elif measure.get("null_policy") == "zero":
            totals_by_group[token].append(0)
        elif measure.get("null_policy") == "error":
            raise AnalyticsQueryError(f"La medida semiaditiva «{measure['name']}» produjo un nulo con política de error.")

    if not group_columns and not labels:
        labels["[]"] = ({}, {})
    values = {token: _serialize(_sum_entity_values(entity_values)) for token, entity_values in totals_by_group.items()}
    for token in labels:
        values.setdefault(token, None)
    return values, labels


def _comparison_deltas(current: dict[str, Any], previous: dict[str, Any], measures: list[dict]) -> tuple[dict[str, Any], dict[str, Any]]:
    absolute: dict[str, Any] = {}
    percent: dict[str, Any] = {}
    for measure in measures:
        name = measure["name"]
        current_value, previous_value = current.get(name), previous.get(name)
        try:
            if current_value is None or previous_value is None:
                raise ValueError("missing")
            if isinstance(current_value, str) or isinstance(previous_value, str):
                current_number, previous_number = Decimal(str(current_value)), Decimal(str(previous_value))
                change = current_number - previous_number
                ratio = change / previous_number * Decimal(100) if previous_number else None
                absolute[name] = str(change)
                percent[name] = str(ratio) if ratio is not None else None
            else:
                change = current_value - previous_value
                ratio = change / previous_value * 100 if previous_value else None
                absolute[name] = _serialize(change)
                percent[name] = _serialize(ratio) if ratio is not None else None
        except (ArithmeticError, InvalidOperation, TypeError, ValueError):
            absolute[name] = None
            percent[name] = None
    return absolute, percent


def _sort_records(records: list[dict], sort_by: list[dict], numeric_fields: set[str]) -> list[dict]:
    for item in reversed(sort_by):
        field = item["field"]
        non_null = [record for record in records if record.get(field) is not None]
        nulls = [record for record in records if record.get(field) is None]
        if field in numeric_fields:
            non_null.sort(key=lambda record: Decimal(str(record[field])), reverse=item["direction"] == "desc")
        else:
            non_null.sort(key=lambda record: str(record[field]), reverse=item["direction"] == "desc")
        records = [*non_null, *nulls]
    return records


def _comparison_page(comparison: dict | None, records: list[dict], dimensions: list[dict]) -> None:
    if not comparison or not comparison.get("records"):
        return
    all_comparison = comparison["records"]
    visible_tokens = {
        _group_token(tuple(record.get("dimension_keys", {}).get(item["dimension_id"]) for item in dimensions))
        for record in records if record.get("row_type", "detail") == "detail"
    }
    comparison["total_rows"] = len(all_comparison)
    comparison["records"] = [
        record for record in all_comparison
        if _group_token(tuple(record.get("dimension_keys", {}).get(item["dimension_id"]) for item in dimensions)) in visible_tokens
    ]


def _merge_fact_results(
    results: list[dict], *, plan: dict, request: dict, catalog: dict, project_id: str, revision: int,
    started: float,
) -> dict:
    dimensions = plan["dimensions"]
    measures_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}
    selected_measures = [measures_by_id[identifier] for identifier in request["measure_ids"]]
    measure_names = [item["name"] for item in selected_measures]

    def row_token(row: dict) -> str:
        dimension_keys = row.get("dimension_keys", {})
        values = tuple(dimension_keys.get(item["dimension_id"], row.get(item["name"])) for item in dimensions)
        return _group_token(values)

    current_values: dict[str, dict[str, Any]] = defaultdict(dict)
    current_labels: dict[str, dict] = {}
    previous_values: dict[str, dict[str, Any]] = defaultdict(dict)
    previous_labels: dict[str, dict] = {}
    aggregate_totals: dict[str, Any] = {}
    aggregate_comparison_totals: dict[str, Any] = {}
    comparison_metadata: dict[str, Any] | None = None
    performance = {"planning_ms": 0.0, "filtering_ms": 0.0, "aggregation_ms": 0.0, "total_ms": 0.0,
                   "input_rows": 0, "filtered_rows": 0, "groups": 0}

    def store_labels(destination: dict[str, dict], token: str, row: dict) -> None:
        destination.setdefault(token, {
            **{dimension["name"]: row.get(dimension["name"]) for dimension in dimensions},
            **{label: row.get(label) for dimension in dimensions if (label := _dimension_key_label(dimension))},
            "dimension_keys": {dimension["dimension_id"]: row.get("dimension_keys", {}).get(dimension["dimension_id"]) for dimension in dimensions},
        })

    def raw_value(measure_id: str, value: Any) -> Any:
        if value is None:
            return pd.NA
        if isinstance(value, str) and measures_by_id[measure_id].get("result_type", "number") not in {"text", "string", "category", "date", "datetime"}:
            try:
                return Decimal(value)
            except InvalidOperation:
                return value
        return value

    def compose(measure_id: str, base_values: dict[str, Any], computed: dict[str, Any]) -> Any:
        if measure_id in computed:
            return computed[measure_id]
        definition = measures_by_id[measure_id]
        if measure_id in base_values:
            value = raw_value(measure_id, base_values[measure_id])
        elif not definition.get("dependencies"):
            value = pd.NA
        else:
            for dependency_id in definition.get("dependencies", []):
                compose(dependency_id, base_values, computed)
            try:
                value = evaluate_expression(definition["expression"], pd.DataFrame(), computed)
            except AnalyticsExpressionError as exc:
                raise AnalyticsQueryError(f"No se pudo recalcular la medida compuesta «{definition['name']}»: {exc}") from exc
            if _is_missing_or_nonfinite(value):
                if definition.get("null_policy") == "zero":
                    value = 0
                elif definition.get("null_policy") == "error":
                    raise AnalyticsQueryError(f"La medida compuesta «{definition['name']}» produjo un nulo con política de error.")
        computed[measure_id] = value
        return value

    def selected_values(base_values: dict[str, Any]) -> dict[str, Any]:
        computed: dict[str, Any] = {}
        return {
            measure["name"]: _serialize(compose(measure["measure_id"], base_values, computed))
            for measure in selected_measures
        }

    for result in results:
        plan_measures = result["plan"].get("measures", [])
        measures = [
            measures_by_id[item["measure_id"] if isinstance(item, dict) else item]
            for item in plan_measures
        ]
        measure_ids = [item["measure_id"] for item in measures]
        for row in result["records"]:
            token = row_token(row)
            store_labels(current_labels, token, row)
            for measure in measures:
                current_values[token][measure["measure_id"]] = row.get(measure["name"])
        for measure in measures:
            aggregate_totals[measure["measure_id"]] = result.get("totals", {}).get(measure["name"])
        comparison = result.get("comparison")
        if comparison:
            if comparison_metadata is None:
                comparison_metadata = {key: value for key, value in comparison.items() if key not in {"totals", "absolute_change", "percent_change", "records"}}
            for measure in measures:
                aggregate_comparison_totals[measure["measure_id"]] = comparison.get("totals", {}).get(measure["name"])
            for row in comparison.get("records", []):
                token = row_token(row)
                store_labels(previous_labels, token, row)
                for measure in measures:
                    previous_values[token][measure["measure_id"]] = row.get("totals", {}).get(measure["name"])
        for key in ("planning_ms", "filtering_ms", "aggregation_ms", "total_ms"):
            performance[key] += float(result.get("performance", {}).get(key, 0))
        for key in ("input_rows", "filtered_rows"):
            performance[key] += int(result.get("performance", {}).get(key, 0))

    tokens = set(current_labels) | set(current_values) | set(previous_labels) | set(previous_values)
    records = []
    for token in sorted(tokens):
        row = dict(current_labels.get(token, {}))
        row.update(selected_values(current_values.get(token, {})))
        records.append(row)
    totals = selected_values(aggregate_totals)
    numeric_fields = {
        item["name"] for item in selected_measures if item.get("result_type", "number") in {"number", "integer", "decimal", "currency"}
    } | {item["name"] for item in dimensions if item.get("data_type") in {"number", "integer", "int", "float", "decimal", "currency"}}
    records = _sort_records(records, request.get("sort_by", []), numeric_fields)
    offset, limit = int(request.get("offset", 0)), int(request.get("limit", 100))
    performance["groups"] = len(records)
    performance["total_ms"] = round((perf_counter() - started) * 1000, 3)
    comparison_result = None
    if comparison_metadata is not None:
        comparison_totals = selected_values(aggregate_comparison_totals)
        comparison_absolute, comparison_percent = _comparison_deltas(totals, comparison_totals, selected_measures)
        comparison_records = []
        for token in sorted(set(current_labels) | set(previous_labels) | set(current_values) | set(previous_values)):
            labels = current_labels.get(token, previous_labels.get(token, {}))
            current_group = selected_values(current_values.get(token, {}))
            previous_group = selected_values(previous_values.get(token, {}))
            group_absolute, group_percent = _comparison_deltas(current_group, previous_group, selected_measures)
            comparison_records.append({
                **labels,
                "totals": previous_group,
                "absolute_change": group_absolute,
                "percent_change": group_percent,
            })
        comparison_result = {
            **comparison_metadata,
            "totals": comparison_totals,
            "absolute_change": comparison_absolute,
            "percent_change": comparison_percent,
            "records": comparison_records,
        }
    merged = {
        "project_id": project_id,
        "revision": revision,
        "plan": plan,
        "columns": [*([name for item in dimensions for name in (item["name"], _dimension_key_label(item)) if name]), *measure_names],
        "records": records[offset:offset + limit],
        "_all_records": records,
        "total_rows": len(records),
        "totals": totals,
        "comparison": comparison_result,
        "offset": offset,
        "limit": limit,
        "performance": performance,
        "cache": "miss",
    }
    return merged


def _append_subtotals(
    detail_records: list[dict], *, totals: dict, dimensions: list[dict], request: dict,
    catalog: dict, relationships: list[dict], sources: list[dict], source_loader: Callable[[str], pd.DataFrame],
    owner_id: str, company_id: str | None, project_id: str, revision: int,
) -> tuple[list[dict], list[str]]:
    measure_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}
    measure_ids = request["measure_ids"]
    measures = [measure_by_id[identifier] for identifier in measure_ids]
    rows = [
        {**record, "row_type": "detail", "subtotal_level": len(dimensions)}
        for record in detail_records
    ]
    rollup_measures = [
        measure for measure in measures
        if measure.get("aggregation_type") == "additive"
        and not measure.get("dependencies")
        and re.fullmatch(r"\s*SUM\(\s*[^()]+\s*\)\s*", measure.get("expression", ""), flags=re.IGNORECASE)
    ]
    rollup_ids = {item["measure_id"] for item in rollup_measures}
    reaggregate_measures = [item for item in measures if item["measure_id"] not in rollup_ids]
    skipped: list[str] = []
    for level in range(1, len(dimensions)):
        prefix = dimensions[:level]
        prefix_ids = [item["dimension_id"] for item in prefix]
        if any(
            measure.get("aggregation_type") == "semi_additive"
            and not set(prefix_ids).issubset(set((measure.get("semi_additive") or {}).get("additive_dimension_ids", [])) | set((measure.get("semi_additive") or {}).get("entity_dimension_ids", [])))
            for measure in measures
        ):
            skipped.append(f"Subtotal nivel {level}: una medida semiaditiva no permite esa agrupación.")
            continue
        grouped_details: dict[str, list[dict]] = defaultdict(list)
        for detail in detail_records:
            key = tuple(detail.get("dimension_keys", {}).get(identifier) for identifier in prefix_ids)
            grouped_details[_group_token(key)].append(detail)
        subtotal_by_token: dict[str, dict] = {}
        if reaggregate_measures:
            subtotal = run_query(
                catalog=catalog, relationships=relationships, sources=sources,
                request={
                    **request, "measure_ids": [item["measure_id"] for item in reaggregate_measures],
                    "dimension_ids": prefix_ids, "offset": 0, "limit": MAX_QUERY_GROUPS,
                    "matrix": None, "visualization": {"type": "table"}, "include_subtotals": False, "drill_context": None,
                },
                source_loader=source_loader, owner_id=owner_id, company_id=company_id,
                project_id=project_id, revision=revision, use_cache=False,
            )
            subtotal_by_token = {
                _group_token(tuple(record.get("dimension_keys", {}).get(identifier) for identifier in prefix_ids)): record
                for record in subtotal["records"]
            }
        for token in sorted(set(grouped_details) | set(subtotal_by_token)):
            record = subtotal_by_token.get(token) or grouped_details[token][0]
            row = {dimension["name"]: record.get(dimension["name"]) if index < level else None
                   for index, dimension in enumerate(dimensions)}
            row.update({label: record.get(label) if index < level else None
                        for index, dimension in enumerate(dimensions) if (label := _dimension_key_label(dimension))})
            row["dimension_keys"] = {
                dimension["dimension_id"]: record.get("dimension_keys", {}).get(dimension["dimension_id"]) if index < level else None
                for index, dimension in enumerate(dimensions)
            }
            for measure in rollup_measures:
                values = [item.get(measure["name"]) for item in grouped_details.get(token, [])]
                values = [value for value in values if value is not None]
                if values and any(isinstance(value, str) for value in values):
                    try:
                        aggregate = sum((Decimal(str(value)) for value in values), Decimal(0))
                        row[measure["name"]] = _serialize(aggregate)
                    except (InvalidOperation, ValueError):
                        raise AnalyticsQueryError(f"El subtotal de «{measure['name']}» contiene un valor numérico inválido.")
                else:
                    row[measure["name"]] = sum(values) if values else (0 if measure.get("null_policy") == "zero" else None)
            row.update({measure["name"]: record.get(measure["name"]) for measure in reaggregate_measures})
            row.update({"row_type": "subtotal", "subtotal_level": level})
            rows.append(row)
    if dimensions:
        grand_total = {dimension["name"]: None for dimension in dimensions}
        grand_total.update({label: None for dimension in dimensions if (label := _dimension_key_label(dimension))})
        grand_total["dimension_keys"] = {dimension["dimension_id"]: None for dimension in dimensions}
        grand_total.update(totals)
        grand_total.update({"row_type": "grand_total", "subtotal_level": 0})
        rows.append(grand_total)
    return rows, skipped


def _build_matrix(
    detail_records: list[dict], *, request: dict, catalog: dict, relationships: list[dict],
    sources: list[dict], source_loader: Callable[[str], pd.DataFrame], owner_id: str,
    company_id: str | None, project_id: str, revision: int,
) -> dict | None:
    config = request.get("matrix")
    if not config or not config.get("column_dimension_id") or not config.get("measure_id"):
        return None
    dimensions = {item["dimension_id"]: item for item in catalog.get("dimensions", [])}
    measures = {item["measure_id"]: item for item in catalog.get("measures", [])}
    column_dimension = dimensions.get(config["column_dimension_id"])
    measure = measures.get(config["measure_id"])
    if column_dimension is None or measure is None:
        raise AnalyticsQueryError("La matriz referencia una dimensión o medida inexistente.")
    query_dimension_ids = list(request.get("dimension_ids", []))
    if column_dimension["dimension_id"] not in query_dimension_ids or measure["measure_id"] not in request.get("measure_ids", []):
        raise AnalyticsQueryError("La matriz debe usar una dimensión y medida incluidas en la consulta.")
    row_dimensions = [dimensions[identifier] for identifier in query_dimension_ids if identifier != column_dimension["dimension_id"]]
    column_members: dict[str, dict[str, Any]] = {}
    row_members: dict[str, dict[str, Any]] = {}
    cells: dict[str, dict[str, Any]] = defaultdict(dict)
    for record in detail_records:
        keys = record.get("dimension_keys", {})
        column_key = keys.get(column_dimension["dimension_id"])
        column_token = _group_token((column_key,))
        column_members[column_token] = {"key": column_key, "label": record.get(column_dimension["name"])}
        row_keys = {item["dimension_id"]: keys.get(item["dimension_id"]) for item in row_dimensions}
        row_token = _group_token(tuple(row_keys[item["dimension_id"]] for item in row_dimensions))
        row_labels = {item["dimension_id"]: record.get(item["name"]) for item in row_dimensions}
        row_members[row_token] = {"keys": row_keys, "labels": row_labels}
        cells[row_token][column_token] = record.get(measure["name"])
    sorted_columns = sorted(column_members)[:40]
    omitted_columns = max(0, len(column_members) - len(sorted_columns))

    def totals_query(dimension_ids: list[str]) -> dict:
        query = {
            **request,
            "fact_source_id": measure["source_id"],
            "dimension_ids": dimension_ids,
            "measure_ids": [measure["measure_id"]],
            "matrix": None,
            "visualization": {"type": "table"},
            "include_subtotals": False,
            "offset": 0,
            "limit": MAX_QUERY_GROUPS,
        }
        return run_query(
            catalog=catalog, relationships=relationships, sources=sources, request=query,
            source_loader=source_loader, owner_id=owner_id, company_id=company_id,
            project_id=project_id, revision=revision, use_cache=False,
        )

    if row_dimensions:
        row_totals_result = totals_query([item["dimension_id"] for item in row_dimensions])
        row_totals = {
            _group_token(tuple(record.get("dimension_keys", {}).get(item["dimension_id"]) for item in row_dimensions)): record.get(measure["name"])
            for record in row_totals_result["records"]
        }
    else:
        row_totals = {"[]": totals_query([])["totals"].get(measure["name"])}
    column_totals_result = totals_query([column_dimension["dimension_id"]])
    column_totals = {
        _group_token((record.get("dimension_keys", {}).get(column_dimension["dimension_id"]),)): record.get(measure["name"])
        for record in column_totals_result["records"]
    }
    grand_total = totals_query([])["totals"].get(measure["name"])
    sorted_row_tokens = sorted(row_members)
    offset, limit = int(request.get("offset", 0)), int(request.get("limit", 100))
    rows = []
    for token in sorted_row_tokens[offset:offset + limit]:
        member = row_members[token]
        rows.append({
            "keys": member["keys"],
            "labels": member["labels"],
            "cells": {column_token: cells[token].get(column_token) for column_token in sorted_columns},
            "total": row_totals.get(token),
        })
    return {
        "measure_id": measure["measure_id"],
        "column_dimension_id": column_dimension["dimension_id"],
        "row_dimension_ids": [item["dimension_id"] for item in row_dimensions],
        "columns": [{"token": token, **column_members[token]} for token in sorted_columns],
        "rows": rows,
        "column_totals": {token: column_totals.get(token) for token in sorted_columns},
        "grand_total": grand_total,
        "truncated_columns": omitted_columns,
        "total_rows": len(row_members),
        "offset": offset,
        "limit": limit,
    }


def _month_start_shift(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    return date(month_index // 12, month_index % 12 + 1, 1)


def _rolling_query_result(
    *, rolling: dict, dimensions: list[dict], measures: list[dict], frame: pd.DataFrame,
    fact_id: str, loaded: dict[str, pd.DataFrame], alias_for: dict, dimension_by_id: dict,
    all_measures: dict[str, dict], request: dict, plan: dict, started: float,
    revision: int, project_id: str,
) -> dict:
    temporal = dimension_by_id[rolling["dimension_id"]]
    temporal_alias = alias_for[(temporal["source_id"], temporal["column"])]
    cutoff = date.fromisoformat(str(rolling["as_of"])[:10])
    unit, operation = rolling.get("unit", "month"), rolling.get("operation")
    size = 12 if operation == "trailing_twelve_months" else int(rolling.get("window_size", 3))
    if operation not in {"rolling_sum", "rolling_average", "rolling_min", "rolling_max", "cumulative_sum", "trailing_twelve_months"}:
        raise AnalyticsQueryError("La operación de ventana móvil no está permitida.")
    if operation in {"rolling_sum", "cumulative_sum", "trailing_twelve_months"} and any(
        item.get("aggregation_type") == "semi_additive" for item in measures
    ):
        raise AnalyticsQueryError("No se suman snapshots semiaditivos en ventanas temporales.")

    dates = pd.to_datetime(frame[temporal_alias], errors="coerce").dt.date
    if rolling.get("null_policy", "ignore") == "error" and dates.isna().any():
        raise AnalyticsQueryError("La dimensión temporal contiene fechas nulas con política de error.")
    valid = frame.loc[dates.notna() & dates.le(cutoff)].copy(deep=False)
    valid_dates = pd.to_datetime(valid[temporal_alias], errors="coerce").dt.date
    if valid.empty:
        return {
            "project_id": project_id, "revision": revision, "plan": plan,
            "columns": [item["name"] for item in dimensions] + [item["name"] for item in measures],
            "records": [], "total_rows": 0, "totals": {item["name"]: None for item in measures},
            "offset": request.get("offset", 0), "limit": request.get("limit", 100),
            "rolling_window": {**rolling, "effective_periods": 0, "diagnostics": ["No hay fechas observadas hasta la fecha de corte."]},
            "performance": {"planning_ms": 0, "filtering_ms": 0, "aggregation_ms": 0,
                            "total_ms": round((perf_counter() - started) * 1000, 3), "input_rows": len(frame), "filtered_rows": 0},
            "cache": "miss",
        }

    def period_key(value: date) -> date:
        return value if unit == "day" else date(value.year, value.month, 1)

    valid = valid.copy(deep=False)
    valid["__arex_period_key"] = [period_key(value) for value in valid_dates]
    periods = sorted(valid["__arex_period_key"].dropna().unique())
    max_periods = 366 if unit == "day" else 120
    diagnostics: list[str] = []
    if len(periods) > max_periods:
        periods = periods[-max_periods:]
        diagnostics.append(f"Se limitaron los períodos a los {max_periods} más recientes.")
    earliest = min(valid_dates.dropna())
    available_periods = set(valid["__arex_period_key"].dropna())
    non_temporal_dimensions = [item for item in dimensions if item["dimension_id"] != temporal["dimension_id"]]
    group_columns = list(dict.fromkeys(
        alias_for[(item["source_id"], item.get("key_column") or item["column"])]
        for item in non_temporal_dimensions
    ))

    def bounds(anchor: date) -> tuple[date, date]:
        if unit == "day":
            end = anchor if rolling.get("include_current_period", True) else anchor - timedelta(days=1)
            start = end - timedelta(days=size - 1)
        elif rolling.get("include_current_period", True):
            month_end = _month_start_shift(anchor, 1) - timedelta(days=1)
            end = min(cutoff, month_end)
            start = _month_start_shift(anchor, -(size - 1))
        else:
            end = date(anchor.year, anchor.month, 1) - timedelta(days=1)
            start = _month_start_shift(date(end.year, end.month, 1), -(size - 1))
        if operation == "cumulative_sum":
            start = earliest
        return start, end

    def grouped_values(sample: pd.DataFrame, group_values: tuple[Any, ...]) -> pd.DataFrame:
        if not group_columns:
            return sample
        mask = pd.Series(True, index=sample.index)
        for column, value in zip(group_columns, group_values, strict=True):
            mask &= sample[column].isna() if pd.isna(value) else sample[column].eq(value)
        return sample.loc[mask]

    def value_for(measure: dict, sample: pd.DataFrame, start: date, end: date,
                  group_token: str | None, group_dimensions: list[dict], group_cols: list[str]) -> Any:
        if measure.get("aggregation_type") == "semi_additive":
            selected, _ = _semi_additive_values(
                measure, sample, dimensions=group_dimensions, group_columns=group_cols,
                dimension_by_id=dimension_by_id, fact_id=fact_id, loaded=loaded, alias_for=alias_for,
                all_measures=all_measures, window={"start": start.isoformat(), "end": end.isoformat()}, request=request,
            )
            return selected.get(group_token or "[]")
        if sample.empty:
            return None
        return _serialize(_result_value(measure, _measure_frame(sample, fact_id, loaded, alias_for), all_measures))

    output: list[dict[str, Any]] = []
    latest_totals = {item["name"]: None for item in measures}
    latest_totals_complete = True
    detail_rows = 0
    for anchor in periods:
        start, end = bounds(anchor)
        if not rolling.get("allow_partial_history", True) and start < earliest:
            diagnostics.append(f"Historia insuficiente para {anchor.isoformat()}; no se completó la ventana.")
        if rolling.get("missing_period_policy") == "error":
            expected: set[date] = set()
            cursor = start if unit == "day" else date(start.year, start.month, 1)
            terminal = end if unit == "day" else date(end.year, end.month, 1)
            while cursor <= terminal:
                expected.add(cursor)
                cursor = cursor + timedelta(days=1) if unit == "day" else _month_start_shift(cursor, 1)
            if expected - available_periods:
                raise AnalyticsQueryError("La ventana contiene períodos temporales ausentes y la política exige error.")
        anchor_frame = valid.loc[valid["__arex_period_key"].eq(anchor)]
        groups = anchor_frame.groupby(group_columns, sort=False, dropna=False) if group_columns else [((), anchor_frame)]
        date_mask = valid_dates.loc[valid.index].between(start, end)
        window_frame = valid.loc[date_mask]
        window_periods = sorted(set(window_frame["__arex_period_key"].dropna()))
        for group_value, anchor_group in groups:
            group_tuple = group_value if isinstance(group_value, tuple) else (group_value,)
            token = _group_token(tuple(_serialize(value) for value in group_tuple)) if group_columns else "[]"
            labels, keys = _labels_for_group(anchor_group, non_temporal_dimensions, alias_for)
            group_window = grouped_values(window_frame, group_tuple)
            group_history = grouped_values(valid, group_tuple)
            group_periods = set(group_window["__arex_period_key"].dropna())
            group_dates = pd.to_datetime(group_window[temporal_alias], errors="coerce").dt.date.dropna()
            expected_periods: set[date] = set()
            cursor = start if unit == "day" else date(start.year, start.month, 1)
            terminal = end if unit == "day" else date(end.year, end.month, 1)
            while cursor <= terminal:
                expected_periods.add(cursor)
                cursor = cursor + timedelta(days=1) if unit == "day" else _month_start_shift(cursor, 1)
            history_incomplete = bool(
                not rolling.get("allow_partial_history", True)
                and (not group_dates.empty and min(group_dates) > start or expected_periods - group_periods)
            )
            if rolling.get("missing_period_policy") == "error" and expected_periods - group_periods:
                raise AnalyticsQueryError("Una ventana de grupo contiene períodos ausentes y la política exige error.")
            dimension_keys = dict(keys)
            dimension_keys[temporal["dimension_id"]] = anchor.strftime("%Y-%m-%d" if unit == "day" else "%Y-%m")
            row = {**labels, temporal["name"]: dimension_keys[temporal["dimension_id"]], "dimension_keys": dimension_keys}
            if history_incomplete:
                row.update({measure["name"]: None for measure in measures})
                if anchor == periods[-1]:
                    latest_totals_complete = False
                diagnostics.append(f"Historia incompleta para el grupo de {anchor.isoformat()}; se conserva nulo.")
            else:
                for measure in measures:
                    if operation in {"rolling_average", "rolling_min", "rolling_max"} and measure.get("aggregation_type") == "non_additive":
                        # Reevaluate the expression on the complete window, never average ratios.
                        result = value_for(measure, group_window, start, end, token, non_temporal_dimensions, group_columns)
                    elif operation in {"rolling_average", "rolling_min", "rolling_max"}:
                        results = []
                        for bucket in window_periods:
                            period_frame = group_window.loc[group_window["__arex_period_key"].eq(bucket)]
                            period_start = bucket
                            period_end = bucket if unit == "day" else _month_start_shift(bucket, 1) - timedelta(days=1)
                            if unit == "day" and not period_frame.empty:
                                observed = pd.to_datetime(period_frame[temporal_alias], errors="coerce").dt.date
                                period_end = max(observed.dropna())
                            period_source = group_history if measure.get("aggregation_type") == "semi_additive" else period_frame
                            period_result = value_for(measure, period_source, period_start, period_end, token, non_temporal_dimensions, group_columns)
                            if period_result is not None:
                                results.append(Decimal(str(period_result)) if isinstance(period_result, str) else period_result)
                        if rolling.get("null_policy") == "error" and len(results) != len(window_periods):
                            raise AnalyticsQueryError(f"La ventana contiene datos ausentes para «{measure['name']}».")
                        result = (sum(results) / len(results) if operation == "rolling_average" else
                                  min(results) if operation == "rolling_min" else max(results)) if results else None
                        result = _serialize(result)
                    else:
                        result = value_for(measure, group_window, start, end, token, non_temporal_dimensions, group_columns)
                    row[measure["name"]] = result
            row["rolling_window"] = {"start": start.isoformat(), "end": end.isoformat()}
            output.append(row)
            detail_rows += 1
            if detail_rows > MAX_QUERY_GROUPS:
                raise AnalyticsQueryError(f"La ventana móvil supera {MAX_QUERY_GROUPS:,} grupos; reduce dimensiones/períodos.", 413)
        if anchor == periods[-1] and (rolling.get("allow_partial_history", True) or start >= earliest):
            for measure in measures:
                if operation in {"rolling_average", "rolling_min", "rolling_max"} and measure.get("aggregation_type") != "non_additive":
                    values = []
                    for bucket in window_periods:
                        period_frame = window_frame.loc[window_frame["__arex_period_key"].eq(bucket)]
                        period_start = bucket
                        period_end = bucket if unit == "day" else _month_start_shift(bucket, 1) - timedelta(days=1)
                        if unit == "day" and not period_frame.empty:
                            observed = pd.to_datetime(period_frame[temporal_alias], errors="coerce").dt.date
                            period_end = max(observed.dropna())
                        period_source = valid if measure.get("aggregation_type") == "semi_additive" else period_frame
                        period_result = value_for(measure, period_source, period_start, period_end, "[]", [], [])
                        if period_result is not None:
                            values.append(Decimal(str(period_result)) if isinstance(period_result, str) else period_result)
                    total = (sum(values) / len(values) if operation == "rolling_average" else
                             min(values) if operation == "rolling_min" else max(values)) if values else None
                    latest_totals[measure["name"]] = _serialize(total)
                else:
                    total_source = valid if measure.get("aggregation_type") == "semi_additive" else window_frame
                    latest_totals[measure["name"]] = value_for(measure, total_source, start, end, "[]", [], [])

    if not latest_totals_complete:
        latest_totals = {name: None for name in latest_totals}

    if any("Historia insuficiente" in item for item in diagnostics):
        diagnostics.append("El historial insuficiente se conserva como nulo, no se imputa como cero.")
    columns = [item["name"] for item in dimensions] + [item["name"] for item in measures]
    records = _sort_records(output, request.get("sort_by", []), set(columns))
    offset, limit = int(request.get("offset", 0)), int(request.get("limit", 100))
    return {
        "project_id": project_id, "revision": revision, "plan": plan,
        "columns": columns, "records": records[offset:offset + limit], "total_rows": len(records),
        "totals": latest_totals, "offset": offset, "limit": limit,
        "rolling_window": {**rolling, "effective_periods": len(periods), "diagnostics": diagnostics},
        "performance": {"planning_ms": 0, "filtering_ms": 0,
                        "aggregation_ms": round((perf_counter() - started) * 1000, 3),
                        "total_ms": round((perf_counter() - started) * 1000, 3),
                        "input_rows": len(frame), "filtered_rows": len(valid)},
        "cache": "miss",
    }


def _add_shares(result, request, plan, execute):
    """Recalcular denominadores antes de paginar, respetando período, revisión y origen."""
    scope = request["share_scope"]
    identifier = request.get("share_measure_id") or request["measure_ids"][0]
    measure = next(item for item in plan["measures"] if item["measure_id"] == identifier)
    name = measure["name"]
    label = {"general": "total general", "filtered": "total filtrado", "parent": "grupo padre"}[scope]
    column = f"{name} · % del {label}"
    if column in result["columns"]:
        raise AnalyticsQueryError("El nombre de la columna de participación ya está en uso.")
    dimensions = [item["dimension_id"] for item in plan["dimensions"]]
    base = {**request, "share_scope": None, "share_measure_id": None, "measure_ids": [identifier], "sort_by": [], "matrix": None,
            "visualization": {"type": "table"}, "drill_context": None, "include_subtotals": False,
            "offset": 0, "limit": MAX_QUERY_GROUPS}
    total = result["totals"].get(name)
    if scope == "general":
        total = execute({**base, "dimension_ids": [], "filters": []})["totals"].get(name)
    parents = {}

    def key(row, prefix):
        return _group_token(tuple(row["dimension_keys"][dim] for dim in prefix))

    def denominator(row):
        depth = row.get("subtotal_level", len(dimensions)) - 1
        if scope != "parent" or depth <= 0:
            return total
        prefix = dimensions[:depth]
        if depth not in parents:
            grouped = execute({**base, "dimension_ids": prefix, "filters": plan["filters"]})
            parents[depth] = {key(item, prefix): item.get(name) for item in grouped["records"]}
        return parents[depth].get(key(row, prefix))

    for row in result["records"]:
        value, reference = row.get(name), denominator(row)
        row[column] = None
        if value is None or reference is None:
            continue
        try:
            number, divisor = Decimal(str(value)), Decimal(str(reference))
            if divisor and divisor.is_finite() and number.is_finite():
                row[column] = format(number * 100 / divisor, ".6f")
        except InvalidOperation as exc:
            raise AnalyticsQueryError("Selecciona una medida numérica para calcular participación.") from exc
    result["columns"].append(column)
    result["share"] = {"scope": scope, "measure_id": identifier, "column": column}


def run_query(
    *,
    catalog: dict,
    relationships: list[dict],
    sources: list[dict],
    request: dict,
    source_loader: Callable[[str], pd.DataFrame],
    owner_id: str,
    company_id: str | None,
    project_id: str,
    revision: int,
    use_cache: bool = True,
) -> dict:
    started = perf_counter()
    try:
        plan = build_query_plan(catalog, relationships, sources, request)
    except AnalyticsQueryError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalyticsQueryError(str(exc)) from exc
    cache_scope = {"owner_id": owner_id, "company_id": company_id, "project_id": project_id, "revision": revision}
    if use_cache:
        cached = cache.get(cache_scope, request)
        if cached is not None:
            cached["cache"] = "hit"
            return cached

    if request.get("share_scope"):
        plain = {k: v for k, v in request.items() if k not in {"share_scope", "share_measure_id"}}

        def execute(query):
            return run_query(catalog=catalog, relationships=relationships, sources=sources, request=query,
                             source_loader=source_loader, owner_id=owner_id, company_id=company_id,
                             project_id=project_id, revision=revision, use_cache=use_cache)

        result = execute(plain)
        _add_shares(result, request, plan, execute)
        result["cache"] = "miss"
        result["performance"]["total_ms"] = round((perf_counter() - started) * 1000, 3)
        if use_cache:
            cache.put(cache_scope, request, result)
        return result

    if plan.get("fact_plans"):
        measure_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}
        fact_results = []
        for fact_plan in plan["fact_plans"]:
            fact_measure_ids = fact_plan["measure_ids"]
            fact_request = {
                **request,
                "fact_source_id": fact_plan["fact_source_id"],
                "measure_ids": fact_measure_ids,
                "offset": 0,
                "limit": MAX_QUERY_GROUPS,
                "matrix": None,
                "visualization": {"type": "table"},
                "include_subtotals": False,
            }
            fact_results.append(run_query(
                catalog=catalog, relationships=relationships, sources=sources, request=fact_request,
                source_loader=source_loader, owner_id=owner_id, company_id=company_id,
                project_id=project_id, revision=revision, use_cache=False,
            ))
        merged = _merge_fact_results(
            fact_results, plan=plan, request=request, catalog=catalog, project_id=project_id,
            revision=revision, started=started,
        )
        all_records = merged.pop("_all_records")
        if len(all_records) > MAX_QUERY_GROUPS:
            raise AnalyticsQueryError(f"La combinación de hechos supera el límite de {MAX_QUERY_GROUPS:,} grupos.", 413)
        _comparison_page(merged.get("comparison"), merged["records"], plan["dimensions"])
        matrix_started = perf_counter()
        matrix_data = _build_matrix(
            all_records, request=request, catalog=catalog, relationships=relationships, sources=sources,
            source_loader=source_loader, owner_id=owner_id, company_id=company_id,
            project_id=project_id, revision=revision,
        )
        if matrix_data is not None:
            merged["matrix"] = matrix_data
            merged["performance"]["matrix_ms"] = round((perf_counter() - matrix_started) * 1000, 3)
        if request.get("include_subtotals") and plan["dimensions"] and not request.get("drill_context"):
            subtotal_started = perf_counter()
            expanded, skipped = _append_subtotals(
                all_records, totals=merged["totals"], dimensions=plan["dimensions"], request=request,
                catalog=catalog, relationships=relationships, sources=sources, source_loader=source_loader,
                owner_id=owner_id, company_id=company_id, project_id=project_id, revision=revision,
            )
            offset, limit = int(request.get("offset", 0)), int(request.get("limit", 100))
            merged["records"] = expanded[offset:offset + limit]
            merged["total_rows"] = len(expanded)
            merged["detail_rows"] = len(all_records)
            merged["columns"] = [*merged["columns"], "row_type", "subtotal_level"]
            merged["performance"]["subtotal_ms"] = round((perf_counter() - subtotal_started) * 1000, 3)
            if skipped:
                merged["subtotal_diagnostics"] = skipped
        merged["performance"]["total_ms"] = round((perf_counter() - started) * 1000, 3)
        if use_cache:
            cache.put(cache_scope, request, merged)
        return merged

    source_by_id = {str(item["source_id"]): item for item in sources}
    table_by_id = {item["source_id"]: item for item in catalog.get("tables", [])}
    loaded: dict[str, pd.DataFrame] = {}
    for source_id in plan["table_ids"]:
        if source_id not in source_by_id:
            raise AnalyticsQueryError("El plan requiere una fuente que no pertenece al proyecto.", 404)
        full_frame = _source_frame(source_loader, source_id)
        required_columns = plan["projection"].get(source_id, [])
        missing_columns = set(required_columns) - set(full_frame.columns)
        if missing_columns:
            raise AnalyticsQueryError("El esquema cambió desde que se definió el catálogo o la relación.", 409)
        loaded[source_id] = PANDAS_ADAPTER.project(full_frame, required_columns).copy(deep=False)
        del full_frame
    projected_memory = sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in loaded.values())
    if projected_memory > MAX_QUERY_MEMORY_BYTES:
        raise AnalyticsQueryError("Las columnas requeridas superan el presupuesto de memoria de la consulta analítica.", 413)
    for source_id, columns in plan["numeric_text_columns"].items():
        frame = loaded[source_id]
        conversion_columns = [
            column for column in columns
            if frame[column].dtype == object and not frame[column].dropna().empty
        ]
        if conversion_columns:
            frame = frame.copy(deep=True)
            for column in conversion_columns:
                try:
                    frame[column] = coerce_numeric_series(frame[column])
                except AnalyticsExpressionError as exc:
                    raise AnalyticsQueryError(str(exc)) from exc
        loaded[source_id] = frame
    projected_memory = sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in loaded.values())
    if projected_memory > MAX_QUERY_MEMORY_BYTES:
        raise AnalyticsQueryError("La conversión numérica exacta supera el presupuesto de memoria.", 413)
    source_index = {source_id: index for index, source_id in enumerate(sorted(loaded))}
    alias_for: dict[tuple[str, str], str] = {}
    aliased: dict[str, pd.DataFrame] = {}
    for source_id, frame in loaded.items():
        aliases = []
        for column_index, column in enumerate(frame.columns):
            alias = f"__arex_{source_index[source_id]}_{column_index}"
            alias_for[(source_id, str(column))] = alias
            aliases.append(alias)
        copy = frame.copy(deep=False)
        copy.columns = aliases
        aliased[source_id] = copy

    fact_id = plan["fact_source_id"]
    result_frame = aliased[fact_id]
    joined_sources = {fact_id}
    relationships_by_id = {item.get("relationship_id"): item for item in relationships}
    joins_to_apply = []
    for dimension in [*plan["dimensions"], *[
        next(item for item in catalog["dimensions"] if item["dimension_id"] == filter_item["dimension_id"])
        for filter_item in plan["filters"]
    ]]:
        path = _unique_path(fact_id, dimension["source_id"], relationships, table_by_id)
        joins_to_apply.extend((current, target, relation) for current, target, relation in path)
    for current_id, target_id, relation in sorted(joins_to_apply, key=lambda item: (len(_unique_path(fact_id, item[0], relationships, table_by_id)), item[0], item[1])):
        if target_id in joined_sources:
            continue
        if current_id not in joined_sources:
            raise AnalyticsQueryError("No se pudo ordenar topológicamente una ruta de relaciones.")
        left_columns, right_columns = _join_key_names(relation, current_id)
        right_frame = aliased[target_id]
        try:
            left_keys = [alias_for[(current_id, column)] for column in left_columns]
            right_keys = [alias_for[(target_id, column)] for column in right_columns]
            if any(column not in loaded[current_id].columns for column in left_columns) or any(column not in loaded[target_id].columns for column in right_columns):
                raise AnalyticsQueryError("Una columna de relación dejó de existir en la fuente.", 409)
            right_non_null = right_frame[right_keys].notna().all(axis=1)
            right_frame = right_frame.loc[right_non_null]
            if right_frame.duplicated(right_keys).any():
                raise AnalyticsQueryError("La clave del lado dimensión ya no es única; el join se bloqueó para evitar multiplicar filas.")
            if relation.get("cardinality") == "1:1":
                left_non_null = result_frame[left_keys].notna().all(axis=1)
                if result_frame.loc[left_non_null, left_keys].duplicated().any():
                    raise AnalyticsQueryError("La relación declarada 1:1 contiene claves repetidas en el lado de hechos.")
            result_frame = PANDAS_ADAPTER.left_join(result_frame, right_frame, left_keys, right_keys)
        except AnalyticsQueryError:
            raise
        except (KeyError, ValueError, TypeError, pd.errors.MergeError) as exc:
            raise AnalyticsQueryError("La relación no se puede ejecutar con los tipos de clave actuales.") from exc
        joined_sources.add(target_id)
        if len(result_frame) > MAX_QUERY_ROWS:
            raise AnalyticsQueryError("El join supera el límite de filas de la consulta analítica.", 413)
        memory = int(result_frame.memory_usage(index=True, deep=True).sum())
        if memory > MAX_QUERY_MEMORY_BYTES:
            raise AnalyticsQueryError("El join supera el presupuesto de memoria de la consulta analítica.", 413)

    for dimension in [*plan["dimensions"], *[
        next(item for item in catalog["dimensions"] if item["dimension_id"] == filter_item["dimension_id"])
        for filter_item in plan["filters"]
    ]]:
        if dimension["source_id"] not in joined_sources:
            raise AnalyticsQueryError("Una dimensión solicitada no quedó conectada al hecho.")

    filter_started = perf_counter()
    filtered = result_frame
    dimension_by_id = {item["dimension_id"]: item for item in catalog["dimensions"]}
    for item in plan["filters"]:
        dimension = dimension_by_id[item["dimension_id"]]
        column = alias_for[(dimension["source_id"], _dimension_key(dimension))]
        value = _coerce_filter_value(item.get("value"), dimension.get("data_type", ""), item["operator"])
        series = filtered[column]
        if dimension.get("data_type") in {"date", "datetime", "timestamp"}:
            series = pd.to_datetime(series, errors="coerce")
        elif dimension.get("data_type") in {"number", "integer", "int", "float", "decimal", "currency"}:
            has_decimal_values = series.map(lambda item: isinstance(item, Decimal) if not pd.isna(item) else False).any()
            if not has_decimal_values:
                series = pd.to_numeric(series, errors="coerce")
        filtered = PANDAS_ADAPTER.filter(filtered, _filter_mask(series, item["operator"], value))
    base_filtered = filtered
    comparison_filtered = None
    if plan["time_window"]:
        temporal = request["time_context"]
        dimension = dimension_by_id[temporal["dimension_id"]]
        column = alias_for[(dimension["source_id"], dimension["column"])]
        if plan["comparison_window"]:
            comparison_filtered = _apply_time_window(base_filtered, column, plan["comparison_window"])
        filtered = _apply_time_window(base_filtered, column, plan["time_window"])
    filter_seconds = perf_counter() - filter_started

    group_columns = list(dict.fromkeys(alias_for[(item["source_id"], _dimension_key(item))] for item in plan["dimensions"]))
    dimensions_order = [dimension_by_id[item["dimension_id"]] for item in plan["dimensions"]]
    measures_requested = [next(item for item in catalog["measures"] if item["measure_id"] == identifier) for identifier in request["measure_ids"]]
    all_measures = {item["measure_id"]: item for item in catalog["measures"]}
    _measure_order(measures_requested, all_measures)
    if plan.get("rolling_window"):
        rolling_result = _rolling_query_result(
            rolling=plan["rolling_window"], dimensions=dimensions_order, measures=measures_requested,
            frame=base_filtered, fact_id=fact_id, loaded=loaded, alias_for=alias_for,
            dimension_by_id=dimension_by_id, all_measures=all_measures, request=request,
            plan=plan, started=started, revision=revision, project_id=project_id,
        )
        if use_cache:
            cache.put(cache_scope, request, rolling_result)
        return rolling_result
    aggregation_started = perf_counter()
    grouped_values: dict[str, dict[str, Any]] = {}
    grouped_labels: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    measures_by_name = {item["name"]: item for item in measures_requested}
    for measure in measures_requested:
        source_frame = base_filtered if measure.get("aggregation_type") == "semi_additive" else filtered
        window = plan["time_window"] if source_frame is base_filtered else plan["time_window"]
        if measure.get("aggregation_type") == "semi_additive":
            values, labels = _semi_additive_values(
                measure, source_frame, dimensions=dimensions_order, group_columns=group_columns,
                dimension_by_id=dimension_by_id, fact_id=fact_id, loaded=loaded, alias_for=alias_for,
                all_measures=all_measures, window=window, request=request,
            )
        else:
            values, labels = _aggregate_regular_measure(
                measure, source_frame, dimensions=dimensions_order, group_columns=group_columns,
                fact_id=fact_id, loaded=loaded, alias_for=alias_for, all_measures=all_measures,
            )
        grouped_values[measure["name"]] = values
        grouped_labels.update(labels)
    group_tokens = set().union(*(set(values) for values in grouped_values.values()))
    if not dimensions_order:
        group_tokens.add("[]")
    group_count = len(group_tokens)
    if group_count > MAX_QUERY_GROUPS:
        raise AnalyticsQueryError(f"La consulta produciría más de {MAX_QUERY_GROUPS:,} grupos; reduce la cardinalidad o agrega filtros.", 413)
    records: list[dict[str, Any]] = []
    for token in sorted(group_tokens):
        dimension_labels, dimension_keys = grouped_labels.get(token, ({}, {}))
        record = {dimension["name"]: dimension_labels.get(dimension["name"]) for dimension in dimensions_order}
        record["dimension_keys"] = {dimension["dimension_id"]: dimension_keys.get(dimension["dimension_id"]) for dimension in dimensions_order}
        record.update({label: dimension_keys.get(dimension["dimension_id"]) for dimension in dimensions_order if (label := _dimension_key_label(dimension))})
        for measure in measures_requested:
            record[measure["name"]] = grouped_values[measure["name"]].get(token)
        records.append(record)

    def totals_for(frame: pd.DataFrame, window: dict[str, str] | None) -> dict[str, Any]:
        totals: dict[str, Any] = {}
        for measure in measures_requested:
            if measure.get("aggregation_type") == "semi_additive":
                values, _ = _semi_additive_values(
                    measure, base_filtered, dimensions=[], group_columns=[], dimension_by_id=dimension_by_id,
                    fact_id=fact_id, loaded=loaded, alias_for=alias_for, all_measures=all_measures,
                    window=window, request=request,
                )
                totals[measure["name"]] = values.get("[]")
            else:
                totals[measure["name"]] = _serialize(_result_value(
                    measure, _measure_frame(frame, fact_id, loaded, alias_for), all_measures,
                ))
        return totals

    totals = totals_for(filtered, plan["time_window"])
    comparison_result = None
    if comparison_filtered is not None:
        comparison_values: dict[str, dict[str, Any]] = {}
        comparison_labels: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        for measure in measures_requested:
            source_frame = base_filtered if measure.get("aggregation_type") == "semi_additive" else comparison_filtered
            if measure.get("aggregation_type") == "semi_additive":
                values, labels = _semi_additive_values(
                    measure, source_frame, dimensions=dimensions_order, group_columns=group_columns,
                    dimension_by_id=dimension_by_id, fact_id=fact_id, loaded=loaded, alias_for=alias_for,
                    all_measures=all_measures, window=plan["comparison_window"], request=request,
                )
            else:
                values, labels = _aggregate_regular_measure(
                    measure, source_frame, dimensions=dimensions_order, group_columns=group_columns,
                    fact_id=fact_id, loaded=loaded, alias_for=alias_for, all_measures=all_measures,
                )
            comparison_values[measure["name"]] = values
            comparison_labels.update(labels)
        comparison_totals = totals_for(comparison_filtered, plan["comparison_window"])
        absolute_change, percent_change = _comparison_deltas(totals, comparison_totals, measures_requested)
        comparison_tokens = set().union(*(
            set(grouped_values[name]) | set(comparison_values[name]) for name in grouped_values
        ))
        current_tokens = { _group_token(tuple(record.get("dimension_keys", {}).get(item["dimension_id"]) for item in dimensions_order)) for record in records }
        for token in sorted(comparison_tokens - current_tokens):
            dimension_labels, dimension_keys = comparison_labels.get(token, ({}, {}))
            missing_current = {dimension["name"]: dimension_labels.get(dimension["name"]) for dimension in dimensions_order}
            missing_current["dimension_keys"] = {dimension["dimension_id"]: dimension_keys.get(dimension["dimension_id"]) for dimension in dimensions_order}
            missing_current.update({label: dimension_keys.get(dimension["dimension_id"]) for dimension in dimensions_order if (label := _dimension_key_label(dimension))})
            missing_current.update({measure["name"]: None for measure in measures_requested})
            records.append(missing_current)
        group_count = len(records)
        if group_count > MAX_QUERY_GROUPS:
            raise AnalyticsQueryError(f"La comparación produciría más de {MAX_QUERY_GROUPS:,} grupos; reduce la cardinalidad o agrega filtros.", 413)
        comparison_records = []
        for token in sorted(comparison_tokens):
            labels_for_token, keys_for_token = grouped_labels.get(token, comparison_labels.get(token, ({}, {})))
            current_group = {name: grouped_values[name].get(token) for name in grouped_values}
            prior_group = {name: comparison_values[name].get(token) for name in grouped_values}
            group_absolute, group_percent = _comparison_deltas(current_group, prior_group, measures_requested)
            comparison_records.append({
                **{dimension["name"]: labels_for_token.get(dimension["name"]) for dimension in dimensions_order},
                "dimension_keys": {dimension["dimension_id"]: keys_for_token.get(dimension["dimension_id"]) for dimension in dimensions_order},
                "totals": prior_group,
                "absolute_change": group_absolute,
                "percent_change": group_percent,
            })
        comparison_result = {
            "period": plan["comparison_window"]["comparison"],
            "mode": plan["comparison_window"]["mode"],
            "window": {"start": plan["comparison_window"]["start"], "end": plan["comparison_window"]["end"]},
            "current_window": {"start": plan["time_window"]["start"], "end": plan["time_window"]["end"]},
            "totals": comparison_totals,
            "absolute_change": absolute_change,
            "percent_change": percent_change,
            "records": comparison_records,
        }
    aggregation_seconds = perf_counter() - aggregation_started

    sort_by = request.get("sort_by", [])
    valid_sort_names = {item["name"] for item in dimensions_order} | {item["name"] for item in measures_requested}
    if sort_by and (len(sort_by) > 5 or any(item.get("field") not in valid_sort_names or item.get("direction") not in {"asc", "desc"} for item in sort_by)):
        raise AnalyticsQueryError("El ordenamiento solicita un campo o dirección no permitidos.")
    numeric_fields = {
        item["name"] for item in measures_requested
        if item.get("result_type", "number") in {"number", "integer", "decimal", "currency"}
    } | {
        item["name"] for item in dimensions_order
        if item.get("data_type") in {"number", "integer", "int", "float", "decimal", "currency"}
    }
    records = _sort_records(records, sort_by, numeric_fields)
    detail_rows = len(records)
    detail_records = records
    matrix_started = perf_counter()
    matrix_data = _build_matrix(
        detail_records, request=request, catalog=catalog, relationships=relationships, sources=sources,
        source_loader=source_loader, owner_id=owner_id, company_id=company_id,
        project_id=project_id, revision=revision,
    )
    matrix_seconds = perf_counter() - matrix_started if matrix_data is not None else 0.0
    subtotal_diagnostics: list[str] = []
    subtotal_seconds = 0.0
    if request.get("include_subtotals") and dimensions_order and not request.get("drill_context"):
        subtotal_started = perf_counter()
        records, subtotal_diagnostics = _append_subtotals(
            records, totals=totals, dimensions=dimensions_order, request=request, catalog=catalog,
            relationships=relationships, sources=sources, source_loader=source_loader,
            owner_id=owner_id, company_id=company_id, project_id=project_id, revision=revision,
        )
        subtotal_seconds = perf_counter() - subtotal_started
    offset, limit = int(request.get("offset", 0)), int(request.get("limit", 100))
    result = {
        "project_id": project_id,
        "revision": revision,
        "plan": plan,
        "columns": ([name for item in dimensions_order for name in (item["name"], _dimension_key_label(item)) if name]
                    + [item["name"] for item in measures_requested]
                    + (["row_type", "subtotal_level"] if request.get("include_subtotals") and dimensions_order and not request.get("drill_context") else [])),
        "records": records[offset:offset + limit],
        "total_rows": len(records),
        "detail_rows": detail_rows,
        "totals": totals,
        "comparison": comparison_result,
        "matrix": matrix_data,
        "offset": offset,
        "limit": limit,
        "performance": {
            "planning_ms": round((filter_started - started) * 1000, 3),
            "filtering_ms": round(filter_seconds * 1000, 3),
            "aggregation_ms": round(aggregation_seconds * 1000, 3),
            "total_ms": round((perf_counter() - started) * 1000, 3),
            "input_rows": len(loaded[fact_id]),
            "filtered_rows": len(filtered),
            "groups": group_count,
            "engine": "pandas",
            "matrix_ms": round(matrix_seconds * 1000, 3),
            "subtotal_ms": round(subtotal_seconds * 1000, 3),
        },
        "cache": "miss",
    }
    _comparison_page(result.get("comparison"), result["records"], dimensions_order)
    if subtotal_diagnostics:
        result["subtotal_diagnostics"] = subtotal_diagnostics
    if use_cache:
        cache.put(cache_scope, request, result)
    return result


def run_drillthrough(
    *, catalog: dict, relationships: list[dict], sources: list[dict], measure_id: str,
    request: dict, dimension_keys: dict[str, Any], columns: list[str], columns_by_source: dict[str, list[str]] | None = None,
    search: str = "", sort_by: list[dict] | None = None,
    sort_by_by_source: dict[str, list[dict]] | None = None, offset: int, limit: int,
    source_loader: Callable[[str], pd.DataFrame],
) -> dict:
    """Reconstruye filas autorizadas por hecho, sin unir tablas de hechos entre sí."""
    measure_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}
    selected = measure_by_id.get(measure_id)
    if selected is None or selected.get("active") is not True:
        raise AnalyticsQueryError("La medida de detalle no existe o está inactiva.", 404)
    query = deepcopy(request)
    query["measure_ids"] = [measure_id]
    query["fact_source_id"] = None
    query["matrix"] = None
    query["include_subtotals"] = False
    query["offset"], query["limit"] = 0, MAX_QUERY_GROUPS
    rolling = query.get("rolling_window")
    visible_dimensions = set(query.get("dimension_ids", []))
    if rolling:
        visible_dimensions.add(rolling.get("dimension_id"))
    if not set(dimension_keys).issubset(visible_dimensions):
        raise AnalyticsQueryError("El detalle solo admite dimensiones presentes en el contexto consultado.")

    special_date_keys: dict[str, Any] = {}
    filters = list(query.get("filters", []))
    dimension_by_id = {item["dimension_id"]: item for item in catalog.get("dimensions", [])}
    for identifier, value in dimension_keys.items():
        dimension = dimension_by_id.get(identifier)
        if dimension is None:
            raise AnalyticsQueryError("La celda seleccionada referencia una dimensión no disponible.")
        if value is not None and dimension.get("data_type") in {"date", "datetime", "timestamp"}:
            special_date_keys[identifier] = value
        else:
            filters.append({"dimension_id": identifier, "operator": "is_null" if value is None else "eq", "value": value})
    query["filters"] = filters
    initial_plan = build_query_plan(catalog, relationships, sources, query)

    def dependencies(identifier: str, seen: set[str] | None = None) -> set[str]:
        seen = seen or set()
        if identifier in seen:
            raise AnalyticsQueryError("Se detectó una dependencia circular entre medidas.")
        definition = measure_by_id[identifier]
        values = {identifier}
        for dependency_id in definition.get("dependencies", []):
            values.update(dependencies(dependency_id, seen | {identifier}))
        return values

    if initial_plan.get("fact_plans"):
        descriptors = [
            {"fact_source_id": item["fact_source_id"], "measure_ids": item["measure_ids"]}
            for item in initial_plan["fact_plans"]
        ]
    else:
        closure = dependencies(measure_id)
        fact_id = initial_plan["fact_source_id"]
        local_ids = [identifier for identifier in closure if measure_by_id[identifier]["source_id"] == fact_id]
        descriptors = [{"fact_source_id": fact_id, "measure_ids": local_ids}]

    component_results = []
    for descriptor in descriptors:
        fact_id = descriptor["fact_source_id"]
        component_query = {**query, "fact_source_id": fact_id, "measure_ids": descriptor["measure_ids"]}
        plan = build_query_plan(catalog, relationships, sources, component_query)
        source_by_id = {str(item["source_id"]): item for item in sources}
        table_by_id = {item["source_id"]: item for item in catalog.get("tables", [])}
        loaded: dict[str, pd.DataFrame] = {}
        full_fact = _source_frame(source_loader, fact_id)
        fact_columns = (columns_by_source or {}).get(fact_id, columns)
        requested_columns = fact_columns or list(full_fact.columns[:25])
        available_columns = list(full_fact.columns[:200])
        columns_truncated = len(full_fact.columns) > len(available_columns)
        if fact_columns and (len(set(fact_columns)) != len(fact_columns) or any(column not in full_fact.columns for column in fact_columns)):
            raise AnalyticsQueryError("Una columna solicitada no pertenece a la fuente autorizada.")
        if len(requested_columns) > 25:
            raise AnalyticsQueryError("El detalle admite como máximo 25 columnas; selecciona un subconjunto.", 413)
        for source_id in plan["table_ids"]:
            if source_id not in source_by_id:
                raise AnalyticsQueryError("El detalle solicita una fuente fuera del proyecto.", 404)
            frame = full_fact if source_id == fact_id else _source_frame(source_loader, source_id)
            projection = set(plan["projection"].get(source_id, []))
            if source_id == fact_id:
                projection.update(requested_columns)
            if projection - set(frame.columns):
                raise AnalyticsQueryError("El esquema cambió; no se puede recuperar el detalle solicitado.", 409)
            if len(frame) > MAX_QUERY_ROWS:
                raise AnalyticsQueryError("La fuente supera el límite de filas para investigar el detalle.", 413)
            loaded[source_id] = frame.loc[:, sorted(projection)].copy(deep=False)
        del full_fact
        memory = sum(int(frame.memory_usage(index=True, deep=True).sum()) for frame in loaded.values())
        if memory > MAX_QUERY_MEMORY_BYTES:
            raise AnalyticsQueryError("El detalle supera el presupuesto de memoria de la consulta.", 413)

        source_index = {source_id: index for index, source_id in enumerate(sorted(loaded))}
        alias_for: dict[tuple[str, str], str] = {}
        aliased: dict[str, pd.DataFrame] = {}
        for source_id, frame in loaded.items():
            aliases = []
            for index, column in enumerate(frame.columns):
                alias = f"__arex_{source_index[source_id]}_{index}"
                alias_for[(source_id, str(column))] = alias
                aliases.append(alias)
            copy = frame.copy(deep=False)
            copy.columns = aliases
            aliased[source_id] = copy
        result_frame = aliased[fact_id]
        joined_sources = {fact_id}
        join_paths = []
        for dimension in [*plan["dimensions"], *[
            dimension_by_id[item["dimension_id"]] for item in plan["filters"]
        ]]:
            join_paths.extend(_unique_path(fact_id, dimension["source_id"], relationships, table_by_id))
        for current_id, target_id, relation in sorted(
            join_paths,
            key=lambda item: (len(_unique_path(fact_id, item[1], relationships, table_by_id)), item[1], item[0]),
        ):
            if target_id in joined_sources:
                continue
            if current_id not in joined_sources:
                raise AnalyticsQueryError("No se pudo resolver el camino autorizado para el detalle.")
            left_columns, right_columns = _join_key_names(relation, current_id)
            left_keys = [alias_for[(current_id, column)] for column in left_columns]
            right_keys = [alias_for[(target_id, column)] for column in right_columns]
            right_frame = aliased[target_id]
            if right_frame[right_keys].isna().any(axis=1).any() or right_frame.duplicated(right_keys).any():
                right_frame = right_frame.loc[right_frame[right_keys].notna().all(axis=1)]
                if right_frame.duplicated(right_keys).any():
                    raise AnalyticsQueryError("La dimensión contiene claves repetidas; se bloqueó el detalle para evitar multiplicación.")
            try:
                result_frame = PANDAS_ADAPTER.left_join(result_frame, right_frame, left_keys, right_keys)
            except (KeyError, ValueError, TypeError, pd.errors.MergeError) as exc:
                raise AnalyticsQueryError("No se pudo aplicar la relación autorizada al detalle.") from exc
            joined_sources.add(target_id)
            if len(result_frame) > MAX_QUERY_ROWS or int(result_frame.memory_usage(index=True, deep=True).sum()) > MAX_QUERY_MEMORY_BYTES:
                raise AnalyticsQueryError("El join de detalle supera los límites de recursos.", 413)

        pre_time_frame = result_frame
        for item in plan["filters"]:
            dimension = dimension_by_id[item["dimension_id"]]
            column = alias_for[(dimension["source_id"], _dimension_key(dimension))]
            value = _coerce_filter_value(item.get("value"), dimension.get("data_type", ""), item["operator"])
            series = result_frame[column]
            if dimension.get("data_type") in {"date", "datetime", "timestamp"}:
                series = pd.to_datetime(series, errors="coerce")
            result_frame = PANDAS_ADAPTER.filter(result_frame, _filter_mask(series, item["operator"], value))
        pre_time_frame = result_frame
        if plan["time_window"]:
            temporal = component_query["time_context"]
            dimension = dimension_by_id[temporal["dimension_id"]]
            temporal_alias = alias_for[(dimension["source_id"], dimension["column"])]
            result_frame = _apply_time_window(result_frame, temporal_alias, plan["time_window"])
        for identifier, value in special_date_keys.items():
            dimension = dimension_by_id[identifier]
            temporal_alias = alias_for[(dimension["source_id"], dimension["column"])]
            selected_key = str(value)
            try:
                if re.fullmatch(r"\d{4}-\d{2}", selected_key):
                    first = date.fromisoformat(f"{selected_key}-01")
                    last = _month_start_shift(first, 1) - timedelta(days=1)
                else:
                    first = date.fromisoformat(selected_key[:10])
                    last = first
            except ValueError as exc:
                raise AnalyticsQueryError("La clave temporal de la celda no es válida.") from exc
            dates = pd.to_datetime(result_frame[temporal_alias], errors="coerce").dt.date
            result_frame = result_frame.loc[dates.between(first, last)]

        semi_measures = [measure_by_id[item] for item in descriptor["measure_ids"]
                         if measure_by_id[item].get("aggregation_type") == "semi_additive"]
        if semi_measures:
            if len(semi_measures) != 1:
                raise AnalyticsQueryError("No se puede identificar de forma inequívoca la política de snapshots del detalle.")
            semi = semi_measures[0]
            config = semi.get("semi_additive") or {}
            current = pre_time_frame
            temporal_dimension = dimension_by_id[config.get("temporal_dimension_id")]
            temporal_alias = alias_for[(temporal_dimension["source_id"], temporal_dimension["column"])]
            if plan["time_window"]:
                window = plan["time_window"]
            elif rolling:
                selected_key = special_date_keys.get(rolling["dimension_id"])
                if selected_key:
                    selected_str = str(selected_key)
                    if re.fullmatch(r"\d{4}-\d{2}", selected_str):
                        first = date.fromisoformat(f"{selected_str}-01")
                        last = _month_start_shift(first, 1) - timedelta(days=1)
                    else:
                        first = last = date.fromisoformat(selected_str[:10])
                    window = {"start": first.isoformat(), "end": last.isoformat()}
                else:
                    raise AnalyticsQueryError("Selecciona un período para investigar snapshots semiaditivos.")
            else:
                raise AnalyticsQueryError("El detalle semiaditivo requiere una fecha de corte.")
            dates = pd.to_datetime(current[temporal_alias], errors="coerce").dt.date
            start_date, end_date = date.fromisoformat(window["start"]), date.fromisoformat(window["end"])
            scope = config.get("snapshot_scope")
            if scope == "within_period":
                eligible = current.loc[dates.between(start_date, end_date)]
            elif scope == "exact_date":
                eligible = current.loc[dates.eq(end_date)]
            else:
                eligible = current.loc[dates.le(end_date)]
            entity_aliases = [
                alias_for[(dimension_by_id[item]["source_id"], _dimension_key(dimension_by_id[item]))]
                for item in config.get("entity_dimension_ids", [])
            ]
            if not entity_aliases:
                raise AnalyticsQueryError("La política semiaditiva no declara claves de entidad para el detalle.")
            if config.get("missing_date_policy") == "error" and dates.isna().any():
                raise AnalyticsQueryError("Hay snapshots sin fecha y la política semiaditiva exige error.")
            if config.get("missing_entity_policy") == "error" and current[entity_aliases].isna().any(axis=1).any():
                raise AnalyticsQueryError("Hay snapshots sin clave de entidad y la política semiaditiva exige error.")
            value_measure = semi
            visited_measures: set[str] = set()
            match = None
            while value_measure["measure_id"] not in visited_measures:
                visited_measures.add(value_measure["measure_id"])
                expression = value_measure.get("expression", "")
                match = re.fullmatch(r"\s*SUM\(\s*([^()]+?)\s*\)\s*", expression, flags=re.IGNORECASE)
                if match:
                    break
                dependency = re.fullmatch(r'\s*MEASURE\("([^"]+)"\)\s*', expression)
                if not dependency or dependency.group(1) not in measure_by_id:
                    match = None
                    break
                value_measure = measure_by_id[dependency.group(1)]
            if not match:
                raise AnalyticsQueryError("El detalle de saldo solo está habilitado para SUM directo verificable.")
            value_alias = alias_for[(value_measure["source_id"], match.group(1).strip())]
            universe_frame = current.loc[dates.notna() & dates.le(end_date)]
            all_entities = set(map(tuple, universe_frame[entity_aliases].dropna().drop_duplicates().itertuples(index=False, name=None)))
            snapshot_entities = set(map(tuple, eligible[entity_aliases].drop_duplicates().itertuples(index=False, name=None)))
            if scope == "within_period" and config.get("carry_forward"):
                missing_entities = all_entities - snapshot_entities
                if missing_entities:
                    history_dates = pd.to_datetime(pre_time_frame[temporal_alias], errors="coerce").dt.date
                    prior = pre_time_frame.loc[history_dates.lt(start_date) & history_dates.le(end_date)]
                    prior = prior.sort_values([*entity_aliases, temporal_alias], kind="stable")
                    carried = []
                    if not prior.empty:
                        for entity in missing_entities:
                            key = entity if isinstance(entity, tuple) else (entity,)
                            mask = pd.Series(True, index=prior.index)
                            for column, value in zip(entity_aliases, key, strict=True):
                                mask &= prior[column].isna() if pd.isna(value) else prior[column].eq(value)
                            rows = prior.loc[mask]
                            if not rows.empty:
                                latest_date = pd.to_datetime(rows[temporal_alias], errors="coerce").dt.date.max()
                                carried.append(rows.loc[pd.to_datetime(rows[temporal_alias], errors="coerce").dt.date.eq(latest_date)])
                    if carried:
                        eligible = pd.concat([eligible, *carried], axis=0).sort_index(kind="stable")
            snapshot_entities = set(map(tuple, eligible[entity_aliases].drop_duplicates().itertuples(index=False, name=None)))
            if scope == "global_common_date" and not eligible.empty:
                selected_date = pd.to_datetime(eligible[temporal_alias], errors="coerce").dt.date.max()
                eligible = eligible.loc[pd.to_datetime(eligible[temporal_alias], errors="coerce").dt.date.eq(selected_date)]
            if eligible.duplicated([*entity_aliases, temporal_alias]).any():
                raise AnalyticsQueryError("Hay snapshots duplicados por entidad y fecha; no se elige un registro arbitrario.")
            snapshot_entities = set(map(tuple, eligible[entity_aliases].drop_duplicates().itertuples(index=False, name=None)))
            if config.get("missing_entity_policy") == "error" and all_entities - snapshot_entities:
                raise AnalyticsQueryError("Hay entidades sin snapshot aplicable al detalle solicitado.")
            eligible = eligible.loc[eligible[value_alias].notna()]
            if scope in {"until_cutoff", "within_period"} and config.get("policy") != "snapshot_average" and not eligible.empty:
                sort_columns = [*entity_aliases, temporal_alias]
                ascending = [True] * len(entity_aliases) + [config.get("policy") in {"first_non_null", "opening_balance"}]
                eligible = eligible.sort_values(sort_columns, ascending=ascending, kind="stable")
                eligible = eligible.drop_duplicates(entity_aliases, keep="first")
            result_frame = eligible

        selected_aliases = [alias_for[(fact_id, column)] for column in requested_columns]
        if search:
            search_mask = result_frame[selected_aliases].astype("string").apply(
                lambda column: column.str.contains(search, case=False, regex=False, na=False)
            ).any(axis=1)
            result_frame = result_frame.loc[search_mask]
        source_sort = (sort_by_by_source or {}).get(fact_id, sort_by or [])
        sort_columns = []
        sort_ascending = []
        for item in source_sort:
            if item.get("field") not in requested_columns:
                raise AnalyticsQueryError("El ordenamiento solo puede usar columnas visibles del detalle.")
            sort_columns.append(alias_for[(fact_id, item["field"])])
            sort_ascending.append(item.get("direction", "asc") != "desc")
        if sort_columns:
            result_frame = result_frame.sort_values(sort_columns, ascending=sort_ascending, kind="stable", na_position="last")

        selected_columns = requested_columns
        total_rows = len(result_frame)
        records = [
            {column: _serialize(value) for column, value in zip(selected_columns, row, strict=True)}
            for row in result_frame[selected_aliases].iloc[offset:offset + limit].itertuples(index=False, name=None)
        ]
        local_measures = [measure_by_id[item] for item in descriptor["measure_ids"]]
        component_results.append({
            "source_id": fact_id,
            "source_name": source_by_id[fact_id].get("logical_name", fact_id),
            "measure_ids": descriptor["measure_ids"],
            "measure_definitions": [{"measure_id": item["measure_id"], "name": item["name"],
                                     "formula": item.get("formula_documentation") or item["expression"]}
                                    for item in local_measures],
            "columns": selected_columns,
            "available_columns": available_columns,
            "columns_truncated": columns_truncated,
            "total_rows": total_rows,
            "records": records,
            "offset": offset,
            "limit": limit,
            "traceability": "Filas autorizadas del hecho; los hechos múltiples se presentan por separado y no se unen.",
        })
    return {
        "measure_id": measure_id,
        "measure_name": selected["name"],
        "formula": selected.get("formula_documentation") or selected["expression"],
        "dimensions": dimension_keys,
        "filters": query.get("filters", []),
        "time_context": query.get("time_context"),
        "rolling_window": rolling,
        "components": component_results,
        "diagnostics": ["El backend volvió a validar el contexto y los permisos del proyecto.",
                        "En medidas compuestas, cada hecho se devuelve por separado; no representa una lista única de transacciones."],
    }