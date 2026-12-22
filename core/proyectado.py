"""Motor de cálculo de sugeridos de compra para la vista Proyectado."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

from core.parametros import normalizar_booleano, normalizar_meses_historico


def _num(serie: pd.Series | None, index) -> pd.Series:
    if serie is None:
        return pd.Series(0.0, index=index)
    return pd.to_numeric(serie, errors="coerce").fillna(0.0).clip(lower=0)


def _numero_config(cfg: dict, clave: str, predeterminado: float) -> float:
    """Convierte un parámetro numérico y usa el valor seguro ante datos inválidos."""
    try:
        valor = float(cfg.get(clave, predeterminado))
    except (TypeError, ValueError, OverflowError):
        return float(predeterminado)
    return valor if np.isfinite(valor) else float(predeterminado)


def _abc(valores: pd.Series) -> pd.Series:
    v = pd.to_numeric(valores, errors="coerce").fillna(0).clip(lower=0)
    total = float(v.sum())
    if total <= 0:
        return pd.Series("C", index=v.index)
    acumulado = v.sort_values(ascending=False, kind="stable").cumsum() / total
    etiquetas = pd.Series("C", index=v.index)
    etiquetas.loc[acumulado.index[acumulado <= 0.80]] = "A"
    etiquetas.loc[acumulado.index[(acumulado > 0.80) & (acumulado <= 0.95)]] = "B"
    # El artículo que cruza un umbral queda en la clase correspondiente al acumulado.
    anterior = acumulado.shift(1).fillna(0)
    etiquetas.loc[acumulado.index[(anterior < 0.80) & (acumulado > 0.80)]] = "A"
    etiquetas.loc[acumulado.index[(anterior < 0.95) & (acumulado > 0.95)]] = "B"
    return etiquetas


def _clase_abc(valor) -> str | None:
    if valor is None or pd.isna(valor):
        return None
    coincidencia = re.search(r"(?<![A-Z])([ABC])(?![A-Z])", str(valor).strip().upper())
    return coincidencia.group(1) if coincidencia else None


def _datos_representante(datos: pd.DataFrame, mapeo: dict, cfg: dict,
                         ventas_cols: list[str]) -> tuple[pd.Series, pd.Series, pd.Series]:
    if ventas_cols:
        ventas = datos[ventas_cols].apply(pd.to_numeric, errors="coerce").fillna(0).clip(lower=0).sum(axis=1)
    else:
        ventas = pd.to_numeric(datos["Venta promedio origen"], errors="coerce").fillna(0).clip(lower=0)

    columna_abc = mapeo.get("abc_sistema")
    clases_sistema = None
    originales = None
    if cfg.get("abc_origen") == "Sistema" and columna_abc in datos.columns:
        originales = datos[columna_abc].astype("string")
        clases_sistema = originales.map(_clase_abc)
        if clases_sistema.notna().all():
            prioridad = clases_sistema.map({"A": 0, "B": 1, "C": 2}).astype(int)
            return prioridad, originales.astype(str), ventas

    valor_abc = ventas
    if cfg.get("abc_base") == "Rentabilidad":
        margen = (datos["Precio de venta"] - datos["Costo unitario"]).clip(lower=0)
        valor_abc = margen * ventas
        if "Aviso ABC" in datos:
            datos["Aviso ABC"] = ""
        if (datos["Precio de venta"] <= 0).all():
            valor_abc = ventas
    calculada = _abc(valor_abc).astype("object")
    clases = calculada.copy()
    visualizadas = calculada.copy()
    if clases_sistema is not None:
        validas = clases_sistema.notna()
        clases.loc[validas] = clases_sistema.loc[validas]
        visualizadas.loc[validas] = originales.loc[validas].astype(str)
    prioridad = clases.map({"A": 0, "B": 1, "C": 2}).fillna(3).astype(int)
    return prioridad, visualizadas, ventas


def _consolidar_equivalencias(datos: pd.DataFrame, mapeo: dict, cfg: dict,
                              ventas_cols: list[str], columnas_suma: list[str]) -> pd.DataFrame:
    """Agrupa por un identificador explícito y conserva como referencia el mejor artículo."""
    columna_grupo = mapeo.get("similar")
    if not columna_grupo or columna_grupo not in datos.columns:
        return datos
    grupos_normalizados = datos[columna_grupo].astype("string").str.strip().str.casefold()
    if not (grupos_normalizados.notna() & grupos_normalizados.ne("")).any():
        return datos

    prioridad, categorias, volumen = _datos_representante(datos, mapeo, cfg, ventas_cols)
    ids_validos = grupos_normalizados.notna() & grupos_normalizados.ne("")
    cantidades_grupo = grupos_normalizados.loc[ids_validos].value_counts(sort=False)
    repetidos = ids_validos & grupos_normalizados.map(cantidades_grupo).gt(1)
    filas_simples = datos.loc[~repetidos].copy()
    filas_simples["Código similar"] = filas_simples[columna_grupo]
    filas_simples["Código representativo"] = filas_simples["Código"].astype(str)
    filas_simples["Categoría ABC representativa"] = categorias.loc[filas_simples.index].astype(str)
    filas_simples["Códigos equivalentes"] = filas_simples["Código"].astype(str)
    filas_simples["Cantidad de códigos equivalentes"] = 1
    if not repetidos.any():
        return filas_simples.reset_index(drop=True)

    consolidados = []
    grupos_repetidos = grupos_normalizados.loc[repetidos].groupby(
        grupos_normalizados.loc[repetidos], sort=False,
    ).groups
    columna_orden = "__arex_orden_original__"
    while columna_orden in datos.columns:
        columna_orden += "_"
    for indices in grupos_repetidos.values():
        grupo = datos.loc[indices]
        candidatos = pd.DataFrame({
            "prioridad": prioridad.loc[indices],
            "ventas": volumen.loc[indices],
            "orden": range(len(indices)),
        }, index=indices)
        indice_representante = candidatos.sort_values(
            ["prioridad", "ventas", "orden"], ascending=[True, False, True], kind="stable",
        ).index[0]
        representante = grupo.loc[indice_representante].to_dict()
        for columna in columnas_suma:
            if columna in grupo.columns and columna not in {"Código", columna_grupo}:
                representante[columna] = pd.to_numeric(
                    grupo[columna], errors="coerce",
                ).fillna(0).clip(lower=0).sum()

        codigos = list(dict.fromkeys(grupo["Código"].astype(str).tolist()))
        codigo_representante = str(representante["Código"])
        representante["Código similar"] = representante.get(columna_grupo)
        representante["Código representativo"] = codigo_representante
        representante["Categoría ABC representativa"] = str(categorias.loc[indice_representante])
        representante["Códigos equivalentes"] = ", ".join(codigos)
        representante["Cantidad de códigos equivalentes"] = len(codigos)
        representante[columna_orden] = min(indices)
        consolidados.append(representante)
    filas_simples[columna_orden] = filas_simples.index
    filas_simples = pd.concat([filas_simples, pd.DataFrame(consolidados)], ignore_index=True, sort=False)
    return filas_simples.sort_values(columna_orden, kind="stable").drop(columns=columna_orden).reset_index(drop=True)


def _tendencia_ventas(matriz: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Compara la mitad reciente del histórico con la mitad más antigua."""
    if matriz.empty or matriz.shape[1] == 0:
        vacio = pd.Series("Sin datos", index=matriz.index, dtype="object")
        return vacio, pd.Series(0.0, index=matriz.index), pd.Series(
            "No hay columnas de ventas mensuales para calcular la tendencia.", index=matriz.index,
        )

    if matriz.shape[1] == 1:
        media_reciente = matriz.iloc[:, 0]
        categorias = np.where(media_reciente > 0, "Moderada", "Ventas Bajas")
        comentarios = np.where(
            media_reciente > 0,
            "Solo hay un mes de ventas; no es posible comparar períodos.",
            "No se registraron ventas en el mes disponible.",
        )
        return (pd.Series(categorias, index=matriz.index), pd.Series(0.0, index=matriz.index),
                pd.Series(comentarios, index=matriz.index))

    corte = max(matriz.shape[1] // 2, 1)
    media_antigua = matriz.iloc[:, :corte].mean(axis=1)
    media_reciente = matriz.iloc[:, corte:].mean(axis=1)
    variacion = pd.Series(np.where(
        media_antigua > 0,
        (media_reciente - media_antigua) / media_antigua * 100,
        np.where(media_reciente > 0, 100.0, 0.0),
    ), index=matriz.index)
    sin_ventas_recientes = media_reciente <= 0
    categorias = np.select(
        [variacion >= 20, (variacion <= -20) | sin_ventas_recientes],
        ["A Alza", "Ventas Bajas"], default="Moderada",
    )
    comentarios = np.select(
        [categorias == "A Alza", categorias == "Ventas Bajas"],
        ["Ventas en alza; el promedio del período reciente aumentó frente al más antiguo.",
         "Ventas bajas o en disminución; revisar existencias antes de reponer."],
        default="Ventas moderadas; el promedio de ambos períodos se mantiene relativamente estable.",
    )
    return (pd.Series(categorias, index=matriz.index), variacion,
            pd.Series(comentarios, index=matriz.index))


def ajustar_lote_pedido(datos: pd.DataFrame, cfg: dict, necesidad: pd.Series) -> np.ndarray:
    """Respeta mínimos y múltiplos de proveedor también en ajustes manuales."""
    minimo_global = _numero_config(cfg, "min_pedido", 0)
    multiplo_global = _numero_config(cfg, "multiplo", 1)
    minimo_pedido = datos["Mínimo proveedor origen"].where(datos["Mínimo proveedor origen"] > 0, minimo_global)
    multiplo = datos["Múltiplo proveedor origen"].where(datos["Múltiplo proveedor origen"] > 0, multiplo_global).clip(lower=1)
    cantidad_pedido = np.maximum(necesidad, minimo_pedido)
    sugerido = np.ceil(cantidad_pedido / multiplo) * multiplo
    return np.where(necesidad > 0, np.maximum(sugerido, 0), 0)


def calcular_sugerido(datos: pd.DataFrame, cfg: dict, stock_fisico: pd.Series,
                      stock_considerado: pd.Series) -> pd.DataFrame:
    """Calcula el objetivo, la cantidad sugerida y su motivo para cada fila de Proyectado."""
    datos = datos.copy()
    demanda_lead = (datos["Venta promedio mensual"] / 30.0) * datos["Lead time (días)"]
    from statistics import NormalDist
    nivel_servicio = min(max(_numero_config(cfg, "servicio", 95) / 100.0, 0.80), 0.999)
    z_servicio = NormalDist().inv_cdf(nivel_servicio)
    seguridad_porcentual = demanda_lead * _numero_config(cfg, "seguridad", 20) / 100.0
    seguridad_estadistica = datos["Desviación estándar"] * z_servicio * np.sqrt(datos["Lead time (días)"] / 30.0)
    objetivo = demanda_lead + datos["Venta promedio mensual"] + seguridad_porcentual + seguridad_estadistica
    minimo_stock = datos["Stock mínimo"]
    maximo_stock = datos["Stock máximo"]
    stock_bajo = stock_fisico.le(0) | stock_fisico.lt(minimo_stock)
    objetivo = pd.Series(np.where(stock_bajo, np.maximum(objetivo, minimo_stock), objetivo), index=datos.index)
    if cfg.get("usar_maximo", True):
        objetivo = pd.Series(np.where(maximo_stock > 0, np.minimum(objetivo, maximo_stock), objetivo), index=datos.index)

    posicion_inventario = datos["Disponibilidad proyectada"]
    necesidad = (objetivo - posicion_inventario).clip(lower=0)
    if cfg.get("explicar_abastecimiento"):
        datos["Demanda durante plazo"] = demanda_lead
        datos["Seguridad porcentual (unidades)"] = seguridad_porcentual
        datos["Seguridad estadística (unidades)"] = seguridad_estadistica
        datos["Objetivo de inventario"] = objetivo
    datos["Necesidad antes de múltiplos"] = necesidad
    datos["Sugerido de compra"] = ajustar_lote_pedido(datos, cfg, necesidad)


    if cfg.get("usar_efectividad", True):
        baja_efectividad = datos["Efectividad de ventas (%)"] < _numero_config(cfg, "efectividad_min", 50)
    else:
        baja_efectividad = pd.Series(False, index=datos.index)
    maximo_alcanzado = (maximo_stock > 0) & posicion_inventario.ge(maximo_stock)
    esperar_recepcion = stock_bajo & datos["Inventario comprometido"].gt(0) & posicion_inventario.ge(objetivo)
    ventas_bajas = datos["Tendencia"].eq("Ventas Bajas")
    stock_elevado = stock_fisico.ge(np.maximum(minimo_stock, datos["Venta promedio mensual"] * 2))
    evitar_compra_ventas_bajas = ventas_bajas & stock_elevado & ~stock_bajo
    datos.loc[evitar_compra_ventas_bajas, "Sugerido de compra"] = 0
    lead_time_elevado = (datos["Lead time (días)"] >= 60) & datos["Tendencia"].eq("Moderada")
    adelantar_compra = lead_time_elevado & posicion_inventario.lt(demanda_lead) & datos["Sugerido de compra"].gt(0)
    cerca_minimo = (stock_considerado > minimo_stock) & (
        stock_considerado <= minimo_stock + (datos["Venta promedio mensual"] * 0.25).clip(lower=1)
    )
    datos["Estado de compra"] = np.select(
        [esperar_recepcion, maximo_alcanzado, evitar_compra_ventas_bajas, adelantar_compra,
         (datos["Sugerido de compra"] > 0) & baja_efectividad,
         datos["Sugerido de compra"] > 0,
         (stock_considerado <= minimo_stock) & (stock_considerado > 0), cerca_minimo,
         stock_considerado > minimo_stock],
        ["Esperar recepción", "No comprar", "Evitar nuevas compras", "Adelantar compra",
         "Revisar baja efectividad", "Requiere compra", "Cerca del mínimo", "Cerca del mínimo",
         "Stock suficiente"], default="Sin stock")
    datos["Comentario de Arex"] = np.select(
        [esperar_recepcion, maximo_alcanzado, evitar_compra_ventas_bajas, adelantar_compra,
         (datos["Sugerido de compra"] > 0) & baja_efectividad,
         datos["Sugerido de compra"] > 0,
         (stock_considerado <= minimo_stock) & (stock_considerado > 0), cerca_minimo,
         stock_considerado > minimo_stock],
        ["El stock disponible es bajo, pero las recepciones comprometidas cubren la necesidad; esperar la llegada.",
         "La disponibilidad proyectada alcanzó o superó el máximo; no comprar.",
         "Las ventas están bajas y el inventario es elevado; evitar nuevas compras.",
         "El lead time es largo y la demanda se mantiene; adelantar la compra para prevenir agotamientos.",
         "Existe necesidad calculada, pero la efectividad de ventas es baja; validar recurrencia antes de ordenar.",
         "Se recomienda revisar la compra según demanda, cobertura y compromisos.",
         "El inventario alcanzó el mínimo; vigilar reposición.",
         "El inventario está próximo al mínimo; monitorear su consumo.",
         "No requiere compra inmediata; mantiene existencias por encima del mínimo."],
        default="Sin existencias; validar demanda e historial antes de ordenar.")
    return datos


def calcular_proyectado(df: pd.DataFrame, mapeo: dict, cfg: dict) -> pd.DataFrame:
    """Devuelve un DataFrame enriquecido. No modifica el DataFrame de origen."""
    if df is None or df.empty:
        return pd.DataFrame()
    from core.carga import resolver_columnas_venta

    datos = df.copy().reset_index(drop=True)

    def fuente(rol):
        nombre = mapeo.get(rol)
        return datos[nombre] if nombre and nombre in datos.columns else None

    def asignar(nombre, rol, default=0.0):
        serie = fuente(rol)
        datos[nombre] = pd.to_numeric(serie, errors="coerce").fillna(default).clip(lower=0) if serie is not None else default

    codigo, descripcion = fuente("codigo"), fuente("descripcion")
    datos["Código"] = codigo.astype(str).replace({"nan": "SIN-CODIGO", "None": "SIN-CODIGO"}) if codigo is not None else [f"SIN-COD-{i+1}" for i in range(len(datos))]
    datos["Descripción"] = descripcion.fillna("").astype(str) if descripcion is not None else ""

    # Campos informativos nuevos (solo se agregan si están mapeados).
    for rol, nombre in (("marca", "Marca"), ("numero_interno", "Número interno"), ("descripcion_en", "Descripción en inglés")):
        serie = fuente(rol)
        if serie is not None:
            datos[nombre] = serie.fillna("").astype(str)
    serie_fecha = fuente("fecha_llegada")
    if serie_fecha is not None:
        datos["Fecha prev. de llegada"] = pd.to_datetime(serie_fecha, errors="coerce", dayfirst=True)

    for rol, nombre in (("stock", "Stock actual"), ("transito", "Stock en tránsito"),
                        ("compra", "Compras abiertas"), ("pendiente_despacho", "Pendiente de despacho"),
                        ("minimo", "Stock mínimo"), ("maximo", "Stock máximo"),
                        ("costo", "Costo unitario"), ("precio_venta", "Precio de venta"),
                        ("leadtime", "Lead time (días)"), ("venta_prom", "Venta promedio origen"),
                        ("prediccion", "Predicción origen"),
                        ("min_pedido_proveedor", "Mínimo proveedor origen"),
                        ("multiplo_proveedor", "Múltiplo proveedor origen")):
        asignar(nombre, rol)
    datos["Lead time (días)"] = datos["Lead time (días)"].where(
        datos["Lead time (días)"] > 0, _numero_config(cfg, "leadtime", 30),
    )

    meses_historico = normalizar_meses_historico(cfg.get("hist"))
    ventas_cols = resolver_columnas_venta(
        list(df.columns), cfg.get("ventas_ultimo"), cfg.get("ventas_actual"),
    )[:meses_historico]
    for nombre in ventas_cols:
        datos[nombre] = pd.to_numeric(datos[nombre], errors="coerce").fillna(0).clip(lower=0)

    suma_cols = ["Stock actual", "Stock en tránsito", "Compras abiertas", "Pendiente de despacho", "Venta promedio origen", "Predicción origen"] + ventas_cols
    columna_similar = mapeo.get("similar")
    consolidar_equivalentes = (
        normalizar_booleano(cfg.get("consolidar_equivalentes"), predeterminado=False)
        and columna_similar in datos.columns
    )
    if consolidar_equivalentes:
        identificadores = datos[columna_similar].astype("string").str.strip()
        consolidar_equivalentes = bool((identificadores.notna() & identificadores.ne("")).any())
    if consolidar_equivalentes:
        for rol in ("stock", "transito", "compra", "pendiente_despacho", "venta_prom", "prediccion"):
            columna = mapeo.get(rol)
            if columna and columna in datos.columns and columna not in suma_cols:
                datos[columna] = pd.to_numeric(datos[columna], errors="coerce").fillna(0).clip(lower=0)
                suma_cols.append(columna)

    if cfg.get("agrupar", True):
        # Datos de referencia (mínimo, máximo, proveedor, precios) se conservan como primer valor.
        claves_agrupacion = ["Código"]
        columna_temporal_equivalencia = None
        if consolidar_equivalentes:
            columna_temporal_equivalencia = "__arex_grupo_equivalencia__"
            while columna_temporal_equivalencia in datos.columns:
                columna_temporal_equivalencia += "_"
            datos[columna_temporal_equivalencia] = (
                datos[columna_similar].astype("string").str.strip().str.casefold().fillna("")
            )
            claves_agrupacion.append(columna_temporal_equivalencia)
        agregacion = {
            c: ("sum" if c in suma_cols else "first")
            for c in datos.columns if c not in claves_agrupacion
        }
        if "Fecha prev. de llegada" in agregacion:
            agregacion["Fecha prev. de llegada"] = "min"  # la llegada más próxima del grupo
        datos = datos.groupby(claves_agrupacion, as_index=False, dropna=False).agg(agregacion)
        if columna_temporal_equivalencia:
            datos = datos.drop(columns=columna_temporal_equivalencia)

    if consolidar_equivalentes:
        datos = _consolidar_equivalencias(datos, mapeo, cfg, ventas_cols, suma_cols)

    return recalcular_detalle(datos, mapeo, cfg, ventas_cols)


def recalcular_detalle(datos, mapeo, cfg, ventas_cols):
    """Actualiza indicadores sobre artículos ya agrupados, sin volver a sumar existencias."""
    meses_historico = normalizar_meses_historico(cfg.get("hist"))
    if ventas_cols:
        matriz = datos[ventas_cols].apply(pd.to_numeric, errors="coerce").fillna(0).clip(lower=0)
        datos["Unidades vendidas histórico"] = matriz.sum(axis=1)
        datos["Meses con ventas"] = (matriz > 0).sum(axis=1)
        datos["Efectividad de ventas (%)"] = datos["Meses con ventas"] / max(len(ventas_cols), 1) * 100
        demanda_mensual = matriz.mean(axis=1)
        desviacion = matriz.std(axis=1, ddof=1).fillna(0)
        (datos["Tendencia"], datos["Tendencia (%)"],
         datos["Comentario de tendencia"]) = _tendencia_ventas(matriz)
    else:
        demanda_mensual = datos["Predicción origen"].where(datos["Predicción origen"] > 0, datos["Venta promedio origen"])
        datos["Unidades vendidas histórico"] = datos["Venta promedio origen"] * meses_historico
        datos["Meses con ventas"] = np.where(datos["Venta promedio origen"] > 0, meses_historico, 0)
        datos["Efectividad de ventas (%)"] = np.where(datos["Venta promedio origen"] > 0, 100.0, 0.0)
        desviacion = pd.Series(0.0, index=datos.index)
        datos["Tendencia"] = "Sin datos"
        datos["Tendencia (%)"] = 0.0
        datos["Comentario de tendencia"] = "No hay columnas M.12…M.1 para comparar la tendencia de ventas."
    if cfg.get("demanda_publicada"):
        # Mantiene variabilidad, tendencia, ABC, efectividad y seguridad del historial.
        datos["Demanda base antes del pronóstico"] = demanda_mensual if ventas_cols or mapeo.get("venta_prom") else np.nan
        demanda_mensual = datos["Demanda predictiva mensual"]
    datos["Venta promedio mensual"] = pd.Series(demanda_mensual, index=datos.index).fillna(0)
    datos["Desviación estándar"] = pd.Series(desviacion, index=datos.index).fillna(0)

    stock_fisico = datos["Stock actual"]
    stock = stock_fisico.copy()
    transito = datos["Stock en tránsito"]
    # Si el analista considera el tránsito como parte del stock, el stock efectivo sube y todo el análisis
    # (necesidad, estado de compra, cercanía al mínimo) se recalcula con él; el tránsito deja de restarse
    # aparte como inventario comprometido para no contarlo dos veces.
    transito_en_stock = bool(cfg.get("transito_en_stock", False))
    if transito_en_stock:
        stock = stock + transito
        transito = 0.0
    datos["Stock considerado"] = stock
    # Compras abiertas es informativa; solo el pendiente de despacho configurado afecta el sugerido.
    pendiente_mapeado = bool(mapeo.get("pendiente_despacho"))
    if cfg.get("usar_pendiente", True) and pendiente_mapeado:
        pendiente = datos["Pendiente de despacho"]
    else:
        pendiente = 0.0
    datos["Inventario comprometido"] = transito + pendiente
    datos["Disponibilidad proyectada"] = stock + datos["Inventario comprometido"]
    abc_valor = datos["Unidades vendidas histórico"]
    if cfg.get("abc_base") == "Rentabilidad":
        margen = (datos["Precio de venta"] - datos["Costo unitario"]).clip(lower=0)
        datos["Rentabilidad estimada"] = margen * datos["Unidades vendidas histórico"]
        abc_valor = datos["Rentabilidad estimada"]
        if (datos["Precio de venta"] <= 0).all():
            datos["Aviso ABC"] = "No hay precio de venta válido; se utilizó la clasificación por unidades vendidas."
            abc_valor = datos["Unidades vendidas histórico"]
    if cfg.get("usar_abc", False):
        datos["ABC calculada"] = _abc(abc_valor)
        abc_nombre = mapeo.get("abc_sistema")
        if cfg.get("abc_origen") == "Sistema" and abc_nombre in datos.columns:
            datos["Categoría ABC"] = datos[abc_nombre].astype(str)
        else:
            datos["Categoría ABC"] = datos["ABC calculada"]
            if cfg.get("abc_origen") == "Sistema":
                datos["Aviso ABC"] = "No se asignó una columna ABC del sistema; se utilizó la clasificación calculada por Arex."

    return calcular_sugerido(datos, cfg, stock_fisico, stock)
