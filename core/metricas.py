"""Agregaciones mínimas para pintar el Dashboard.

En esta etapa solo se calculan conteos y sumas simples. La lógica de análisis real
(sugeridos, mínimos/máximos, predicción, lead time, etc.) se agregará en módulos
propios de ``core`` en la siguiente fase.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ESTADOS = ["Óptimo", "Bajo mínimo", "Rotura", "Sobrestock"]
COLUMNAS_ATENCION = ("codigo", "descripcion", "grupo", "procedencia", "stock", "minimo", "maximo", "sugerido")


def num(df: pd.DataFrame, col: str | None) -> pd.Series | None:
    """Columna convertida a numérico (None si no está asignada o no existe)."""
    if not col or col not in df.columns:
        return None
    return pd.to_numeric(df[col], errors="coerce")


def stock_efectivo(df: pd.DataFrame, m: dict, incluir_transito: bool | None = None) -> pd.Series | None:
    """Stock usado en todo el análisis.

    Es el stock actual; si en Configuraciones se activó «Considerar tránsito como parte del stock»
    y hay una columna de tránsito asignada, es stock actual + tránsito. Fuera de Streamlit se
    puede proporcionar ``incluir_transito`` explícitamente.
    """
    stock = num(df, m.get("stock"))
    if stock is None:
        return None
    if incluir_transito is None:
        try:
            import streamlit as st
            incluir_transito = bool(st.session_state.get("cfg_transito_stock", False))
        except Exception:
            incluir_transito = False
    if incluir_transito:
        transito = num(df, m.get("transito"))
        if transito is not None:
            return stock.fillna(0) + transito.fillna(0).clip(lower=0)
    return stock


def estado_stock(df: pd.DataFrame, m: dict, incluir_transito: bool | None = None) -> pd.Series | None:
    """Etiqueta cada SKU: Rotura, Bajo mínimo, Sobrestock u Óptimo."""
    stock = stock_efectivo(df, m, incluir_transito)
    if stock is None:
        return None
    stock = stock.fillna(0)
    condiciones, valores = [stock <= 0], ["Rotura"]
    minimo = num(df, m.get("minimo"))
    if minimo is not None:
        condiciones.append(stock < minimo)
        valores.append("Bajo mínimo")
    maximo = num(df, m.get("maximo"))
    if maximo is not None:
        condiciones.append(stock > maximo)
        valores.append("Sobrestock")
    return pd.Series(np.select(condiciones, valores, default="Óptimo"), index=df.index, name="Estado")


def calcular_kpis(
    df: pd.DataFrame,
    m: dict,
    estado: pd.Series | None,
    incluir_transito: bool | None = None,
) -> dict:
    k: dict = {"skus": len(df)}
    stock, costo = stock_efectivo(df, m, incluir_transito), num(df, m.get("costo"))
    if stock is not None and costo is not None:
        k["valor_inventario"] = float((stock.fillna(0) * costo.fillna(0)).sum())
    if estado is not None:
        k["rotura"] = int((estado == "Rotura").sum())
        k["bajo_minimo"] = int((estado == "Bajo mínimo").sum())
        k["sobrestock"] = int((estado == "Sobrestock").sum())
    sug = num(df, m.get("sugerido"))
    if sug is not None:
        k["sugerido_unidades"] = float(sug.fillna(0).sum())
        if costo is not None:
            k["sugerido_valor"] = float((sug.fillna(0) * costo.fillna(0)).sum())
    lead = num(df, m.get("leadtime"))
    if lead is not None and lead.notna().any():
        k["lead_prom"] = float(lead.mean())
    return k


def conteo(serie: pd.Series, categoria: str, valor: str = "SKUs") -> pd.DataFrame:
    """Frecuencia de cada categoría, lista para graficar."""
    return serie.dropna().astype(str).value_counts().rename_axis(categoria).reset_index(name=valor)


def ventas_mensuales(df: pd.DataFrame, columnas: list[str]) -> pd.DataFrame:
    """Suma de unidades por cada columna de venta mensual (en el orden dado)."""
    totales = [float(pd.to_numeric(df[c], errors="coerce").fillna(0).sum()) for c in columnas]
    return pd.DataFrame({"Mes": columnas, "Unidades": totales})


def ventas_por_fecha(df: pd.DataFrame, fecha: str | None, unidades: str | None,
                     granularidad: str = "Mensual") -> pd.DataFrame | None:
    """Agrega una tabla transaccional de ventas por día, mes o año."""
    if not fecha or fecha not in df.columns or not unidades or unidades not in df.columns:
        return None
    fechas = pd.to_datetime(df[fecha], errors="coerce", format="ISO8601")
    europeas = pd.to_datetime(df[fecha], errors="coerce", dayfirst=True, format="mixed")
    fechas = fechas.fillna(europeas)
    fechas = fechas.fillna(
        pd.to_datetime(df[fecha], errors="coerce", dayfirst=False, format="mixed")
    )
    cantidades = pd.to_numeric(df[unidades], errors="coerce")
    datos = pd.DataFrame({"Fecha": fechas, "Unidades": cantidades}).dropna(subset=["Fecha", "Unidades"])
    if datos.empty:
        return datos
    frecuencias = {"Diaria": "D", "Mensual": "M", "Anual": "Y"}
    frecuencia = frecuencias.get(granularidad, "M")
    datos["Fecha"] = datos["Fecha"].dt.to_period(frecuencia).dt.start_time
    return datos.groupby("Fecha", as_index=False, sort=True)["Unidades"].sum()


def valor_por_grupo(
    df: pd.DataFrame,
    m: dict,
    n: int = 8,
    incluir_transito: bool | None = None,
) -> pd.DataFrame | None:
    grupo, stock, costo = m.get("grupo"), stock_efectivo(df, m, incluir_transito), num(df, m.get("costo"))
    if not grupo or grupo not in df.columns or stock is None or costo is None:
        return None
    d = pd.DataFrame({"Grupo": df[grupo].astype(str), "Valor": stock.fillna(0) * costo.fillna(0)})
    return d.groupby("Grupo", as_index=False)["Valor"].sum().nlargest(n, "Valor")


def lead_por_proveedor(df: pd.DataFrame, m: dict, n: int = 8) -> pd.DataFrame | None:
    prov, lead = m.get("proveedor"), num(df, m.get("leadtime"))
    if not prov or prov not in df.columns or lead is None:
        return None
    d = pd.DataFrame({"Proveedor": df[prov].astype(str), "Días": lead})
    return d.groupby("Proveedor", as_index=False)["Días"].mean().nlargest(n, "Días")


def familias_similares(df: pd.DataFrame, m: dict, n: int = 10) -> pd.DataFrame | None:
    """Agrupa por 'código similar': cuántos SKUs lo comparten y su stock/sugerido total."""
    col = m.get("similar")
    if not col or col not in df.columns:
        return None
    d = pd.DataFrame({"Código similar": df[col].astype(str)})
    d["SKUs"] = 1
    stock, sug = stock_efectivo(df, m), num(df, m.get("sugerido"))
    if stock is not None:
        d["Stock total"] = stock.fillna(0)
    if sug is not None:
        d["Sugerido"] = sug.fillna(0)
    out = d.groupby("Código similar", as_index=False).sum(numeric_only=True)
    orden = ["SKUs"] + (["Sugerido"] if "Sugerido" in out.columns else [])
    return out.sort_values(orden, ascending=False).head(n).reset_index(drop=True)


def atencion(
    df: pd.DataFrame,
    m: dict,
    estado: pd.Series | None,
    n: int = 15,
    incluir_transito: bool | None = None,
) -> pd.DataFrame | None:
    """SKUs en rotura o bajo mínimo, con rotura primero y mayor sugerido primero."""
    if estado is None:
        return None
    sel = estado.isin(["Rotura", "Bajo mínimo"])
    if not sel.any():
        return df.head(0)
    cols = list(dict.fromkeys(m[r] for r in COLUMNAS_ATENCION if m.get(r) in df.columns))
    out = df.loc[sel, cols].copy()
    orden = estado[sel].map({"Rotura": 0, "Bajo mínimo": 1})
    keys = pd.DataFrame({"o": orden})
    ascendente = [True]
    sug = num(df, m.get("sugerido"))
    if sug is not None:
        keys["s"] = sug[sel]
        ascendente.append(False)
    mx, st_ = num(df, m.get("maximo")), stock_efectivo(df, m, incluir_transito)
    nivel = None
    if mx is not None and st_ is not None:
        nivel = (st_ / mx).replace([np.inf, -np.inf], np.nan).fillna(0).clip(0, 1).mul(100).round().astype(int)[sel]
    out.insert(0, "Estado de stock", estado[sel].map({"Rotura": "🔴 Rotura", "Bajo mínimo": "🟠 Bajo mínimo"}))
    if nivel is not None:
        out["Nivel vs máx."] = nivel
    idx = keys.sort_values(list(keys.columns), ascending=ascendente).index
    return out.loc[idx].head(n).reset_index(drop=True)


def articulos_rotura(df: pd.DataFrame, m: dict, estado: pd.Series | None = None) -> pd.DataFrame | None:
    """Artículos en rotura (stock <= 0 o vacío), con las columnas que pide la alerta.

    Usa exactamente la misma regla que ``estado_stock`` para que el contador de la alerta
    coincida con el indicador «En rotura» del Dashboard. Devuelve ``None`` si no hay columna
    de stock asignada. Columnas de salida (solo las que estén asignadas):
    Código, Descripción, Stock actual, Mínimo, Máximo, Sugerido de compra.
    """
    if estado is None:
        estado = estado_stock(df, m)
    if estado is None:
        return None
    sel = estado == "Rotura"
    etiquetas = (("codigo", "Código"), ("descripcion", "Descripción"), ("stock", "Stock actual"),
                 ("minimo", "Mínimo"), ("maximo", "Máximo"), ("sugerido", "Sugerido de compra"))
    out = pd.DataFrame(index=df.index[sel])
    if not m.get("codigo") or m["codigo"] not in df.columns:
        out["Código"] = [f"Fila {i + 1}" for i in range(len(out))]  # sin código asignado: se identifica por fila
    usadas: set[str] = set()
    for rol, etiqueta in etiquetas:
        col = m.get(rol)
        if col and col in df.columns and col not in usadas:
            out[etiqueta] = df.loc[sel, col]
            usadas.add(col)
    out = out.reset_index(drop=True)
    if "Sugerido de compra" in out.columns:  # mayor sugerido primero: lo más urgente de comprar
        out = out.sort_values("Sugerido de compra", ascending=False, na_position="last", kind="stable")
    return out.reset_index(drop=True)
