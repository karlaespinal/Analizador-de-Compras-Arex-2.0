"""Validación por horizonte de calendario. Los estimadores son los de AREX."""
from time import perf_counter

import numpy as np
import pandas as pd

from backend.services.forecasting import _METHODS
from core import forecasting as engine


def span(first, days):
    """Períodos que intersectan [inicio, inicio + días), y su fracción observada."""
    left = days
    rows = []
    while left:
        length = (first.end_time.date() - first.start_time.date()).days + 1
        count = min(left, length)
        rows.append((str(first), count, count / length))
        left -= count
        first += 1
    return rows


def features(y, freq):
    season = {"M": 12, "D": 7, "W-SUN": 52}[freq]
    if len(y) < 6:
        return "Insuficiente", False, False
    intermittent = np.mean(y == 0) >= .3 and np.count_nonzero(y) >= 2
    cv = np.std(y) / np.mean(y) if y.mean() else 0
    trend = np.polyfit(np.arange(len(y)), y, 1)
    residual = y - np.polyval(trend, np.arange(len(y)))
    seasonal = False
    if len(y) >= 2 * season and np.std(residual) > max(1e-9, .05 * y.mean()):
        left, right = residual[:-season], residual[season:]
        if min(np.std(left), np.std(right)) > 1e-9:
            seasonal = bool(np.corrcoef(left, right)[0, 1] >= .65)
    if intermittent:
        label = "Intermitente"
    elif seasonal:
        label = "Estacional"
    elif cv > 1:
        label = "Alta variabilidad"
    elif abs(trend[0]) * (len(y) - 1) > .25 * y.mean() and np.std(residual) < .65 * np.std(y):
        label = "Tendencial"
    else:
        label = "Estable" if cv < .25 else "Irregular"
    return label, seasonal, bool(intermittent)


def predict(y, method, steps, frequency, window):
    if method == "naive":
        return {"predicciones": [float(y[-1])] * steps}
    if method == "seasonal":
        season = {"M": 12, "D": 7, "W-SUN": 52}[frequency]
        return {"predicciones": np.resize(y[-season:], steps).tolist(), "temporada": season}
    return engine.calcular_pronostico(y, _METHODS[method], steps, window, extended=True)


def metrics(actual, forecast, scales):
    actual = np.asarray(actual)
    diff = np.asarray(forecast) - actual
    return dict(mae=float(np.abs(diff).mean()), rmse=float(np.sqrt(np.mean(diff**2))),
                wape=float(100*np.abs(diff).sum()/actual.sum()) if actual.sum() else None,
                bias=float(diff.mean()), error_sum=float(diff.sum()),
                mase=float(np.mean(np.abs(diff)/scales)) if min(scales) > 0 else None)


def evaluate(series, config, deadline):
    y = np.array(series["values"], dtype=float)
    freq, days = config.frequency, config.days
    end = pd.Period(config.cutoff, freq=freq)
    warnings = series["warnings"]
    if series["blockers"]:
        return series
    # Último origen reservado. Los objetivos de selección terminan antes de él.
    spans = {}
    def fits(i, boundary):
        if freq == "D":
            return i + days <= boundary
        if freq == "W-SUN":
            return i + (days+6)//7 <= boundary
        first = end - (len(y) - 1 - i)
        return ((first + (boundary-i)).start_time.date() - first.start_time.date()).days >= days

    test = None
    origins = []
    for i in range(len(y)-1, 2, -1):
        if not fits(i, test if test is not None else len(y)):
            continue
        spans[i] = span(end - (len(y) - 1 - i), days)
        if test is None:
            test = i
        else:
            origins.append(i)
            if len(origins) == 6:
                break
    # Reservar nueve errores no solapados posteriores a la selección cuando quepan.
    calibration = []
    boundary = test
    if test and test > 40:
        for i in range(test-1, 29, -1):
            if fits(i, boundary):
                calibration.append(i)
                spans[i] = span(end - (len(y) - 1 - i), days)
                boundary = i
                if len(calibration) == 9:
                    break
        earlier = []
        if len(calibration) == 9:
            for i in range(boundary-1, 23, -1):
                if fits(i, boundary):
                    spans[i] = span(end - (len(y) - 1 - i), days)
                    earlier.append(i)
                    if len(earlier) == 6:
                        break
        if len(earlier) == 6:
            origins = earlier
        else:
            calibration.clear()
    if len(origins) < 3 or not np.any(y[:min(origins)] > 0):
        series["blockers"].append("Historial insuficiente para tres orígenes y prueba separada.")
        return series
    origins.reverse()
    train = y[:origins[0]]
    _, seasonal, intermittent = features(train, freq)
    candidates = ["naive", "sma", "wma", "ses"]
    if seasonal:
        candidates.append("seasonal")
    if intermittent:
        candidates += ["croston", "sba"]
    elif len(train) >= 6:
        candidates.append("holt")
        if freq == "M" and seasonal:
            candidates.append("holt_winters")
    def score(method, i):
        if perf_counter() >= deadline:
            raise ValueError("Límite temporal alcanzado. Reduce el catálogo.")
        weights = np.array([w for _, _, w in spans[i]])
        steps = len(weights)
        pred = predict(y[:i], method, steps, freq, config.window)["predicciones"]
        real = float(y[i:i+steps] @ weights)
        estimate = float(np.dot(pred, weights))
        # Escala del naive de un paso convertida a las unidades del horizonte.
        scale = float(np.mean(np.abs(np.diff(y[:i]))) * weights.sum())
        return real, estimate, scale

    start = perf_counter()
    scores = []
    for method in candidates:
        actual, predicted, scales = zip(*(score(method, i) for i in origins))
        scores.append(dict(method=method, **metrics(actual, predicted, scales),
                           backtest=[dict(start=spans[i][0][0], actual=a, estimate=p)
                                     for i, a, p in zip(origins, actual, predicted)]))
    key = config.metric
    if scores[0][key] is None:
        series["blockers"].append("Métrica indefinida. Selecciona MAE o RMSE.")
        return series
    best = min(row[key] for row in scores)
    selected = next(row for row in scores if np.isclose(row[key], best, rtol=1e-8, atol=1e-10))
    method = selected["method"]
    residuals = [abs(a-p) for a, p, _ in (score(method, i) for i in calibration)]
    real, estimated, _ = score(method, test)
    backtest_ms = (perf_counter() - start)*1000
    start = perf_counter()
    spans_future = span(end + 1, days)
    params = predict(y, method, len(spans_future), freq, config.window)
    fitted_ms = (perf_counter() - start)*1000
    start = perf_counter()
    periods = [dict(period=p, days=n, units=float(v*w)) for (p, n, w), v in
               zip(spans_future, params.pop("predicciones"))]
    total = sum(p["units"] for p in periods)
    if residuals:
        # Cuantil corregido ceil((n+1)*0.90) para n=9, sin asumir normalidad.
        radius = max(residuals)
        series["interval"] = dict(lower=max(0., total-radius), upper=total+radius, target=.90,
                                  calibration=len(residuals), holdout_covered=bool(abs(real-estimated) <= radius))
    if (selected["wape"] or 0) > 40:
        warnings.append("WAPE histórico superior al 40 %.")
    errors = [r["estimate"]-r["actual"] for r in selected["backtest"]]
    if min(errors) > 0 or max(errors) < 0:
        warnings.append("Sesgo del mismo signo en todos los orígenes.")
    if not seasonal:
        warnings.append("Estacionalidad no demostrada en el entrenamiento inicial.")
    series.update(method=method, parameters=params, scores=scores, periods=periods, total=total,
                  holdout=dict(start=spans[test][0][0], actual=real, estimate=estimated, error=estimated-real),
                  timings_ms=dict(backtest=backtest_ms, fit_predict=fitted_ms,
                                  horizon=(perf_counter()-start)*1000))
    return series
