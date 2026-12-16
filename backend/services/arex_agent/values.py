import numpy as np
import pandas as pd


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if np.isfinite(number) else None
    if pd.isna(value):
        return None
    return value if isinstance(value, (str, int, bool)) or value is None else str(value)


def _column_stats(dataframe: pd.DataFrame, column: str) -> dict:
    if column not in dataframe.columns:
        raise ValueError(f"La columna {column!r} no existe en el conjunto seleccionado.")
    series = dataframe[column]
    numeric = pd.to_numeric(series, errors="coerce")
    numeric = numeric.where(np.isfinite(numeric))
    if int(numeric.notna().sum()) >= max(1, int(len(series) * 0.5)):
        values = numeric.dropna()
        q1, q3 = values.quantile([0.25, 0.75]).tolist() if len(values) else (None, None)
        iqr = (q3 - q1) if q1 is not None else 0
        return {
            "type": str(series.dtype), "rows": len(series), "non_null": int(values.size),
            "missing_or_non_numeric": int(len(series) - values.size),
            "mean": _json_safe(values.mean()) if len(values) else None,
            "median": _json_safe(values.median()) if len(values) else None,
            "std": _json_safe(values.std()) if len(values) > 1 else 0,
            "min": _json_safe(values.min()) if len(values) else None,
            "q1": _json_safe(q1), "q3": _json_safe(q3), "max": _json_safe(values.max()) if len(values) else None,
            "iqr_outliers": int(((values < q1 - 1.5 * iqr) | (values > q3 + 1.5 * iqr)).sum()) if len(values) else 0,
        }
    frequent = series.dropna().astype("string").value_counts().head(12)
    return {
        "type": str(series.dtype), "rows": len(series), "non_null": int(series.notna().sum()),
        "missing": int(series.isna().sum()), "distinct": int(series.nunique(dropna=True)),
        "frequent_values": [{"value": str(value)[:120], "count": int(count)} for value, count in frequent.items()],
    }


