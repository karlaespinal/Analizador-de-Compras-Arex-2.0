"""Preparación, evaluación y presentación de pronósticos sobre fuentes activas."""

from __future__ import annotations

import json
from collections import OrderedDict
from threading import RLock

import numpy as np
import pandas as pd

from backend.schemas.forecasting import ForecastAnalysisRequest, ForecastLevel, ForecastSearchRequest
from backend.services.data_sessions import access_data_session
from core import forecasting as motor
from core.carga import columnas_pronostico, detectar_mapeo

MAX_FORECAST_CACHE_ENTRIES = 128
_forecast_cache: OrderedDict[tuple, dict] = OrderedDict()
_forecast_cache_lock = RLock()

_METHODS = {
    "sma": motor.MEDIA_MOVIL_SIMPLE,
    "wma": motor.MEDIA_MOVIL_PONDERADA,
    "ses": motor.SUAVIZAMIENTO_EXPONENCIAL,
    "holt": motor.HOLT,
    "holt_winters": motor.HOLT_WINTERS,
    "croston": motor.CROSTON,
    "sba": motor.SBA,
}
_METHOD_IDS = {value: key for key, value in _METHODS.items()}
_LEVEL_COLUMNS = {"familia": "grupo", "marca": "marca"}


def _read_source(dataset_id: str, owner_id: str) -> tuple[pd.DataFrame, str, int]:
    with access_data_session(dataset_id, owner_id) as session:
        return session.dataframe.copy(deep=False), session.filename, session.edit_version


def _mapping_for(dataframe: pd.DataFrame, supplied: dict[str, str | None]) -> dict[str, str | None]:
    columns = [str(column) for column in dataframe.columns]
    mapping = detectar_mapeo(columns)
    mapping.update(supplied)
    if any(column is not None and column not in columns for column in mapping.values()):
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")
    return mapping


def _clean_values(dataframe: pd.DataFrame, column: str) -> pd.Series:
    return dataframe[column].astype("string").str.strip()


def buscar_opciones_pronostico(request: ForecastSearchRequest, owner_id: str) -> dict:
    with access_data_session(request.dataset_id, owner_id) as session:
        return _buscar_opciones_pronostico(request, session)


def _buscar_opciones_pronostico(request: ForecastSearchRequest, session) -> dict:
    dataframe = session.dataframe
    mapping = _mapping_for(dataframe, request.mapping)
    term = request.query.strip().casefold()
    if request.level == "codigo":
        code_column = mapping.get("codigo")
        if not code_column:
            raise ValueError("Asigna la columna de código para buscar artículos.")
        description_column = mapping.get("descripcion")
        codes = _clean_values(dataframe, code_column)
        matches = codes.str.casefold().str.contains(term, regex=False, na=False)
        if description_column:
            descriptions = _clean_values(dataframe, description_column)
            matches |= descriptions.str.casefold().str.contains(term, regex=False, na=False)
        search_columns = list(dict.fromkeys(
            [code_column] + ([description_column] if description_column else [])
        ))
        matching = dataframe.loc[matches, search_columns]
        matching = matching.drop_duplicates(subset=[code_column], keep="first").head(request.limit)
        results = []
        for _, row in matching.iterrows():
            code = str(row[code_column]).strip()
            description = str(row[description_column]).strip() if description_column and pd.notna(row[description_column]) else ""
            results.append({
                "value": code,
                "code": code,
                "description": description,
                "label": f"{code} · {description}" if description else code,
            })
        return {"results": results}

    role = _LEVEL_COLUMNS[request.level]
    group_column = mapping.get(role)
    if not group_column:
        label = "familia" if request.level == "familia" else "marca"
        raise ValueError(f"Asigna una columna de {label} para realizar la búsqueda.")
    values = _clean_values(dataframe, group_column).dropna()
    values = values[values.ne("")]
    if term:
        values = values[values.str.casefold().str.contains(term, regex=False, na=False)]
    found = sorted(values.drop_duplicates().tolist(), key=str.casefold)[:request.limit]
    return {"results": [{"value": value, "label": value} for value in found]}


def _selected_rows(
    dataframe: pd.DataFrame,
    mapping: dict[str, str | None],
    level: ForecastLevel,
    selection: str,
    transactional: bool = False,
) -> pd.DataFrame:
    code_column = mapping.get("codigo")
    if not code_column:
        raise ValueError("Asigna la columna de código del producto para analizar ventas.")
    if level == "codigo":
        values = _clean_values(dataframe, code_column)
        selected = dataframe.loc[values.eq(selection.strip()).fillna(False)]
    else:
        group_column = mapping.get(_LEVEL_COLUMNS[level])
        if not group_column:
            raise ValueError("Asigna la columna de familia o marca antes de analizar.")
        values = _clean_values(dataframe, group_column)
        selected = dataframe.loc[values.str.casefold().eq(selection.strip().casefold()).fillna(False)]
        selected = selected.loc[_clean_values(selected, code_column).notna()]
        if not transactional:
            selected = selected.drop_duplicates(subset=[code_column], keep="first")
    if selected.empty:
        raise ValueError("La selección no tiene productos en la fuente activa.")
    return selected


def _history_from_calendar(
    selected: pd.DataFrame,
    mapping: dict[str, str | None],
) -> tuple[list[str], list[float | None], list[str], bool] | None:
    date_column, units_column = mapping.get("fecha_venta"), mapping.get("unidades_venta")
    if not date_column or not units_column:
        return None
    dates = pd.to_datetime(selected[date_column], errors="coerce")
    if not dates.notna().any():
        return None
    quantities = pd.to_numeric(selected[units_column], errors="coerce")
    invalid_rows = dates.isna() | quantities.isna() | ~np.isfinite(quantities.fillna(0).to_numpy(dtype="float64"))
    warnings = []
    if invalid_rows.any():
        warnings.append(f"{int(invalid_rows.sum())} registros tienen fecha o unidades inválidas; no se imputaron.")
    valid = ~invalid_rows
    if not valid.any():
        return [], [], warnings, True
    valid_dates = dates.loc[valid]
    valid_quantities = quantities.loc[valid].astype("float64")
    if (valid_quantities < 0).any():
        warnings.append(f"Se detectaron {int(valid_quantities.lt(0).sum())} ventas negativas.")
    period_values = valid_dates.dt.to_period("M")
    observed = valid_quantities.groupby(period_values).sum()
    full_periods = pd.period_range(observed.index.min(), observed.index.max(), freq="M")
    aligned = observed.reindex(full_periods)
    if aligned.isna().any():
        warnings.append(f"Faltan registros en {int(aligned.isna().sum())} periodos de calendario; no se asumieron ventas cero.")
    labels = [str(period) for period in full_periods]
    values = [None if pd.isna(value) else float(value) for value in aligned.tolist()]
    return labels, values, warnings, True


def _history_from_month_columns(
    selected: pd.DataFrame,
    columns: list[str],
) -> tuple[list[str], list[float | None], list[str], bool]:
    if not columns:
        raise ValueError("No se encontraron periodos mensuales M.12–M.1 ni ventas con fecha y unidades.")
    numeric = selected[columns].apply(pd.to_numeric, errors="coerce")
    warnings = []
    invalid_periods = []
    negatives = 0
    values: list[float | None] = []
    for column in columns:
        raw = selected[column]
        parsed = numeric[column]
        invalid = parsed.isna() & raw.notna()
        finite_values = np.isfinite(parsed.to_numpy(dtype="float64", na_value=np.nan))
        nonfinite = parsed.notna() & ~pd.Series(finite_values, index=parsed.index)
        missing = parsed.isna() | nonfinite
        if invalid.any() or nonfinite.any():
            invalid_periods.append(str(column))
        if missing.any():
            values.append(None)
            continue
        negatives += int(parsed.lt(0).sum())
        values.append(float(parsed.sum()))
    if invalid_periods:
        warnings.append("Hay valores vacíos, inválidos o no finitos en: " + ", ".join(invalid_periods) + ".")
    if negatives:
        warnings.append(f"Se detectaron {negatives} valores de venta negativos.")
    return [str(column) for column in columns], values, warnings, False


def _number(value):
    if value is None or pd.isna(value):
        return None
    number = float(value)
    return int(number) if number.is_integer() else number


def _make_interpretation(
    label: str,
    periods: int,
    stats: dict,
    method: str | None,
    automatic_method: str | None,
    first_forecast: float | None,
    warnings: list[str],
    automatic_reason: str | None,
) -> str:
    behavior = stats.get("comportamiento", "Datos insuficientes").lower()
    parts = [f"El análisis de {label} identifica {behavior} en {periods} periodos observados."]
    if method and first_forecast is not None:
        parts.append(f"El pronóstico del siguiente periodo es {first_forecast:.2f} unidades con {method}.")
    if automatic_method:
        parts.append(f"La comparación temporal seleccionó {automatic_method} por menor error {stats.get('selection_criterion', 'WAPE')}.")
    elif method:
        parts.append(automatic_reason or "No se declara un método ganador: hacen falta al menos dos modelos con validación temporal suficiente.")
    if warnings:
        parts.append("La interpretación considera las advertencias de integridad mostradas en el análisis.")
    return " ".join(parts)


def analizar_pronostico(request: ForecastAnalysisRequest, owner_id: str) -> dict:
    with access_data_session(request.dataset_id, owner_id) as session:
        return _analizar_pronostico(request, owner_id, session)


def _analizar_pronostico(request: ForecastAnalysisRequest, owner_id: str, session) -> dict:
    dataframe, filename, version = session.dataframe, session.filename, session.edit_version
    mapping = _mapping_for(dataframe, request.mapping)
    cache_key = (
        owner_id, request.dataset_id, version, tuple(sorted(mapping.items())), request.level,
        request.selection.strip(), request.method, request.window, request.horizon,
    )
    with _forecast_cache_lock:
        cached = _forecast_cache.get(cache_key)
        if cached is not None:
            _forecast_cache.move_to_end(cache_key)
            return json.loads(json.dumps(cached, ensure_ascii=False))

    date_column, units_column = mapping.get("fecha_venta"), mapping.get("unidades_venta")
    monthly = columnas_pronostico(
        list(dataframe.columns), mapping.get("ventas_ultimo"), mapping.get("ventas_actual"),
    )
    transactional = bool(not monthly and date_column and units_column)
    selected = _selected_rows(dataframe, mapping, request.level, request.selection, transactional)
    code_column = mapping["codigo"]
    product_count = int(_clean_values(selected, code_column).dropna().nunique())
    warnings = []
    if request.level != "codigo":
        source_rows = dataframe.loc[
            _clean_values(dataframe, mapping[_LEVEL_COLUMNS[request.level]]).str.casefold()
            .eq(request.selection.strip().casefold()).fillna(False)
        ]
        duplicate_count = max(0, len(source_rows) - product_count) if not transactional else 0
        if duplicate_count:
            warnings.append(f"Se consolidaron {duplicate_count} filas repetidas, manteniendo cada código una sola vez.")
        missing_codes = int(_clean_values(source_rows, code_column).isna().sum())
        if missing_codes:
            warnings.append(f"Se excluyeron {missing_codes} filas sin código de producto.")
    calendar_history = _history_from_calendar(selected, mapping) if transactional else None
    if calendar_history is not None:
        labels, raw_values, history_warnings, uses_calendar = calendar_history
    else:
        labels, raw_values, history_warnings, uses_calendar = _history_from_month_columns(selected, monthly)
        if len(monthly) < 12:
            warnings.append(f"Solo hay {len(monthly)} meses de ventas. El histórico no cubre el año completo.")
    warnings.extend(history_warnings)
    missing_count = sum(value is None for value in raw_values)
    if missing_count:
        warnings.append(f"Hay {missing_count} periodos sin valor confiable; no se imputaron ni trataron como cero.")
    observed_values = [float(value) for value in raw_values if value is not None]
    negative_count = sum(value < 0 for value in observed_values)
    invalid_history = any(
        "inválid" in warning.casefold() or "no finitos" in warning.casefold()
        for warning in history_warnings
    )
    negative_history = any("negativ" in warning.casefold() for warning in history_warnings)
    complete = bool(raw_values) and missing_count == 0 and negative_count == 0 and not invalid_history and not negative_history
    if negative_count and not any("negativ" in warning.casefold() for warning in warnings):
        warnings.append(f"Se detectaron {negative_count} ventas negativas.")

    stats = {
        "variacion_ultimo_periodo": None,
        "variacion_total": None,
        "promedio_mensual": float(np.mean(observed_values)) if complete else None,
        "desviacion_estandar": float(np.std(observed_values, ddof=1)) if complete and len(observed_values) > 1 else (0.0 if complete and observed_values else None),
        "coeficiente_variacion": None,
        "comportamiento": "Datos insuficientes",
    }
    if complete:
        stats.update(motor.resumir_estadisticas(observed_values))
    comparison = motor.comparar_modelos(observed_values, ventana=request.window) if complete else {
        "resultados": [
            {"metodo": method, "disponible": False, "validaciones": 0, "mae": None, "wape": None,
             "bias": None, "error_std": None, "motivo": "Hay periodos incompletos, valores inválidos o ventas negativas."}
            for method in motor.TODOS_METODOS_FORECAST
        ],
        "mejor_metodo": None,
        "criterio": None,
        "motivo": "No se puede comparar mientras haya periodos incompletos, valores inválidos o ventas negativas.",
    }
    automatic_method = comparison["mejor_metodo"]
    selected_method = _METHODS.get(request.method) if request.method != "auto" else (automatic_method or motor.MEDIA_MOVIL_SIMPLE)
    forecast_result = None
    forecast_error = None
    if complete and observed_values:
        try:
            forecast_result = motor.calcular_pronostico(observed_values, selected_method, horizonte=3, ventana=request.window)
        except (ValueError, ImportError) as exc:
            forecast_error = str(exc)
    elif invalid_history:
        forecast_error = "El pronóstico no se calcula hasta corregir los datos inválidos del histórico."
    elif negative_count or negative_history:
        forecast_error = "El pronóstico no se calcula mientras existan ventas negativas."
    elif missing_count:
        forecast_error = "El pronóstico no se calcula hasta completar los periodos faltantes de la fuente."
    elif not observed_values:
        forecast_error = "No hay ventas observadas que permitan generar un pronóstico."

    predictions = forecast_result["predicciones"] if forecast_result else []
    selected_evaluation = next(
        (item for item in comparison["resultados"] if item["metodo"] == selected_method), None,
    )
    evaluations = comparison["resultados"]
    uncertainty = selected_evaluation.get("error_std") if selected_evaluation and selected_evaluation.get("disponible") else None
    backtest_by_index = {
        item["indice"]: item for item in selected_evaluation.get("backtest", [])
    } if selected_evaluation else {}
    history = []
    for index, (label, value) in enumerate(zip(labels, raw_values)):
        comparable = backtest_by_index.get(index)
        historical_forecast = comparable["pronostico"] if comparable else None
        history.append({
            "period": label,
            "value": _number(value),
            "forecast": _number(historical_forecast),
            "difference": _number(historical_forecast - value) if comparable and value is not None else None,
            "type": "real",
        })
    if uses_calendar and labels:
        final_period = pd.Period(labels[-1], freq="M")
        future_labels = [str(final_period + step) for step in (1, 2, 3)]
    else:
        future_labels = [f"Periodo +{step}" for step in (1, 2, 3)]
    forecast = []
    for index, value in enumerate(predictions):
        spread = float(uncertainty) * np.sqrt(index + 1) if uncertainty is not None else None
        forecast.append({
            "period": future_labels[index],
            "value": _number(value),
            "lower": _number(max(0.0, value - 1.96 * spread)) if spread is not None else None,
            "upper": _number(value + 1.96 * spread) if spread is not None else None,
            "type": "estimado",
            "difference": None,
        })
    forecast = forecast[:request.horizon]
    average = stats["promedio_mensual"]
    next_value = predictions[0] if predictions else None
    variance = ((next_value - average) / abs(average) * 100) if next_value is not None and average not in (None, 0) else None
    kpis = {
        "ventas_12_periodos": _number(sum(observed_values[-12:])) if complete and len(observed_values) >= 12 else None,
        "promedio_mensual": _number(average),
        "mayor_venta": _number(max(observed_values)) if complete else None,
        "menor_venta": _number(min(observed_values)) if complete else None,
        "pronostico_proximo_mes": _number(predictions[0]) if len(predictions) > 0 else None,
        "demanda_60_dias": _number(sum(predictions[:2])) if len(predictions) >= 2 else None,
        "demanda_90_dias": _number(sum(predictions[:3])) if len(predictions) >= 3 else None,
        "variacion_pronostico": _number(variance),
        "tendencia_general": stats.get("direccion") if len(observed_values) >= 2 else "Datos insuficientes",
        "variacion_ultimo_periodo": _number(stats.get("variacion_ultimo_periodo")),
        "mae_validacion": _number(selected_evaluation.get("mae")) if selected_evaluation and selected_evaluation.get("disponible") else None,
        "precision_wape": _number(selected_evaluation.get("wape")) if selected_evaluation and selected_evaluation.get("disponible") else None,
        "forecast_bias": _number(selected_evaluation.get("bias")) if selected_evaluation and selected_evaluation.get("disponible") else None,
    }
    display_selection = request.selection.strip()
    if request.level == "codigo" and mapping.get("descripcion"):
        description = selected.iloc[0][mapping["descripcion"]]
        if pd.notna(description) and str(description).strip():
            display_selection = f"{display_selection} · {str(description).strip()}"
    model_id = _METHOD_IDS.get(selected_method)
    model_parameters = {
        key: value for key, value in (forecast_result or {}).items() if key != "predicciones"
    }
    if "ponderaciones" in model_parameters:
        model_parameters["ponderaciones_porcentaje"] = [round(weight * 100, 1) for weight in model_parameters["ponderaciones"]]
    result = {
        "dataset_id": request.dataset_id,
        "source": filename,
        "level": request.level,
        "selection": display_selection,
        "product_count": product_count,
        "history_source": "fechas de venta" if uses_calendar else "columnas M históricas",
        "history": history,
        "forecast": forecast,
        "kpis": kpis,
        "statistics": stats,
        "methods": [{
            key: item[key]
            for key in ("metodo", "disponible", "validaciones", "mae", "wape", "bias", "error_std", "motivo")
        } | {"method_id": _METHOD_IDS[item["metodo"]]} for item in evaluations],
        "automatic_method": _METHOD_IDS.get(automatic_method),
        "automatic_method_label": automatic_method,
        "selected_method": model_id,
        "selected_method_label": selected_method,
        "model_parameters": model_parameters,
        "selection_criterion": comparison["criterio"],
        "automatic_reason": comparison.get("motivo"),
        "window": request.window,
        "horizon": request.horizon,
        "forecast_error": forecast_error,
        "warnings": list(dict.fromkeys(warnings)),
        "interpretation": _make_interpretation(
            display_selection, len(observed_values),
            {**stats, "selection_criterion": comparison["criterio"]},
            selected_method if forecast_result else None,
            automatic_method,
            float(predictions[0]) if predictions else None,
            warnings,
            comparison.get("motivo"),
        ),
    }
    with _forecast_cache_lock:
        _forecast_cache[cache_key] = result
        _forecast_cache.move_to_end(cache_key)
        while len(_forecast_cache) > MAX_FORECAST_CACHE_ENTRIES:
            _forecast_cache.popitem(last=False)
    return json.loads(json.dumps(result, ensure_ascii=False))
