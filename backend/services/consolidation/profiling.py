"""Perfilado descriptivo sin mutar las fuentes originales."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

import numpy as np
import pandas as pd

from core.carga import normalizar


def _semantic_type(name: str, series: pd.Series) -> str:
    normalized = normalizar(name)
    tokens = set(normalized.split("_"))
    if tokens.intersection({"id", "codigo", "cod", "sku", "ref", "referencia", "nro", "numero"}):
        return "identifier"
    if tokens.intersection({"fecha", "date", "timestamp", "periodo", "period"}):
        return "date"
    if tokens.intersection({"importe", "monto", "total", "precio", "costo", "cost", "price", "amount", "neto"}):
        return "monetary_amount"
    if tokens.intersection({"cantidad", "qty", "existencia", "stock", "unidades", "quantity"}):
        return "quantity"
    if tokens.intersection({"porcentaje", "pct", "percent", "margen"}):
        return "percentage"
    if tokens.intersection({"descripcion", "detalle", "description", "observacion"}):
        return "description"
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return "date"
    if pd.api.types.is_bool_dtype(series.dtype):
        return "boolean"
    if pd.api.types.is_numeric_dtype(series.dtype):
        return "numeric"
    if pd.api.types.is_string_dtype(series.dtype) or pd.api.types.is_object_dtype(series.dtype):
        return "text"
    return "category"


def _json_value(value: Any) -> Any:
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _pattern(value: Any) -> str:
    pattern = re.sub(r"\d", "9", str(value))
    return re.sub(r"[A-Za-zÀ-ÿ]", "A", pattern)


def _profile_column(name: str, series: pd.Series, row_count: int) -> dict:
    non_null = series.dropna()
    null_count = int(row_count - len(non_null))
    unique_values = int(non_null.nunique(dropna=True))
    semantic_type = _semantic_type(str(name), series)
    suggested_type = str(series.dtype)
    numeric = pd.to_numeric(non_null, errors="coerce")
    numeric = numeric.replace([np.inf, -np.inf], np.nan).dropna()
    numeric_complete = bool(len(non_null) and len(numeric) == len(non_null))
    date_values = pd.Series(dtype="datetime64[ns]")
    if semantic_type == "date" and len(non_null):
        date_values = pd.to_datetime(non_null, errors="coerce", format="mixed", utc=True).dropna()

    minimum = maximum = mean = median = standard_deviation = None
    outlier_count = None
    if semantic_type == "identifier":
        suggested_type = "identifier (texto)"
    elif len(date_values) and len(date_values) / max(len(non_null), 1) >= 0.8:
        suggested_type = "date"
        minimum = _json_value(date_values.min())
        maximum = _json_value(date_values.max())
    elif numeric_complete:
        suggested_type = "integer" if np.equal(numeric % 1, 0).all() else "number"
        values = numeric.astype(float)
        minimum = _json_value(values.min())
        maximum = _json_value(values.max())
        mean = _json_value(values.mean())
        median = _json_value(values.median())
        standard_deviation = _json_value(values.std(ddof=1)) if len(values) > 1 else 0.0
        if len(values) >= 4:
            q1, q3 = values.quantile([0.25, 0.75])
            spread = q3 - q1
            outlier_count = int(((values < q1 - 1.5 * spread) | (values > q3 + 1.5 * spread)).sum())
        else:
            outlier_count = 0
    elif semantic_type == "date":
        suggested_type = "date (revisar formato)"
    elif pd.api.types.is_bool_dtype(series.dtype):
        suggested_type = "boolean"
    elif len(non_null):
        suggested_type = "text"

    lengths = non_null.astype(str).str.len()
    min_length = int(lengths.min()) if len(lengths) else None
    max_length = int(lengths.max()) if len(lengths) else None
    frequent_values = []
    if len(non_null):
        for value, count in non_null.astype(str).value_counts(dropna=True).head(5).items():
            frequent_values.append({"value": str(value), "count": int(count)})
    patterns = Counter(_pattern(value) for value in non_null.astype(str).head(1_000))
    if unique_values == 0:
        cardinality = "empty"
    elif unique_values <= 20 or unique_values / max(len(non_null), 1) < 0.01:
        cardinality = "low"
    elif unique_values <= 1_000 or unique_values / max(len(non_null), 1) < 0.5:
        cardinality = "medium"
    else:
        cardinality = "high"

    return {
        "name": str(name),
        "normalized_name": normalizar(name),
        "data_type": str(series.dtype),
        "suggested_type": suggested_type,
        "semantic_type": semantic_type,
        "row_count": int(row_count),
        "non_null_count": int(len(non_null)),
        "null_count": null_count,
        "null_percentage": round(null_count * 100 / row_count, 2) if row_count else 0.0,
        "unique_values": unique_values,
        "duplicate_values": max(0, int(len(non_null) - unique_values)),
        "cardinality": cardinality,
        "min_length": min_length,
        "max_length": max_length,
        "common_patterns": [pattern for pattern, _ in patterns.most_common(3)],
        "frequent_values": frequent_values,
        "minimum": minimum,
        "maximum": maximum,
        "mean": mean,
        "median": median,
        "standard_deviation": standard_deviation,
        "outlier_count": outlier_count,
        "primary_key_candidate": bool(row_count > 0 and null_count == 0 and unique_values == row_count),
        "foreign_key_candidate": bool(semantic_type == "identifier" and unique_values > 0),
    }


def profile_dataframe(dataframe: pd.DataFrame) -> dict:
    """Calcula estadísticas descriptivas; no cambia el DataFrame recibido."""
    rows = len(dataframe)
    return {
        "row_count": rows,
        "column_count": len(dataframe.columns),
        "columns": [
            _profile_column(str(column), dataframe[column], rows)
            for column in dataframe.columns
        ],
    }