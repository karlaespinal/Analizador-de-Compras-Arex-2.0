"""Detección explicable y validación de relaciones entre fuentes."""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import numpy as np
import pandas as pd

from core.carga import normalizar

WEIGHTS = {
    "value_match": 0.30,
    "referential_integrity": 0.20,
    "uniqueness": 0.15,
    "semantic_compatibility": 0.15,
    "header_similarity": 0.10,
    "type_compatibility": 0.05,
    "pattern_compatibility": 0.05,
}
MAX_CANDIDATES = 250
MAX_KEY_VALUES = 250_000
CANDIDATE_SAMPLE_SIZE = 5_000
MAX_CANDIDATE_COLUMNS = 400
MAX_CANDIDATE_COMPARISONS = 20_000
SAMPLE_SIZE = 8


class RelationshipConfigurationError(RuntimeError):
    """Pesos semánticos inválidos en la configuración del backend."""


class RelationshipLimitError(ValueError):
    """El proyecto excedió los límites seguros de detección de relaciones."""


def get_relationship_weights() -> dict[str, float]:
    """Lee pesos del backend y los normaliza; el cliente no puede alterarlos."""
    raw = os.getenv("AREX_CONSOLIDATION_RELATIONSHIP_WEIGHTS", "").strip()
    if not raw:
        return dict(WEIGHTS)
    try:
        configured = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RelationshipConfigurationError("AREX_CONSOLIDATION_RELATIONSHIP_WEIGHTS no contiene JSON válido.") from exc
    if not isinstance(configured, dict) or set(configured) != set(WEIGHTS):
        raise RelationshipConfigurationError("La configuración de pesos debe incluir exactamente todos los componentes conocidos.")
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 for value in configured.values()):
        raise RelationshipConfigurationError("Los pesos deben ser números finitos no negativos.")
    total = sum(configured.values())
    if total <= 0:
        raise RelationshipConfigurationError("La suma de los pesos debe ser mayor que cero.")
    return {name: float(value) / total for name, value in configured.items()}

_DOMAIN_TOKENS = {
    "product": {"art", "articulo", "articulos", "item", "items", "producto", "productos", "product", "products", "sku"},
    "customer": {"cliente", "clientes", "customer", "customers", "client", "clients", "cli"},
    "seller": {"vendedor", "vendedores", "seller", "sellers", "vend"},
    "supplier": {"proveedor", "proveedores", "supplier", "suppliers", "vendor", "vendors", "prov"},
    "warehouse": {"almacen", "almacenes", "warehouse", "warehouses", "bodega", "bodegas"},
    "branch": {"sucursal", "sucursales", "branch", "branches"},
    "zone": {"zona", "zonas", "zone", "zones", "region", "regions"},
    "document": {"factura", "invoice", "documento", "document", "orden", "order"},
    "period": {"fecha", "date", "periodo", "period", "mes", "month", "anio", "year"},
}
_KEY_TOKENS = {"id", "codigo", "cod", "code", "key", "ref", "referencia", "numero", "nro", "num", "sku"}
_FACT_TOKENS = {"venta", "ventas", "sales", "compra", "compras", "purchase", "invoice", "factura", "transaccion", "movimiento"}
_MASTER_TOKENS = {"catalogo", "maestro", "master", "clientes", "cliente", "articulos", "articulo", "productos", "producto", "proveedores", "proveedor", "vendedores", "vendedor", "almacenes", "almacen", "zonas", "zona", "sucursales", "sucursal"}


def _tokens(value: Any) -> set[str]:
    return {token for token in normalizar(value).split("_") if token}


def _domain(value: Any) -> str | None:
    tokens = _tokens(value)
    for domain, aliases in _DOMAIN_TOKENS.items():
        if tokens.intersection(aliases):
            return domain
    return None


def _table_role(value: Any) -> str | None:
    tokens = _tokens(value)
    if tokens.intersection(_FACT_TOKENS):
        return "fact"
    if tokens.intersection(_MASTER_TOKENS):
        return "master"
    return None


def _is_key_like(column: Any) -> bool:
    tokens = _tokens(column)
    return bool(tokens.intersection(_KEY_TOKENS) or _domain(column))


def _key(value: Any) -> str | None:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    try:
        missing = pd.isna(value)
        if isinstance(missing, (bool, np.bool_)) and missing:
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if value.is_integer():
            return str(int(value))
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat().casefold()
    normalized = unicodedata.normalize("NFKC", str(value)).strip().casefold()
    return normalized or None


def _key_series(dataframe: pd.DataFrame, columns: list[str]) -> list[tuple[str, ...] | None]:
    values = []
    for row in dataframe[columns].itertuples(index=False, name=None):
        key = tuple(_key(value) for value in row)
        values.append(None if any(value is None for value in key) else key)
    return values


def _duplicates(keys: list[tuple[str, ...] | None]) -> int:
    present = [key for key in keys if key is not None]
    return len(present) - len(set(present))


def _coverage(source_keys: list[tuple[str, ...] | None], target_keys: list[tuple[str, ...] | None]) -> dict:
    source_values = [value for value in source_keys if value is not None]
    target_values = [value for value in target_keys if value is not None]
    source_set = set(source_values)
    target_set = set(target_values)
    common = source_set.intersection(target_set)
    matched_rows = sum(value in target_set for value in source_values)
    return {
        "source_non_null": len(source_values),
        "target_non_null": len(target_values),
        "source_nulls": len(source_keys) - len(source_values),
        "target_nulls": len(target_keys) - len(target_values),
        "source_unique": len(source_set),
        "target_unique": len(target_set),
        "matched_unique": len(common),
        "matched_records": matched_rows,
        "unmatched_records": len(source_values) - matched_rows,
        "unique_value_coverage": len(common) / len(source_set) if source_set else 0.0,
        "row_coverage": matched_rows / len(source_values) if source_values else 0.0,
        "source_duplicates": _duplicates(source_keys),
        "target_duplicates": _duplicates(target_keys),
        "common_values": common,
        "source_set": source_set,
        "target_set": target_set,
    }


def _pattern(value: Any) -> str:
    result = re.sub(r"\d", "9", str(value))
    return re.sub(r"[A-Za-zÀ-ÿ]", "A", result)


def _pattern_score(source_values: set[tuple[str, ...]], target_values: set[tuple[str, ...]]) -> float:
    source_patterns = Counter(_pattern(part) for value in source_values for part in value)
    target_patterns = Counter(_pattern(part) for value in target_values for part in value)
    if not source_patterns or not target_patterns:
        return 0.0
    source_top = {pattern for pattern, _ in source_patterns.most_common(5)}
    target_top = {pattern for pattern, _ in target_patterns.most_common(5)}
    return len(source_top.intersection(target_top)) / max(len(source_top), len(target_top))


def _confidence_band(score: int) -> str:
    if score >= 95:
        return "very_high"
    if score >= 85:
        return "high"
    if score >= 70:
        return "review"
    if score >= 50:
        return "low"
    return "not_recommended"


def _direction(left: dict, right: dict, left_unique: float, right_unique: float) -> tuple[dict, dict]:
    left_role = _table_role(left["logical_name"])
    right_role = _table_role(right["logical_name"])
    if left_role == "fact" and right_role == "master":
        return left, right
    if right_role == "fact" and left_role == "master":
        return right, left
    if left_role == "master" and right_role != "master":
        return right, left
    if right_role == "master" and left_role != "master":
        return left, right
    if left_unique <= right_unique:
        return left, right
    return right, left


def _relationship_evidence(
    source: dict,
    source_column: str,
    source_keys: list[tuple[str, ...] | None],
    target: dict,
    target_column: str,
    target_keys: list[tuple[str, ...] | None],
    expected_cardinality: str | None = None,
    weights: dict[str, float] | None = None,
) -> dict:
    coverage = _coverage(source_keys, target_keys)
    source_valid = coverage["source_non_null"]
    target_valid = coverage["target_non_null"]
    source_unique_ratio = coverage["source_unique"] / source_valid if source_valid else 0.0
    target_unique_ratio = coverage["target_unique"] / target_valid if target_valid else 0.0
    source_normalized = normalizar(source_column).replace("_", "")
    target_normalized = normalizar(target_column).replace("_", "")
    header_similarity = SequenceMatcher(None, source_normalized, target_normalized).ratio()
    source_domain = _domain(source_column) or _domain(source["logical_name"])
    target_domain = _domain(target_column) or _domain(target["logical_name"])
    if source_domain and source_domain == target_domain:
        semantic_score = 1.0
    elif not source_domain or not target_domain:
        semantic_score = 0.65
    else:
        semantic_score = 0.0
    source_dtype = str(source["dataframe"][source_column].dtype)
    target_dtype = str(target["dataframe"][target_column].dtype)
    numeric_types = ("int", "float", "uint", "decimal")
    source_numeric = any(token in source_dtype.casefold() for token in numeric_types)
    target_numeric = any(token in target_dtype.casefold() for token in numeric_types)
    type_score = 1.0 if source_numeric == target_numeric else 0.75
    pattern_score = _pattern_score(coverage["source_set"], coverage["target_set"])
    components = {
        "value_match": coverage["unique_value_coverage"],
        "referential_integrity": coverage["row_coverage"],
        "uniqueness": target_unique_ratio,
        "semantic_compatibility": semantic_score,
        "header_similarity": header_similarity,
        "type_compatibility": type_score,
        "pattern_compatibility": pattern_score,
    }
    weights = weights or get_relationship_weights()
    score = round(sum(components[name] * weight for name, weight in weights.items()) * 100)
    if source_unique_ratio == 1 and target_unique_ratio == 1:
        cardinality = "1:1"
    elif target_unique_ratio == 1:
        cardinality = "N:1"
    elif source_unique_ratio == 1:
        cardinality = "1:N"
    else:
        cardinality = "N:N"
    target_key = (target["source_id"], target_column)
    source_key = (source["source_id"], source_column)
    relationship_id = str(uuid5(NAMESPACE_URL, f"arex:{source_key!r}->{target_key!r}"))
    warnings = []
    if coverage["target_duplicates"] and cardinality != "1:N":
        warnings.append("La clave de destino contiene duplicados y puede multiplicar filas de origen.")
    if coverage["target_nulls"]:
        warnings.append(f"La clave de destino contiene {coverage['target_nulls']} valores nulos.")
    if coverage["unmatched_records"]:
        warnings.append(f"{coverage['unmatched_records']} registros de origen no encuentran correspondencia.")
    if cardinality == "N:N":
        warnings.append("La cardinalidad muchos a muchos requiere revisión y puede multiplicar medidas.")
    if expected_cardinality and expected_cardinality != cardinality:
        warnings.append(f"La cardinalidad observada ({cardinality}) no coincide con la indicada ({expected_cardinality}).")
    if semantic_score == 0:
        warnings.append("El contexto semántico de las columnas es contradictorio.")
    if not coverage["matched_records"]:
        warnings.append("No se encontraron valores coincidentes.")
    if coverage["source_non_null"] > MAX_KEY_VALUES or coverage["target_non_null"] > MAX_KEY_VALUES:
        warnings.append("La fuente supera el umbral habitual de tamaño; la puntuación se calculó sobre los valores completos y conviene vigilar el consumo de recursos.")
    source_counts = Counter(value for value in source_keys if value is not None)
    target_counts = Counter(value for value in target_keys if value is not None)
    common_values = coverage["common_values"]
    sample_matches = [
        {
            "value": value[0],
            "source_rows": source_counts[value],
            "target_rows": target_counts[value],
        }
        for value in sorted(common_values)[:SAMPLE_SIZE]
    ]
    unmatched_values = [value for value in coverage["source_set"] if value not in coverage["target_set"]]
    sample_unmatched = [
        {"value": value[0], "source_rows": source_counts[value]}
        for value in sorted(unmatched_values)[:SAMPLE_SIZE]
    ]
    source_name = source["logical_name"]
    target_name = target["logical_name"]
    explanation = (
        f"{coverage['unique_value_coverage']:.0%} de los valores únicos de {source_name}.{source_column} "
        f"existen en {target_name}.{target_column}; la cobertura por filas es {coverage['row_coverage']:.0%}."
    )
    return {
        "relationship_id": relationship_id,
        "source_id": source["source_id"],
        "source_table": source_name,
        "source_columns": [source_column],
        "target_id": target["source_id"],
        "target_table": target_name,
        "target_columns": [target_column],
        "cardinality": cardinality,
        "valid": bool(
            coverage["matched_records"] > 0
            and cardinality != "N:N"
            and (expected_cardinality is None or expected_cardinality == cardinality)
        ),
        "filter_direction": "single",
        "confidence": score,
        "confidence_band": _confidence_band(score),
        "evidence": components,
        "source_rows": len(source["dataframe"]),
        "target_rows": len(target["dataframe"]),
        "matched_unique_values": coverage["matched_unique"],
        "matched_records": coverage["matched_records"],
        "unmatched_records": coverage["unmatched_records"],
        "unique_value_coverage": round(coverage["unique_value_coverage"], 6),
        "row_coverage": round(coverage["row_coverage"], 6),
        "source_unique_values": coverage["source_unique"],
        "target_unique_values": coverage["target_unique"],
        "source_duplicates": coverage["source_duplicates"],
        "target_duplicates": coverage["target_duplicates"],
        "source_nulls": coverage["source_nulls"],
        "target_nulls": coverage["target_nulls"],
        "risk_of_multiplication": _multiplication_risk(coverage, cardinality, expected_cardinality),
        "sample_matches": sample_matches,
        "sample_unmatched": sample_unmatched,
        "warnings": warnings,
        "explanation": explanation,
        "status": "proposed",
        "validation_state": "full",
        "created_by": "automatic",
    }


def detect_relationship_candidates(tables: list[dict]) -> list[dict]:
    """Compara solo columnas tipo clave entre tablas distintas y devuelve indicios pendientes."""
    weights = get_relationship_weights()
    columns = []
    for table in tables:
        dataframe = table["dataframe"]
        for column in dataframe.columns:
            if not _is_key_like(column):
                continue
            if len(columns) >= MAX_CANDIDATE_COLUMNS:
                raise RelationshipLimitError(
                    f"La detección admite hasta {MAX_CANDIDATE_COLUMNS} columnas candidatas por proyecto. Reduce las fuentes o sus campos llave."
                )
            series = dataframe[column]
            sampled = len(series) > CANDIDATE_SAMPLE_SIZE
            if sampled:
                series = series.sample(CANDIDATE_SAMPLE_SIZE, random_state=0)
            candidate_values = []
            for value in series:
                normalized = _key(value)
                if normalized is not None:
                    candidate_values.append((normalized,))
            if len(dataframe) > MAX_KEY_VALUES:
                sampled = True
            columns.append({
                "table": table,
                "column": str(column),
                "keys": candidate_values,
                "sampled": sampled,
                "domain": _domain(column) or _domain(table["logical_name"]),
            })

    suggestions = []
    examined = 0
    compared = 0
    for index, left in enumerate(columns):
        for right in columns[index + 1:]:
            if left["table"]["source_id"] == right["table"]["source_id"]:
                continue
            if left["domain"] and right["domain"] and left["domain"] != right["domain"]:
                continue
            left_name = normalizar(left["column"]).replace("_", "")
            right_name = normalizar(right["column"]).replace("_", "")
            similarity = SequenceMatcher(None, left_name, right_name).ratio()
            same_domain = bool(left["domain"] and left["domain"] == right["domain"])
            if not same_domain and similarity < 0.18:
                continue
            compared += 1
            if compared > MAX_CANDIDATE_COMPARISONS:
                raise RelationshipLimitError(
                    f"La detección superó {MAX_CANDIDATE_COMPARISONS} pares compatibles. Revisa las fuentes y vuelve a intentarlo."
                )
            left_keys = left["keys"]
            right_keys = right["keys"]
            left_values = set(left_keys)
            right_values = set(right_keys)
            overlap = left_values.intersection(right_values)
            if not overlap:
                continue
            examined += 1
            if examined > MAX_CANDIDATES:
                break
            left_unique = len(left_values) / max(1, len(left_keys))
            right_unique = len(right_values) / max(1, len(right_keys))
            source_meta, target_meta = _direction(left["table"], right["table"], left_unique, right_unique)
            if source_meta["source_id"] == left["table"]["source_id"]:
                source_column, target_column = left["column"], right["column"]
            else:
                source_column, target_column = right["column"], left["column"]
            if source_meta["source_id"] == left["table"]["source_id"]:
                source_keys, target_keys = left["keys"], right["keys"]
            else:
                source_keys, target_keys = right["keys"], left["keys"]
            suggestion = _relationship_evidence(
                source_meta, source_column, source_keys,
                target_meta, target_column, target_keys,
                weights=weights,
            )
            suggestion["validation_state"] = "sampled" if left["sampled"] or right["sampled"] else "full"
            suggestion["candidate_discovery_sampled"] = bool(left["sampled"] or right["sampled"])
            if suggestion["candidate_discovery_sampled"]:
                suggestion["warnings"].append("La búsqueda y puntuación iniciales usan una muestra reproducible; valida todas las filas antes de confirmar.")
            suggestions.append(suggestion)
        if examined > MAX_CANDIDATES:
            break
    suggestions.sort(key=lambda item: (-item["confidence"], item["source_table"], item["source_columns"]))
    return suggestions


def score_single_relationship(
    source_id: str,
    source_name: str,
    source: pd.DataFrame,
    source_column: str,
    target_id: str,
    target_name: str,
    target: pd.DataFrame,
    target_column: str,
    expected_cardinality: str | None = None,
) -> dict:
    """Recalcula evidencia y confianza sobre todas las filas de una relación simple."""
    source_meta = {"source_id": source_id, "logical_name": source_name, "dataframe": source}
    target_meta = {"source_id": target_id, "logical_name": target_name, "dataframe": target}
    weights = get_relationship_weights()
    return _relationship_evidence(
        source_meta,
        source_column,
        _key_series(source, [source_column]),
        target_meta,
        target_column,
        _key_series(target, [target_column]),
        expected_cardinality=expected_cardinality,
        weights=weights,
    )


def _multiplication_risk(coverage, cardinality, expected):
    """El riesgo se evalúa contra el lado uno previsto, no contra la posición del destino."""
    required = expected or cardinality
    return (cardinality == "N:N" or required == "N:N"
            or (required in {"1:1", "1:N"} and coverage["source_duplicates"] > 0)
            or (required in {"1:1", "N:1"} and coverage["target_duplicates"] > 0))


def validate_key_relationship(
    source: pd.DataFrame,
    source_columns: list[str],
    target: pd.DataFrame,
    target_columns: list[str],
    expected_cardinality: str | None = None,
) -> dict:
    """Valida claves simples o compuestas sin ejecutar ni materializar un join."""
    if not source_columns or len(source_columns) != len(target_columns):
        raise ValueError("Las claves de origen y destino deben tener la misma cantidad de columnas.")
    if len(set(source_columns)) != len(source_columns) or len(set(target_columns)) != len(target_columns):
        raise ValueError("Una columna no puede repetirse dentro de una clave compuesta.")
    missing_source = [column for column in source_columns if column not in source.columns]
    missing_target = [column for column in target_columns if column not in target.columns]
    if missing_source or missing_target:
        raise ValueError("Una o más columnas de clave ya no existen en las fuentes.")
    source_keys = _key_series(source, source_columns)
    target_keys = _key_series(target, target_columns)
    coverage = _coverage(source_keys, target_keys)
    source_unique = coverage["source_duplicates"] == 0
    target_unique = coverage["target_duplicates"] == 0
    if source_unique and target_unique:
        cardinality = "1:1"
    elif target_unique:
        cardinality = "N:1"
    elif source_unique:
        cardinality = "1:N"
    else:
        cardinality = "N:N"
    warnings = []
    if coverage["target_duplicates"] and (expected_cardinality or cardinality) != "1:N":
        warnings.append(f"La clave de destino tiene {coverage['target_duplicates']} duplicados.")
    if coverage["source_duplicates"] and (expected_cardinality or cardinality) != "N:1":
        warnings.append(f"La clave de origen tiene {coverage['source_duplicates']} duplicados.")
    if coverage["unmatched_records"]:
        warnings.append(f"{coverage['unmatched_records']} registros de origen no tienen correspondencia.")
    if coverage["source_nulls"] or coverage["target_nulls"]:
        warnings.append("Hay valores nulos en una o ambas claves.")
    if cardinality == "N:N":
        warnings.append("La cardinalidad muchos a muchos requiere revisión explícita.")
    if expected_cardinality and cardinality != expected_cardinality:
        warnings.append(f"La cardinalidad observada ({cardinality}) no coincide con la indicada ({expected_cardinality}).")
    risk = _multiplication_risk(coverage, cardinality, expected_cardinality)
    target_set = coverage["target_set"]
    source_counts = Counter(value for value in source_keys if value is not None)
    target_counts = Counter(value for value in target_keys if value is not None)
    sample_matches = [
        {
            "value": value[0] if len(value) == 1 else list(value),
            "source_rows": source_counts[value],
            "target_rows": target_counts[value],
        }
        for value in sorted(coverage["common_values"])[:SAMPLE_SIZE]
    ]
    sample_unmatched = [
        {"value": value[0] if len(value) == 1 else list(value), "source_rows": source_counts[value]}
        for value in sorted(coverage["source_set"] - target_set)[:SAMPLE_SIZE]
    ]
    return {
        "valid": bool(
            coverage["matched_records"] > 0
            and cardinality != "N:N"
            and (expected_cardinality is None or cardinality == expected_cardinality)
        ),
        "cardinality": cardinality,
        "source_rows": len(source),
        "target_rows": len(target),
        "source_unique_values": coverage["source_unique"],
        "target_unique_values": coverage["target_unique"],
        "matched_unique_values": coverage["matched_unique"],
        "matched_records": coverage["matched_records"],
        "unmatched_records": coverage["unmatched_records"],
        "unique_value_coverage": round(coverage["unique_value_coverage"], 6),
        "row_coverage": round(coverage["row_coverage"], 6),
        "source_duplicates": coverage["source_duplicates"],
        "target_duplicates": coverage["target_duplicates"],
        "source_nulls": coverage["source_nulls"],
        "target_nulls": coverage["target_nulls"],
        "risk_of_multiplication": risk,
        "warnings": warnings,
        "sample_matches": sample_matches,
        "sample_unmatched": sample_unmatched,
    }