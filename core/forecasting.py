"""Métodos de pronóstico para series mensuales reales por producto."""
from __future__ import annotations

import numpy as np
import pandas as pd

MEDIA_MOVIL_SIMPLE = "Media móvil simple"
MEDIA_MOVIL_PONDERADA = "Media móvil ponderada"
SUAVIZAMIENTO_EXPONENCIAL = "Suavizamiento exponencial simple"
METODOS_FORECAST = (MEDIA_MOVIL_SIMPLE, MEDIA_MOVIL_PONDERADA, SUAVIZAMIENTO_EXPONENCIAL)
HOLT = "Holt amortiguado"
HOLT_WINTERS = "Holt-Winters aditivo"
CROSTON = "Croston"
SBA = "Croston SBA"
TSB = "Teunter-Syntetos-Babai"
PROMEDIO_HISTORICO = "Promedio histórico"
NAIVE = "Naive"
SEASONAL_NAIVE = "Seasonal Naive"
TODOS_METODOS_FORECAST = (
    *METODOS_FORECAST, PROMEDIO_HISTORICO, NAIVE, SEASONAL_NAIVE, HOLT, HOLT_WINTERS, CROSTON, SBA, TSB,
)

MINIMO_ENTRENAMIENTO = 3
MINIMO_VALIDACIONES = 3
MAX_BACKTEST_ORIGINS = 12


def construir_serie_producto(df: pd.DataFrame, columna_codigo: str, codigo: str,
                             columnas_mensuales: list[str]) -> pd.Series:
    """Devuelve el histórico del código en el orden recibido, sumando filas repetidas.

    Los periodos vacíos o no numéricos no se sustituyen por cero: se rechazan para evitar
    interpretar datos faltantes como ventas reales inexistentes.
    """
    if columna_codigo not in df.columns:
        raise ValueError("La columna de código de artículo no está disponible.")
    if not columnas_mensuales or any(col not in df.columns for col in columnas_mensuales):
        raise ValueError("No se encontraron columnas mensuales válidas para el pronóstico.")

    codigos = df[columna_codigo].astype("string")
    seleccion = df.loc[codigos.eq(str(codigo)).fillna(False), columnas_mensuales]
    if seleccion.empty:
        raise ValueError("El artículo seleccionado ya no está en la fuente activa.")

    numericos = seleccion.apply(pd.to_numeric, errors="coerce")
    invalidas = numericos.isna().any(axis=0)
    if invalidas.any():
        nombres = ", ".join(str(col) for col in invalidas.index[invalidas].tolist())
        raise ValueError(f"Hay periodos vacíos o no numéricos en: {nombres}.")

    valores = numericos.to_numpy(dtype="float64")
    if not np.isfinite(valores).all():
        raise ValueError("El histórico contiene valores infinitos; corrige esos datos antes de pronosticar.")

    return numericos.sum(axis=0).astype("float64")


def construir_serie_agrupada(df: pd.DataFrame, columna_grupo: str, grupo: str,
                             columnas_mensuales: list[str]) -> pd.Series:
    """Consolida las ventas reales de los registros asociados a una familia o marca."""
    if columna_grupo not in df.columns:
        raise ValueError("La columna de agrupación no está disponible.")
    if not columnas_mensuales or any(col not in df.columns for col in columnas_mensuales):
        raise ValueError("No se encontraron columnas mensuales válidas para el pronóstico.")

    valores_grupo = df[columna_grupo].astype("string").str.strip()
    seleccion = df.loc[valores_grupo.eq(str(grupo).strip()).fillna(False), columnas_mensuales]
    if seleccion.empty:
        raise ValueError("No hay productos asociados a la familia o marca seleccionada.")

    numericos = seleccion.apply(pd.to_numeric, errors="coerce")
    invalidas = numericos.isna().any(axis=0)
    if invalidas.any():
        nombres = ", ".join(str(col) for col in invalidas.index[invalidas].tolist())
        raise ValueError(f"Hay periodos vacíos o no numéricos en: {nombres}.")

    valores = numericos.to_numpy(dtype="float64")
    if not np.isfinite(valores).all():
        raise ValueError("El histórico contiene valores infinitos; corrige esos datos antes de pronosticar.")

    return numericos.sum(axis=0).astype("float64")


def _valores_serie(serie) -> np.ndarray:
    valores = pd.to_numeric(pd.Series(serie), errors="coerce").to_numpy(dtype="float64")
    if valores.size == 0:
        raise ValueError("No hay ventas históricas para pronosticar.")
    if not np.isfinite(valores).all():
        raise ValueError("El histórico contiene periodos vacíos o no numéricos.")
    return valores


def resumir_tendencia(serie) -> dict:
    """Resume el cambio M.1 frente a M.2 y la dirección neta M.12 a M.1."""
    valores = _valores_serie(serie)
    if len(valores) < 2:
        return {
            "variacion_ultimo_periodo": None,
            "variacion_total": None,
            "direccion": "Datos insuficientes",
        }

    anterior, reciente = float(valores[-2]), float(valores[-1])
    primero, ultimo = float(valores[0]), float(valores[-1])
    variacion_periodo = ((reciente - anterior) / abs(anterior) * 100
                         if abs(anterior) > np.finfo("float64").eps else None)
    variacion_total = ((ultimo - primero) / abs(primero) * 100
                       if abs(primero) > np.finfo("float64").eps else None)
    if len(valores) >= 4:
        x = np.arange(len(valores), dtype="float64")
        pendiente, intercepto = np.polyfit(x, valores, 1)
        ajustados = pendiente * x + intercepto
        variacion_ajustada = (
            (ajustados[-1] - ajustados[0]) / abs(float(np.mean(valores))) * 100
            if abs(float(np.mean(valores))) > np.finfo("float64").eps else 0.0
        )
        suma_total = float(np.sum((valores - np.mean(valores)) ** 2))
        r_cuadrado = 1 - float(np.sum((valores - ajustados) ** 2)) / suma_total if suma_total else 1.0
        if abs(variacion_ajustada) >= 15 and r_cuadrado >= 0.35:
            direccion = "Crecimiento" if pendiente > 0 else "Disminución"
        elif r_cuadrado < 0.35:
            direccion = "Irregular"
        else:
            direccion = "Estable"
    else:
        direccion = "Crecimiento" if ultimo > primero else "Disminución" if ultimo < primero else "Estable"
    return {
        "variacion_ultimo_periodo": variacion_periodo,
        "variacion_total": variacion_total,
        "direccion": direccion,
    }


def _pronostico_suavizamiento(valores: np.ndarray, horizonte: int) -> dict:
    if len(valores) < MINIMO_ENTRENAMIENTO:
        raise ValueError("El suavizamiento exponencial requiere al menos 3 periodos históricos.")
    candidatos = np.linspace(0.01, 0.99, 99)
    mejor_error = float("inf")
    mejor_alfa = 0.3
    mejor_nivel = float(valores[0])
    for alfa in candidatos:
        nivel = float(valores[0])
        errores = []
        for observado in valores[1:]:
            errores.append(float(observado) - nivel)
            nivel = float(alfa * observado + (1 - alfa) * nivel)
        error = float(np.dot(errores, errores))
        if error < mejor_error:
            mejor_error, mejor_alfa, mejor_nivel = error, float(alfa), nivel
    return {
        "predicciones": [max(0.0, mejor_nivel)] * horizonte,
        "alpha": mejor_alfa,
    }


def _ajustar_holt(valores: np.ndarray, horizonte: int) -> dict:
    if len(valores) < MINIMO_ENTRENAMIENTO:
        raise ValueError("Holt requiere al menos 3 periodos históricos.")
    mejor = None
    for alfa in (0.1, 0.3, 0.5, 0.7, 0.9):
        for beta in (0.1, 0.3, 0.5, 0.7, 0.9):
            for phi in (0.8, 0.9, 0.98):
                nivel = float(valores[0])
                tendencia = float(valores[1] - valores[0])
                errores = []
                for observado in valores[1:]:
                    estimado = nivel + phi * tendencia
                    errores.append(float(observado) - estimado)
                    nuevo_nivel = alfa * float(observado) + (1 - alfa) * estimado
                    tendencia = beta * (nuevo_nivel - nivel) + (1 - beta) * phi * tendencia
                    nivel = nuevo_nivel
                error = float(np.dot(errores, errores))
                if mejor is None or error < mejor[0]:
                    mejor = (error, alfa, beta, phi, nivel, tendencia)
    _, alfa, beta, phi, nivel, tendencia = mejor
    predicciones = []
    acumulado = 0.0
    for paso in range(1, horizonte + 1):
        acumulado += phi ** paso
        predicciones.append(max(0.0, float(nivel + acumulado * tendencia)))
    return {"predicciones": predicciones, "alpha": alfa, "beta": beta, "phi": phi}


def _ajustar_holt_winters(valores: np.ndarray, horizonte: int) -> dict:
    temporada = 12
    if len(valores) < temporada * 2:
        raise ValueError("Holt-Winters requiere al menos 24 periodos para observar dos ciclos anuales.")

    primeras_temporadas = valores[:temporada * 2].reshape(2, temporada)
    media_global = float(primeras_temporadas.mean())
    estacionalidad = (primeras_temporadas.mean(axis=0) - media_global).astype("float64")
    nivel = float(primeras_temporadas[0].mean())
    tendencia = float((primeras_temporadas[1].mean() - nivel) / temporada)
    mejor = None
    for alfa in (0.2, 0.4, 0.6, 0.8):
        for beta in (0.2, 0.4, 0.6, 0.8):
            for gamma in (0.2, 0.4, 0.6, 0.8):
                local_level = nivel
                local_trend = tendencia
                local_season = estacionalidad.copy()
                errores = []
                for indice in range(temporada, len(valores)):
                    slot = indice % temporada
                    anterior = local_level
                    pronostico = anterior + local_trend + local_season[slot]
                    observado = float(valores[indice])
                    errores.append(observado - pronostico)
                    local_level = alfa * (observado - local_season[slot]) + (1 - alfa) * (anterior + local_trend)
                    local_trend = beta * (local_level - anterior) + (1 - beta) * local_trend
                    local_season[slot] = gamma * (observado - local_level) + (1 - gamma) * local_season[slot]
                error = float(np.dot(errores, errores))
                if mejor is None or error < mejor[0]:
                    mejor = (error, alfa, beta, gamma, local_level, local_trend, local_season)
    _, alfa, beta, gamma, nivel, tendencia, estacionalidad = mejor
    predicciones = [
        max(0.0, float(nivel + (paso + 1) * tendencia + estacionalidad[(len(valores) + paso) % temporada]))
        for paso in range(horizonte)
    ]
    return {"predicciones": predicciones, "alpha": alfa, "beta": beta, "gamma": gamma, "temporada": temporada}


def _pronostico_croston(valores: np.ndarray, horizonte: int, sba: bool = False) -> dict:
    if np.any(valores < 0):
        raise ValueError("Croston requiere ventas no negativas.")
    ocurrencias = np.flatnonzero(valores > 0)
    if not len(ocurrencias):
        raise ValueError("Croston no está disponible porque el histórico no tiene demanda positiva.")
    alfa = 0.1
    primera = int(ocurrencias[0])
    demanda = float(valores[primera])
    intervalo = float(primera + 1)
    previo = primera
    for indice in ocurrencias[1:]:
        distancia = float(indice - previo)
        demanda = alfa * float(valores[indice]) + (1 - alfa) * demanda
        intervalo = alfa * distancia + (1 - alfa) * intervalo
        previo = int(indice)
    correccion = 1 - alfa / 2 if sba else 1.0
    estimacion = max(0.0, correccion * demanda / intervalo)
    return {"predicciones": [estimacion] * horizonte, "alpha": alfa, "demanda_nivel": demanda, "intervalo": intervalo}


def _pronostico_tsb(valores: np.ndarray, horizonte: int) -> dict:
    if np.any(valores < 0):
        raise ValueError("TSB requiere ventas no negativas.")
    ocurrencias = np.flatnonzero(valores > 0)
    if not len(ocurrencias):
        raise ValueError("TSB no está disponible porque el histórico no tiene demanda positiva.")
    alfa = 0.1
    beta = 0.1
    primera = int(ocurrencias[0])
    demanda = float(valores[primera])
    probabilidad = 1.0 / (primera + 1)
    for observado in valores[primera + 1:]:
        ocurrio = float(observado > 0)
        probabilidad = beta * ocurrio + (1 - beta) * probabilidad
        if ocurrio:
            demanda = alfa * float(observado) + (1 - alfa) * demanda
    estimacion = max(0.0, probabilidad * demanda)
    return {
        "predicciones": [estimacion] * horizonte,
        "alpha_demanda": alfa,
        "beta_probabilidad": beta,
        "demanda_nivel": demanda,
        "probabilidad_demanda": probabilidad,
    }


def calcular_pronostico(serie, metodo: str, horizonte: int = 1, ventana: int = 12, *, extended: bool = False) -> dict:
    """Contrato mensual clásico de 1 a 3 pasos. El adaptador temporal admite hasta 90."""
    valores = _valores_serie(serie)
    try:
        periodos = int(horizonte)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("El horizonte debe ser de 1, 2 o 3 meses.") from exc
    if not 1 <= periodos <= (90 if extended else 3):
        raise ValueError("El horizonte debe ser de 1, 2 o 3 meses.")
    if np.any(valores < 0):
        raise ValueError("El histórico contiene ventas negativas; corrige esos datos antes de pronosticar.")

    if metodo == PROMEDIO_HISTORICO:
        estimacion = float(np.mean(valores))
        return {"predicciones": [estimacion] * periodos}
    if metodo == NAIVE:
        return {"predicciones": [float(valores[-1])] * periodos}
    if metodo == SEASONAL_NAIVE:
        temporada = 12
        if len(valores) < temporada * 2:
            raise ValueError("Seasonal Naive requiere al menos 24 periodos para observar dos ciclos anuales.")
        return {"predicciones": [float(valores[-temporada + paso - 1]) for paso in range(1, periodos + 1)],
                "temporada": temporada}

    if metodo in (MEDIA_MOVIL_SIMPLE, MEDIA_MOVIL_PONDERADA):
        try:
            solicitada = int(ventana)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("La ventana de la media móvil debe ser 3, 6 o 12 meses.") from exc
        if solicitada not in (3, 6, 12):
            raise ValueError("La ventana de la media móvil debe ser 3, 6 o 12 meses.")
        usados = min(solicitada, len(valores))
        if metodo == MEDIA_MOVIL_SIMPLE:
            estimacion = float(np.mean(valores[-usados:]))
            return {
                "predicciones": [estimacion] * periodos,
                "ventana_efectiva": usados,
            }
        pesos = np.arange(1, usados + 1, dtype="float64")
        ponderaciones = pesos / pesos.sum()
        estimacion = float(np.dot(valores[-usados:], ponderaciones))
        return {
            "predicciones": [estimacion] * periodos,
            "ponderaciones": ponderaciones.tolist(),
            "periodos_ponderados": usados,
        }

    if metodo == SUAVIZAMIENTO_EXPONENCIAL:
        return _pronostico_suavizamiento(valores, periodos)
    if metodo == HOLT:
        return _ajustar_holt(valores, periodos)
    if metodo == HOLT_WINTERS:
        return _ajustar_holt_winters(valores, periodos)
    if metodo == CROSTON:
        return _pronostico_croston(valores, periodos)
    if metodo == SBA:
        return _pronostico_croston(valores, periodos, sba=True)
    if metodo == TSB:
        return _pronostico_tsb(valores, periodos)

    raise ValueError(f"Método de pronóstico no admitido: {metodo}.")


def evaluar_metodo(serie, metodo: str, ventana: int = 12, horizontes: int = 1) -> dict:
    """Evalúa orígenes móviles sin fuga temporal y conserva métricas por horizonte."""
    valores = _valores_serie(serie)
    try:
        pasos = int(horizontes)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("La evaluación temporal admite de uno a tres horizontes.") from exc
    if not 1 <= pasos <= 3:
        raise ValueError("La evaluación temporal admite de uno a tres horizontes.")
    resultado = {
        "metodo": metodo,
        "disponible": False,
        "validaciones": 0,
        "mae": None,
        "rmse": None,
        "wape": None,
        "mase": None,
        "bias": None,
        "error_std": None,
        "backtest": [],
        "horizon_metrics": {},
        "motivo": None,
    }
    origenes_disponibles = len(valores) - MINIMO_ENTRENAMIENTO - pasos + 1
    if origenes_disponibles < MINIMO_VALIDACIONES:
        resultado["motivo"] = (
            f"Se requieren al menos {MINIMO_ENTRENAMIENTO + pasos + MINIMO_VALIDACIONES - 1} "
            f"periodos para evaluar {pasos} horizontes con 3 validaciones temporales."
        )
        return resultado

    backtests_por_horizonte = {paso: [] for paso in range(1, pasos + 1)}
    errores = []
    for paso in range(1, pasos + 1):
        primer_origen = max(MINIMO_ENTRENAMIENTO, len(valores) - MAX_BACKTEST_ORIGINS - paso + 1)
        for origen in range(primer_origen, len(valores) - paso + 1):
            try:
                prediccion = calcular_pronostico(
                    valores[:origen], metodo, horizonte=paso, ventana=ventana,
                )["predicciones"][-1]
            except Exception as exc:
                errores.append(str(exc))
                continue
            escala = float(np.abs(np.diff(valores[:origen])).mean()) if origen > 1 else None
            backtests_por_horizonte[paso].append({
                "indice": origen + paso - 1,
                "origen": origen,
                "real": float(valores[origen + paso - 1]),
                "pronostico": float(prediccion),
                "escala": escala,
            })

    cantidad_minima = min(len(backtests) for backtests in backtests_por_horizonte.values())
    if cantidad_minima < MINIMO_VALIDACIONES:
        resultado["validaciones"] = cantidad_minima
        resultado["motivo"] = errores[0] if errores else "No hay suficientes predicciones temporales válidas."
        return resultado

    pronosticos_historicos = [
        {"indice": item["indice"], "real": item["real"], "pronostico": item["pronostico"]}
        for item in backtests_por_horizonte[1]
    ]
    horizontes_metricas = {}
    todos_reales = []
    todos_predichos = []
    todas_escalas = []
    for paso in range(1, pasos + 1):
        backtests = backtests_por_horizonte[paso]
        reales_np = np.asarray([item["real"] for item in backtests], dtype="float64")
        predichos_np = np.asarray([item["pronostico"] for item in backtests], dtype="float64")
        diferencias = predichos_np - reales_np
        escala = np.asarray([item["escala"] for item in backtests], dtype="float64")
        escalas_validas = escala[np.isfinite(escala) & (escala > np.finfo("float64").eps)]
        suma_real_absoluta = float(np.abs(reales_np).sum())
        suma_real = float(reales_np.sum())
        horizontes_metricas[str(paso)] = {
            "validaciones": int(len(reales_np)),
            "origenes": [item["origen"] for item in backtests],
            "mae": float(np.abs(diferencias).mean()),
            "rmse": float(np.sqrt(np.mean(np.square(diferencias)))),
            "wape": (float(np.abs(diferencias).sum() / suma_real_absoluta * 100)
                     if suma_real_absoluta > 0 else None),
            "mase": (float(np.abs(diferencias).mean() / escalas_validas.mean())
                     if len(escalas_validas) and escalas_validas.mean() > 0 else None),
            "bias": (float(diferencias.sum() / suma_real * 100)
                     if abs(suma_real) > np.finfo("float64").eps else None),
            "error_std": float(np.std(diferencias, ddof=1)) if len(diferencias) > 1 else 0.0,
            "residuales": diferencias.tolist(),
        }
        todos_reales.extend(reales_np.tolist())
        todos_predichos.extend(predichos_np.tolist())
        todas_escalas.extend(escalas_validas.tolist())

    reales_np = np.asarray(todos_reales, dtype="float64")
    predichos_np = np.asarray(todos_predichos, dtype="float64")
    diferencias = predichos_np - reales_np
    total_absoluto_real = float(np.abs(reales_np).sum())
    total_real = float(reales_np.sum())
    resultado.update(
        disponible=True,
        validaciones=cantidad_minima,
        mae=float(np.abs(diferencias).mean()),
        rmse=float(np.sqrt(np.mean(np.square(diferencias)))),
        wape=(float(np.abs(diferencias).sum() / total_absoluto_real * 100)
              if total_absoluto_real > 0 else None),
        mase=(float(np.abs(diferencias).mean() / np.mean(todas_escalas))
              if todas_escalas and np.mean(todas_escalas) > 0 else None),
        bias=(float(diferencias.sum() / total_real * 100)
              if abs(total_real) > np.finfo("float64").eps else None),
        error_std=(float(np.std(diferencias, ddof=1)) if len(diferencias) > 1 else 0.0),
        backtest=pronosticos_historicos,
        horizon_metrics=horizontes_metricas,
    )
    return resultado


def comparar_metodos(serie, ventana: int = 12) -> dict:
    """Compara los métodos; declara menor MAE solo si los tres se evaluaron válidamente."""
    resultados = [evaluar_metodo(serie, metodo, ventana) for metodo in METODOS_FORECAST]
    if all(resultado["disponible"] for resultado in resultados):
        mejor = min(resultados, key=lambda resultado: resultado["mae"])
        mejor_metodo = mejor["metodo"]
    else:
        mejor_metodo = None
    return {"resultados": resultados, "mejor_metodo": mejor_metodo}


def comparar_modelos(serie, ventana: int = 12) -> dict:
    """Compara modelos con backtesting de uno, dos y tres pasos, sin mezclar el futuro."""
    comportamiento = resumir_estadisticas(serie)["comportamiento"]
    resultados = []
    for metodo in TODOS_METODOS_FORECAST:
        if metodo in (CROSTON, SBA, TSB) and comportamiento != "Demanda intermitente":
            resultados.append({
                "metodo": metodo, "disponible": False, "validaciones": 0, "mae": None,
                "wape": None, "bias": None, "error_std": None,
                "motivo": "Reservado para series clasificadas como demanda intermitente.",
            })
        else:
            resultados.append(evaluar_metodo(serie, metodo, ventana, horizontes=3))
    disponibles = [resultado for resultado in resultados if resultado["disponible"]]
    mejor_metodo = None
    criterio = None
    motivo = "No hay dos modelos con validación temporal suficiente en los tres horizontes."
    if len(disponibles) >= 2:
        criterio = "ranking medio: MAE/RMSE/WAPE/MASE, |Bias| y estabilidad (horizontes 1–3)"
        metricas = {
            "mae_medio": lambda item: [valor["mae"] for valor in item["horizon_metrics"].values()],
            "rmse_medio": lambda item: [valor["rmse"] for valor in item["horizon_metrics"].values()],
            "wape_medio": lambda item: [
                valor["wape"] for valor in item["horizon_metrics"].values() if valor["wape"] is not None
            ],
            "mase_medio": lambda item: [
                valor["mase"] for valor in item["horizon_metrics"].values() if valor["mase"] is not None
            ],
            "abs_bias": lambda item: [abs(item["bias"])] if item["bias"] is not None else [],
            "estabilidad_error": lambda item: [item["error_std"]] if item["error_std"] is not None else [],
        }
        puntuaciones = {item["metodo"]: [] for item in disponibles}
        for nombre, extraer in metricas.items():
            valores_metricos = {item["metodo"]: extraer(item) for item in disponibles}
            resumenes = {
                metodo: float(np.mean(valores))
                for metodo, valores in valores_metricos.items() if valores
            }
            if len(resumenes) < 2:
                continue
            orden = sorted(resumenes.items(), key=lambda par: par[1])
            indice = 0
            while indice < len(orden):
                fin = indice + 1
                while fin < len(orden) and np.isclose(orden[fin][1], orden[indice][1]):
                    fin += 1
                rango_medio = (indice + 1 + fin) / 2
                for metodo, _ in orden[indice:fin]:
                    puntuaciones[metodo].append(rango_medio)
                indice = fin
        puntuaciones_finales = {
            metodo: float(np.mean(rangos))
            for metodo, rangos in puntuaciones.items() if rangos
        }
        for resultado in disponibles:
            resultado["ranking_score"] = puntuaciones_finales.get(resultado["metodo"])
        if len(puntuaciones_finales) >= 2:
            mejor_valor = min(puntuaciones_finales.values())
            ganadores = [
                resultado for resultado in disponibles
                if resultado.get("ranking_score") is not None
                and np.isclose(resultado["ranking_score"], mejor_valor)
            ]
        else:
            ganadores = []
        if len(ganadores) == 1:
            mejor_metodo = ganadores[0]["metodo"]
            motivo = (
                f"{mejor_metodo} obtuvo el mejor ranking medio conjunto de error, sesgo y "
                "estabilidad en validación temporal de uno a tres pasos."
            )
        else:
            cantidad = len(ganadores) if ganadores else len(puntuaciones_finales)
            motivo = f"Empate entre {cantidad} modelos en {criterio}; no se declara ganador único."
    return {"resultados": resultados, "mejor_metodo": mejor_metodo, "criterio": criterio, "motivo": motivo}


def resumir_estadisticas(serie) -> dict:
    """Calcula medidas descriptivas sobre periodos observados, sin completar faltantes."""
    valores = _valores_serie(serie)
    tendencia = resumir_tendencia(valores)
    promedio = float(np.mean(valores))
    desviacion = float(np.std(valores, ddof=1)) if len(valores) > 1 else 0.0
    coeficiente = desviacion / abs(promedio) if abs(promedio) > np.finfo("float64").eps else None
    positivos = int(np.count_nonzero(valores > 0))
    adi = len(valores) / positivos if positivos else None
    cv_demanda = (
        float(np.std(valores[valores > 0], ddof=1) / abs(np.mean(valores[valores > 0])))
        if positivos > 1 and np.mean(valores[valores > 0]) != 0 else None
    )
    median = float(np.median(valores))
    meses_sin_ventas = int(np.count_nonzero(valores == 0))
    media_previa = float(np.mean(valores[-6:-3])) if len(valores) >= 6 else None
    media_reciente = float(np.mean(valores[-3:])) if len(valores) >= 3 else None
    variacion_reciente = (
        (media_reciente - media_previa) / abs(media_previa) * 100
        if media_previa is not None and media_reciente is not None
        and abs(media_previa) > np.finfo("float64").eps else None
    )
    indices_atipicos = []
    if len(valores) >= 5:
        mad = float(np.median(np.abs(valores - median)))
        if mad > np.finfo("float64").eps:
            z_robusto = 0.6745 * (valores - median) / mad
            indices_atipicos = np.flatnonzero(np.abs(z_robusto) > 3.5).astype(int).tolist()
        else:
            q1, q3 = np.quantile(valores, [0.25, 0.75])
            rango_intercuartil = float(q3 - q1)
            if rango_intercuartil > np.finfo("float64").eps:
                indices_atipicos = np.flatnonzero(
                    (valores < q1 - 1.5 * rango_intercuartil)
                    | (valores > q3 + 1.5 * rango_intercuartil)
                ).astype(int).tolist()
    comportamiento = "Datos insuficientes"
    if positivos == 0:
        comportamiento = "Sin demanda observable"
    elif len(valores) >= 4:
        if adi is not None and adi >= 1.32:
            comportamiento = "Demanda intermitente"
        elif len(valores) >= 24:
            primero, segundo = valores[:-12], valores[12:]
            correlacion = float(np.corrcoef(primero, segundo)[0, 1]) if np.std(primero) and np.std(segundo) else 0.0
            estacionalidad = float(np.std(valores.reshape(-1, 12).mean(axis=0))) if len(valores) % 12 == 0 else 0.0
            if correlacion >= 0.7 and estacionalidad > abs(promedio) * 0.1:
                comportamiento = "Demanda estacional"
        if comportamiento == "Datos insuficientes":
            x = np.arange(len(valores), dtype="float64")
            pendiente = float(np.polyfit(x, valores, 1)[0])
            estimados = pendiente * x + float(np.mean(valores - pendiente * x))
            variacion_ajustada = float((estimados[-1] - estimados[0]) / abs(promedio) * 100) if promedio else 0.0
            suma_total = float(np.sum((valores - promedio) ** 2))
            r_cuadrado = 1 - float(np.sum((valores - estimados) ** 2)) / suma_total if suma_total else 1.0
            if abs(variacion_ajustada) >= 15 and r_cuadrado >= 0.35:
                comportamiento = "Demanda creciente" if pendiente > 0 else "Demanda decreciente"
            elif coeficiente is not None and coeficiente <= 0.5:
                comportamiento = "Demanda estable"
            else:
                comportamiento = "Demanda irregular"
    return {
        **tendencia,
        "promedio_mensual": promedio,
        "desviacion_estandar": desviacion,
        "coeficiente_variacion": coeficiente,
        "mediana_mensual": median,
        "promedio_ultimos_3": float(np.mean(valores[-3:])),
        "promedio_ultimos_6": float(np.mean(valores[-6:])),
        "meses_sin_ventas": meses_sin_ventas,
        "periodos_con_demanda": positivos,
        "adi": adi,
        "cv_demanda": cv_demanda,
        "cv2_demanda": float(cv_demanda ** 2) if cv_demanda is not None else None,
        "variacion_ultimos_3_vs_anteriores": variacion_reciente,
        "indices_atipicos": indices_atipicos,
        "pendiente_tendencia": float(np.polyfit(np.arange(len(valores)), valores, 1)[0]) if len(valores) > 1 else None,
        "comportamiento": comportamiento,
    }
