"""Interfaz del pronóstico de ventas integrado en la categoría Ventas."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from core.carga import columnas_pronostico
from core.forecasting import (
    MEDIA_MOVIL_PONDERADA,
    MEDIA_MOVIL_SIMPLE,
    METODOS_FORECAST,
    construir_serie_agrupada,
    construir_serie_producto,
    calcular_pronostico,
    comparar_metodos,
    resumir_tendencia,
)
from ui.estilos import aviso, mostrar_df, tarjeta, titulo_seccion

MAX_OPCIONES_PRODUCTO = 250


@st.cache_data(show_spinner=False, max_entries=256)
def _analisis_cacheado(valores: tuple[float, ...], ventana: int) -> dict:
    """Reutiliza cálculos pequeños por serie en los reruns de Streamlit."""
    serie = pd.Series(valores, dtype="float64")
    comparacion = comparar_metodos(serie, ventana)
    pronosticos = {}
    errores = {}
    for metodo in METODOS_FORECAST:
        try:
            pronosticos[metodo] = calcular_pronostico(
                serie, metodo, horizonte=3, ventana=ventana,
            )
        except Exception as exc:
            errores[metodo] = str(exc)
    return {"comparacion": comparacion, "pronosticos": pronosticos, "errores": errores}


def _catalogo_productos(df: pd.DataFrame, codigo_col: str, descripcion_col: str | None) -> pd.DataFrame:
    codigos = df[codigo_col].astype("string")
    catalogo = pd.DataFrame({"Código": codigos})
    if descripcion_col and descripcion_col in df.columns:
        catalogo["Descripción"] = df[descripcion_col].astype("string").fillna("")
    else:
        catalogo["Descripción"] = ""
    catalogo = catalogo.loc[catalogo["Código"].notna() & catalogo["Código"].str.strip().ne("")]
    return catalogo.drop_duplicates("Código", keep="first").reset_index(drop=True)


def _opcion_producto(codigo: str, descripcion: str) -> str:
    descripcion = str(descripcion).strip()
    return f"{codigo} · {descripcion}" if descripcion else str(codigo)


def _numero(valor, decimales: int = 2) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    return f"{float(valor):,.{decimales}f}"


def _porcentaje(valor) -> str:
    if valor is None or pd.isna(valor):
        return "—"
    return f"{float(valor):+.1f}%"


def _mostrar_grafico(periodos: list[str], reales: list[float], proyectados: list[float]) -> None:
    try:
        import plotly.graph_objects as go
    except ImportError:
        st.warning("Para visualizar Forecasting instala la dependencia `plotly` del archivo requirements.txt.")
        return

    color_texto = "#475569"
    color_grilla = "#E2E8F0"
    color_real = "#4F46E5"
    color_forecast = "#F59E0B"
    figura = go.Figure()
    figura.add_trace(go.Scatter(
        x=periodos[:len(reales)], y=reales, name="Ventas reales",
        mode="lines+markers", line={"color": color_real, "width": 3},
        marker={"size": 7},
        hovertemplate="%{x}<br>Venta real: %{y:,.2f}<extra></extra>",
    ))
    if proyectados:
        futuros = ["Próximo mes", "Mes +2", "Mes +3"][:len(proyectados)]
        figura.add_trace(go.Scatter(
            x=[periodos[len(reales) - 1], *futuros],
            y=[reales[-1], *proyectados], name="Pronóstico · estimación",
            mode="lines+markers", line={"color": color_forecast, "width": 3, "dash": "dash"},
            marker={"size": 8, "symbol": "diamond"},
            hovertemplate="%{x}<br>Pronóstico: %{y:,.2f}<extra></extra>",
        ))
    categorias = [*periodos[:len(reales)], *(["Próximo mes", "Mes +2", "Mes +3"][:len(proyectados)])]
    figura.update_layout(
        height=360,
        margin={"l": 12, "r": 20, "t": 18, "b": 12},
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"color": color_texto, "family": "Inter, Segoe UI, sans-serif"},
        hovermode="x unified",
        legend={"orientation": "h", "y": -0.22, "x": 0},
        xaxis={"title": None, "categoryorder": "array", "categoryarray": categorias,
               "showgrid": False, "tickangle": 0},
        yaxis={"title": "Unidades", "gridcolor": color_grilla, "rangemode": "tozero"},
    )
    st.plotly_chart(figura, use_container_width=True, config={"displaylogo": False})


def _tabla_resultados(periodos: list[str], reales: list[float], proyectados: list[float]) -> pd.DataFrame:
    filas = [
        {"Período": periodo, "Ventas históricas": _numero(valor), "Pronóstico": "—"}
        for periodo, valor in zip(periodos, reales)
    ]
    nombres_futuros = ["Próximo mes", "Mes +2", "Mes +3"]
    filas.extend(
        {"Período": periodo, "Ventas históricas": "—", "Pronóstico": _numero(valor)}
        for periodo, valor in zip(nombres_futuros, proyectados)
    )
    return pd.DataFrame(filas, columns=["Período", "Ventas históricas", "Pronóstico"])


def _tabla_comparacion(analisis: dict) -> pd.DataFrame:
    filas = []
    for resultado in analisis["comparacion"]["resultados"]:
        disponible = resultado["disponible"]
        filas.append({
            "Método": resultado["metodo"],
            "MAE (unid.)": _numero(resultado["mae"]) if disponible else "—",
            "WAPE": _porcentaje(resultado["wape"]) if disponible else "—",
            "Forecast Bias": _porcentaje(resultado["bias"]) if disponible else "—",
            "Validaciones": resultado["validaciones"],
            "Estado": "Evaluado" if disponible else (resultado["motivo"] or "No disponible"),
        })
    return pd.DataFrame(filas)


def _texto_formula(metodo: str, pronostico: dict, serie: pd.Series, ventana: int) -> str:
    if metodo == MEDIA_MOVIL_SIMPLE:
        efectiva = pronostico["ventana_efectiva"]
        return f"Media aritmética de los últimos {efectiva} periodos reales disponibles."
    if metodo == MEDIA_MOVIL_PONDERADA:
        usados = pronostico["periodos_ponderados"]
        periodos = serie.index[-usados:].tolist()
        pesos = pronostico["ponderaciones"]
        detalle = ", ".join(f"{periodo}: {peso:.1%}" for periodo, peso in zip(periodos, pesos))
        return f"Media ponderada de los últimos {usados} periodos (más peso al más reciente): {detalle}."
    alfa = pronostico.get("alpha")
    return (f"Statsmodels estimó α = {alfa:.4f} automáticamente." if alfa is not None
            else "Suavizamiento exponencial simple estimado con Statsmodels.")


def render(df: pd.DataFrame, mapeo: dict, sufijo: str = "") -> None:
    """Renderiza pronósticos por código, familia o marca con la fuente activa del Dashboard."""
    clave = sufijo or "ventas"
    with tarjeta(f"forecasting_{clave}"):
        titulo_seccion(
            "Forecasting de ventas",
            "Pronóstico mensual por código, familia o marca, basado en ventas históricas reales.",
        )

        ultimo = mapeo.get("_ventas_ultimo") or st.session_state.get("map_ventas_ultimo")
        actual = mapeo.get("_ventas_actual") or st.session_state.get("map_ventas_actual")
        try:
            columnas = columnas_pronostico(list(df.columns), ultimo, actual)
        except ValueError as exc:
            aviso(str(exc))
            return
        if not columnas:
            aviso("No se encontraron ventas mensuales M.12…M.1. Asigna los extremos del histórico en el mapeo de Ventas.")
            return

        codigo_col = mapeo.get("codigo")
        descripcion_col = mapeo.get("descripcion")
        nivel = st.radio(
            "Analizar por", ["Código", "Familia", "Marca"], horizontal=True,
            key=f"forecast_nivel_{clave}",
        )
        columna_agrupacion = None
        if nivel == "Código":
            if not codigo_col or codigo_col not in df.columns:
                aviso("Asigna la columna Código en la selección manual o en Configuraciones para elegir un producto.")
                return

            busqueda = st.text_input(
                "Buscar producto por código o descripción", key=f"forecast_busqueda_{clave}",
                placeholder="Escribe parte del código o de la descripción",
            ).strip()
            if not busqueda and len(df) > 1000:
                st.info(f"La fuente tiene {len(df):,} registros. Escribe un código o descripción para buscar.")
                return

            if busqueda:
                coincide_codigo = df[codigo_col].astype("string").str.contains(
                    busqueda, case=False, regex=False, na=False,
                )
                coincide_descripcion = (
                    df[descripcion_col].astype("string").str.contains(
                        busqueda, case=False, regex=False, na=False,
                    )
                    if descripcion_col and descripcion_col in df.columns
                    else pd.Series(False, index=df.index)
                )
                filtro = coincide_codigo | coincide_descripcion
                columnas_catalogo = [codigo_col]
                if descripcion_col and descripcion_col in df.columns:
                    columnas_catalogo.append(descripcion_col)
                catalogo = _catalogo_productos(df.loc[filtro, columnas_catalogo], codigo_col, descripcion_col)
            else:
                catalogo = _catalogo_productos(df, codigo_col, descripcion_col)
            if catalogo.empty:
                st.info("No hay productos que coincidan con esa búsqueda.")
                return

            coincidencias = catalogo.head(MAX_OPCIONES_PRODUCTO)
            opciones = coincidencias["Código"].tolist()
            etiqueta_por_codigo = dict(zip(coincidencias["Código"], coincidencias["Descripción"]))
            clave_producto = f"forecast_producto_{clave}"
            if st.session_state.get(clave_producto) not in opciones:
                st.session_state[clave_producto] = opciones[0]
            seleccionado = st.selectbox(
                "Producto", opciones, key=clave_producto,
                format_func=lambda valor: _opcion_producto(valor, etiqueta_por_codigo.get(valor, "")),
            )
            producto = catalogo.loc[catalogo["Código"].eq(seleccionado)].iloc[0]
            descripcion = str(producto["Descripción"]).strip()
            st.caption(f"Código: {seleccionado}" + (f" · Descripción: {descripcion}" if descripcion else ""))
        else:
            rol = "grupo" if nivel == "Familia" else "marca"
            columna_agrupacion = mapeo.get(rol)
            if not columna_agrupacion or columna_agrupacion not in df.columns:
                aviso(f"Asigna una columna de {nivel.lower()} en el mapeo de la fuente seleccionada.")
                return

            valores_grupo = df[columna_agrupacion].astype("string").str.strip()
            catalogo = sorted(
                valores_grupo.loc[valores_grupo.notna() & valores_grupo.ne("")].unique().tolist(),
                key=lambda valor: str(valor).casefold(),
            )
            busqueda = st.text_input(
                f"Buscar {nivel.lower()}", key=f"forecast_busqueda_{nivel.lower()}_{clave}",
                placeholder=f"Escribe parte del nombre de {nivel.lower()}",
            ).strip()
            if busqueda:
                catalogo = [valor for valor in catalogo if busqueda.casefold() in str(valor).casefold()]
            elif len(catalogo) > MAX_OPCIONES_PRODUCTO:
                st.info(f"Hay {len(catalogo):,} opciones. Escribe para filtrar la lista.")
                return
            opciones = catalogo[:MAX_OPCIONES_PRODUCTO]
            if not opciones:
                st.info(f"No se encontraron opciones para {nivel.lower()} con esa búsqueda.")
                return
            clave_grupo = f"forecast_{nivel.lower()}_{clave}"
            if st.session_state.get(clave_grupo) not in opciones:
                st.session_state[clave_grupo] = opciones[0]
            seleccionado = st.selectbox(nivel, opciones, key=clave_grupo)
            mascara = valores_grupo.eq(seleccionado).fillna(False)
            cantidad_productos = (
                df.loc[mascara, codigo_col].nunique()
                if codigo_col and codigo_col in df.columns else int(mascara.sum())
            )
            st.caption(f"{nivel}: {seleccionado} · Productos incluidos: {cantidad_productos:,}")

        columnas_control = st.columns([1.25, 1, 1])
        metodo = columnas_control[0].selectbox(
            "Método de pronóstico", METODOS_FORECAST, key=f"forecast_metodo_{clave}",
        )
        ventana = columnas_control[1].selectbox(
            "Ventana media móvil (meses)", [3, 6, 12], index=2, key=f"forecast_ventana_{clave}",
            help="Si hay menos periodos disponibles, la media móvil reduce la ventana automáticamente.",
        )
        horizontes = {"30 días · aprox. 1 mes": 1, "60 días · aprox. 2 meses": 2,
                      "90 días · aprox. 3 meses": 3}
        etiqueta_horizonte = columnas_control[2].selectbox(
            "Horizonte de predicción", list(horizontes), key=f"forecast_horizonte_{clave}",
        )
        horizonte = horizontes[etiqueta_horizonte]

        try:
            if nivel == "Código":
                serie = construir_serie_producto(df, codigo_col, seleccionado, columnas)
            else:
                serie = construir_serie_agrupada(df, columna_agrupacion, seleccionado, columnas)
        except (ValueError, KeyError, TypeError) as exc:
            aviso(f"No se puede calcular el pronóstico para esta selección: {exc}")
            return

        analisis = _analisis_cacheado(tuple(float(valor) for valor in serie), int(ventana))
        pronostico = analisis["pronosticos"].get(metodo)
        if pronostico is None:
            st.warning(analisis["errores"].get(metodo, "No fue posible calcular este método."))
            valores_proyectados = []
        else:
            valores_proyectados = pronostico["predicciones"][:horizonte]
            st.caption(_texto_formula(metodo, pronostico, serie, ventana))

        valores_reales = [float(valor) for valor in serie.tolist()]
        st.caption("El histórico mensual se ordena de M.12 (más antiguo) a M.1 (más reciente). La ventana elegida se aplica a las medias móviles simple y ponderada.")

        evaluaciones = analisis["comparacion"]["resultados"]
        evaluacion_seleccionada = next(item for item in evaluaciones if item["metodo"] == metodo)
        tendencia = resumir_tendencia(serie)
        promedio = float(serie.mean())
        siguiente = pronostico["predicciones"][0] if pronostico else None
        variacion = (
            (siguiente - promedio) / promedio * 100
            if siguiente is not None and abs(promedio) > 1e-12 else None
        )
        metricas = [
            ("Ventas acumuladas · últimos 12 meses", _numero(serie.sum() if len(serie) == 12 else None),
             "Suma de 12 meses completos de ventas, incluidos los meses con venta cero."),
            ("Promedio mensual", _numero(promedio), "Promedio de los periodos históricos disponibles."),
            ("Mayor venta mensual", _numero(serie.max()), "Mayor valor real de un periodo histórico."),
            ("Menor venta mensual", _numero(serie.min()), "Menor valor real de un periodo histórico."),
            ("Pronóstico · próximo mes", _numero(siguiente), "Estimación del siguiente periodo mensual."),
            ("Demanda proyectada · 60 días", _numero(sum(pronostico["predicciones"][:2]) if pronostico else None),
             "Suma estimada de los próximos 2 periodos mensuales."),
            ("Demanda proyectada · 90 días", _numero(sum(pronostico["predicciones"][:3]) if pronostico else None),
             "Suma estimada de los próximos 3 periodos mensuales."),
            ("Variación vs. promedio histórico", _porcentaje(variacion),
             "(Pronóstico del próximo mes / promedio mensual − 1) × 100."),
            ("Variación M.1 vs. M.2", _porcentaje(tendencia["variacion_ultimo_periodo"]),
             "Cambio porcentual del período más reciente frente al anterior; no se calcula si el anterior es cero."),
            ("Tendencia general", tendencia["direccion"],
             f"Dirección neta entre el primer período histórico y el último ({_porcentaje(tendencia['variacion_total'])})."),
            ("MAE · validación temporal", _numero(evaluacion_seleccionada["mae"])
             if evaluacion_seleccionada["disponible"] else "—",
             "Error absoluto medio de pronósticos hechos solo con periodos anteriores."),
            ("WAPE · validación temporal", _porcentaje(evaluacion_seleccionada["wape"])
             if evaluacion_seleccionada["disponible"] else "—",
             "Σ|pronóstico − real| / Σ|real| × 100; no se usa MAPE."),
            ("Forecast Bias · validación temporal", _porcentaje(evaluacion_seleccionada["bias"])
             if evaluacion_seleccionada["disponible"] else "—",
             "Σ(pronóstico − real) / Σ(real) × 100; positivo indica sobrepronóstico."),
        ]
        for inicio in range(0, len(metricas), 4):
            celdas = st.columns(min(4, len(metricas) - inicio))
            for celda, (etiqueta, valor, ayuda) in zip(celdas, metricas[inicio:inicio + 4]):
                celda.metric(etiqueta, valor, help=ayuda)

        _mostrar_grafico(columnas, valores_reales, valores_proyectados)
        tabla = _tabla_resultados(columnas, valores_reales, valores_proyectados)
        mostrar_df(tabla, hide_index=True, height=min(36 * (len(tabla) + 1) + 3, 560))
        if not evaluacion_seleccionada["disponible"]:
            st.caption(evaluacion_seleccionada["motivo"] or "No se muestran métricas de precisión por falta de validaciones suficientes.")

        titulo_seccion("Comparación de métodos", "Validación temporal de un paso: cada predicción usa únicamente periodos anteriores.")
        mostrar_df(_tabla_comparacion(analisis), hide_index=True, height=180)
        mejor = analisis["comparacion"]["mejor_metodo"]
        if mejor:
            st.success(f"Menor MAE en la validación histórica: {mejor}. No se cambia automáticamente el método seleccionado.")
        else:
            st.info("No se determina un método ganador: se requiere una evaluación válida para los tres métodos.")
