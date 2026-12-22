"""Pestaña En vivo: monitoreo incremental de ventas y alertas."""
from __future__ import annotations

import streamlit as st
import pandas as pd

from core.en_vivo import analizar_ventas, detectar_zona_compra, sugerir_campos_venta
from core.carga import leer_archivo, listar_hojas
from core.medicion_lectura import formatear_metricas
from ui.estilos import tarjeta, titulo_seccion, espacio, fila_kpis, estado_vacio, mostrar_df
from ui.lectura_cache import (
    consultar_pagina_cacheada,
    invalidar_cache_lectura,
    listar_esquemas_cacheados,
    listar_tablas_cacheadas,
)


def _identidad_fuente() -> tuple:
    tipo = st.session_state.get("live_tipo_fuente", "Base de datos")
    if tipo == "Base de datos":
        return (tipo, st.session_state.get("live_motor"), st.session_state.get("live_esquema"),
                st.session_state.get("live_tabla"))
    if tipo == "Excel / CSV":
        archivo = st.session_state.get("live_uploader")
        return (tipo, getattr(archivo, "name", None))
    return (tipo, st.session_state.get("archivo_nombre"))


def _preparar_mapeo(df: pd.DataFrame) -> None:
    identidad = (_identidad_fuente(), tuple(map(str, df.columns)))
    if st.session_state.get("live_mapeo_fuente") != identidad:
        fecha, articulo, cantidad = sugerir_campos_venta(df)
        st.session_state["live_col_fecha"] = fecha
        st.session_state["live_col_articulo"] = articulo
        st.session_state["live_col_cantidad"] = cantidad
        st.session_state["live_mapeo_fuente"] = identidad
    st.session_state["live_orden_fuente"] = _identidad_fuente()


def _obtener_fuente() -> pd.DataFrame | None:
    tipo = st.session_state.get("live_tipo_fuente", "Base de datos")
    if tipo == "Excel / CSV":
        return st.session_state.get("live_df")
    if tipo == "Datos cargados / integración":
        st.session_state.pop("live_lectura_metricas", None)
        return st.session_state.get("df")
    motor = st.session_state.get("live_motor")
    tabla = st.session_state.get("live_tabla")
    if not motor or not tabla:
        return None
    engine = st.session_state.get("bd_engines", {}).get(motor)
    if engine is None:
        return None
    identidad = _identidad_fuente()
    ordenar = (st.session_state.get("live_col_fecha")
               if st.session_state.get("live_orden_fuente") == identidad else None)
    df, metricas = consultar_pagina_cacheada(
        engine, tabla, esquema=st.session_state.get("live_esquema") or None,
        pagina=1, tamano=5000, ordenar=ordenar, descendente=True, motor=motor,
    )
    metricas["fuente"] = f"{motor} · {tabla}"
    st.session_state["live_lectura_metricas"] = metricas
    return df


def _alerta_arex(resultado: dict) -> str:
    """Pide a Gemini una interpretación cuando aparece una firma de pico nueva."""
    picos = resultado["picos"].head(15)
    if picos.empty:
        return ""
    from core.arex import obtener_api_key, MODELO_DEFAULT
    key = obtener_api_key()
    if not key:
        return "Arex detectó un pico de ventas. Configura Gemini en Configuraciones para obtener una interpretación automática."
    try:
        from google import genai
        client = genai.Client(api_key=key)
        try:
            contexto = picos[["fecha", "articulo", "cantidad", "media", "limite_pico", "desviacion_pct"]].to_csv(index=False)
            response = client.models.generate_content(
                model=MODELO_DEFAULT,
                contents=("Eres Arex, monitor comercial. Analiza estos picos de ventas detectados estadísticamente. "
                          "En español, resume qué artículos requieren atención, explica por qué son inusuales y "
                          "propón verificaciones. No inventes causas ni recomiendes comprar automáticamente.\n\n"
                          + contexto),
                config={"max_output_tokens": 700},
            )
            return (response.text or "").strip() or "Arex detectó picos, pero no generó una interpretación."
        finally:
            client.close()
    except Exception as exc:
        return f"Arex detectó un pico; no pudo completar el análisis IA: {str(exc)[:220]}"


def _configurar_fuente() -> None:
    with tarjeta("live_fuentes"):
        titulo_seccion("Fuentes de ventas", "Selecciona una base conectada o incorpora un Excel/CSV de movimientos.")
        st.radio("Origen", ["Base de datos", "Excel / CSV", "Datos cargados / integración"], horizontal=True,
                 key="live_tipo_fuente")
        if st.session_state["live_tipo_fuente"] == "Base de datos":
            engines = st.session_state.get("bd_engines", {})
            if not engines:
                st.info("No hay bases conectadas. Configura una conexión desde Configuraciones.")
                return
            motores = list(engines)
            st.selectbox("Conexión", motores, key="live_motor")
            motor = st.session_state["live_motor"]
            engine = engines[motor]
            try:
                esquemas = listar_esquemas_cacheados(engine, motor)
                esquema = st.selectbox("Esquema", [""] + esquemas, key="live_esquema")
                tablas = listar_tablas_cacheadas(engine, esquema or None, motor)
                if tablas:
                    st.selectbox("Tabla o vista de ventas", tablas, key="live_tabla")
                else:
                    st.warning("No se encontraron tablas o vistas en este esquema.")
            except Exception as exc:
                st.toast(f"No se pudieron leer los metadatos: {str(exc)[:300]}", icon="⚠️")
        elif st.session_state["live_tipo_fuente"] == "Excel / CSV":
            archivo = st.file_uploader("Archivo de ventas", type=["xlsx", "xlsm", "csv"],
                                       key="live_uploader")
            if archivo is not None:
                try:
                    file_id = getattr(archivo, "file_id", None)
                    identidad_archivo = file_id or (archivo.name, getattr(archivo, "size", None), id(archivo))
                    if st.session_state.get("live_archivo_identidad") != identidad_archivo:
                        contenido = archivo.getvalue()
                        hojas = listar_hojas(contenido, archivo.name)
                        st.session_state["live_archivo_identidad"] = identidad_archivo
                        st.session_state["live_archivo_bytes"] = contenido
                        st.session_state["live_archivo_hojas"] = hojas
                        st.session_state.pop("live_df_firma", None)
                    hojas = st.session_state.get("live_archivo_hojas", [])
                    hoja = st.selectbox("Hoja", hojas, key="live_hoja") if hojas else None
                    firma_df = (identidad_archivo, hoja)
                    if st.session_state.get("live_df_firma") != firma_df:
                        metricas = {}
                        df = leer_archivo(
                            st.session_state["live_archivo_bytes"], archivo.name, hoja, metricas=metricas,
                        )
                        st.session_state["live_df"] = df
                        metricas["fuente"] = archivo.name
                        st.session_state["live_lectura_metricas"] = metricas
                        st.session_state["live_df_firma"] = firma_df
                    df = st.session_state.get("live_df")
                    st.caption(f"Archivo listo: {len(df):,} filas × {len(df.columns)} columnas.")
                except Exception as exc:
                    st.toast(f"No se pudo leer el archivo: {str(exc)[:300]}", icon="⚠️")
        else:
            df = st.session_state.get("df")
            if df is None:
                st.info("Primero carga una integración desde Tablas relacionadas o un conjunto de datos desde Datos lineal.")
            else:
                st.caption(f"Se utilizará el conjunto activo: {st.session_state.get('archivo_nombre') or 'Datos cargados'} · {len(df):,} filas.")


def _panel(resultado: dict, fuente: str) -> None:
    r = resultado["resumen"]
    fila_kpis([
        {"titulo": "Unidades vendidas", "valor": f"{r['unidades']:,.0f}", "detalle": f"Últimos datos hasta {r['ultima_venta']}", "icono": "📦", "tono": "indigo"},
        {"titulo": "Artículos", "valor": f"{r['articulos']:,}", "detalle": "Con ventas registradas", "icono": "🧩", "tono": "cielo"},
        {"titulo": "Picos detectados", "valor": f"{r['picos']:,}", "detalle": "Anomalías estadísticas", "icono": "⚠️", "tono": "rojo"},
        {"titulo": "Baja rotación", "valor": f"{r['baja_rotacion']:,}", "detalle": "Actividad reducida", "icono": "🐢", "tono": "ambar"},
    ])
    espacio(12)
    tabs = st.tabs(["Tendencias", "Baja rotación", "Picos de ventas", "Zona de compra"])
    with tabs[0], tarjeta("live_tendencias"):
        titulo_seccion("Tendencias de venta", "Comparación del periodo reciente frente al periodo anterior.")
        serie = resultado["datos"].copy()
        serie["fecha"] = serie["fecha"].dt.floor("D")
        serie_diaria = serie.groupby("fecha")["cantidad"].sum().sort_index()
        st.line_chart(serie_diaria, y_label="Unidades vendidas", x_label="Fecha")
        mostrar_df(resultado["tendencias"].head(100), hide_index=True, use_container_width=True)
    with tabs[1], tarjeta("live_baja"):
        titulo_seccion("Artículos de baja rotación", "Artículos con menor frecuencia de movimientos dentro del periodo observado.")
        mostrar_df(resultado["baja_rotacion"].head(100), hide_index=True, use_container_width=True)
    with tabs[2], tarjeta("live_picos"):
        titulo_seccion("Picos y anomalías", "Señales estadísticas; requieren validación comercial antes de tomar decisiones.")
        if resultado["picos"].empty:
            st.success("No se detectaron picos con los umbrales actuales.")
        else:
            mostrar_df(resultado["picos"].head(100), hide_index=True, use_container_width=True)
    with tabs[3], tarjeta("live_compra"):
        titulo_seccion("Zona de compra", "Demanda observada frente a cobertura objetivo. El sugerido solo se calcula si se vincula una fuente de inventario.")
        cobertura = st.slider("Días de cobertura objetivo", 7, 120, 30, key="live_cobertura")
        inventario = st.session_state.get("df")
        mapeo = {}
        try:
            from core.estado import obtener_mapeo
            mapeo = obtener_mapeo()
        except Exception:
            pass
        cod_stock, col_stock = mapeo.get("codigo"), mapeo.get("stock")
        if inventario is not None and cod_stock in inventario.columns and col_stock in inventario.columns:
            zona = detectar_zona_compra(resultado["datos"], inventario, cod_stock, col_stock, cobertura)
            st.caption("Se vinculó el inventario activo de Datos lineal mediante el código de artículo. El sugerido es una estimación de cobertura, no una orden de compra.")
        else:
            zona = detectar_zona_compra(resultado["datos"], dias_cobertura=cobertura)
            st.caption("Sin inventario vinculado, se muestra demanda objetivo. Carga inventario en Datos lineal y asigna Código y Stock en Configuraciones para calcular una brecha estimada.")
        mostrar_df(zona.head(100), hide_index=True, use_container_width=True)

    firma = resultado["firma"]
    vistas = st.session_state.setdefault("live_firmas_vistas", [])
    if resultado["resumen"]["picos"] and firma not in vistas:
        mensaje = _alerta_arex(resultado)
        st.session_state.setdefault("live_alertas", []).insert(0, {
            "fecha": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
            "fuente": fuente, "tipo": "Pico de ventas", "detalle": mensaje,
        })
        st.session_state["live_firmas_vistas"] = (vistas + [firma])[-100:]
    with tarjeta("live_alertas"):
        titulo_seccion("Centro de alertas de Arex", "Avisos generados al detectar nuevas señales; la IA interpreta, pero no modifica datos ni ejecuta compras.")
        alertas = st.session_state.get("live_alertas", [])
        if not alertas:
            estado_vacio("🛡️", "Sin alertas nuevas", "Arex vigila las señales calculadas para esta fuente.")
        else:
            for alerta in alertas[:20]:
                st.warning(f"**{alerta['tipo']} · {alerta['fecha']}**\n\n{alerta['detalle']}")
    st.caption(f"Fuente: {fuente} · Registros analizados: {r['filas_ventas']:,} · Actualizado: {pd.Timestamp.now().strftime('%H:%M:%S')}")


def _sondeo_sql_activo() -> bool:
    state = st.session_state
    return bool(state.get("_app_tab_en_vivo_abierta", True)
                and state.get("live_tipo_fuente", "Base de datos") == "Base de datos"
                and state.get("live_tabla") and state.get("live_motor")
                and state.get("bd_engines", {}).get(state["live_motor"]) is not None)


def render() -> None:
    if _sondeo_sql_activo():
        _render_periodico()
    else:
        _render_contenido()


@st.fragment(run_every="30s")
def _render_periodico() -> None:
    if not _sondeo_sql_activo():
        st.rerun()
        return
    _render_contenido()


def _render_contenido() -> None:
    if not st.session_state.get("_app_tab_en_vivo_abierta", True):
        return
    st.markdown('<div class="live-header"><div><span class="live-dot"></span> AREX · MONITOREO COMERCIAL</div><span class="live-badge">EN VIVO</span></div>', unsafe_allow_html=True)
    st.caption("Seguimiento de ventas, detección de anomalías y señales de abastecimiento. Las fuentes SQL se consultan automáticamente cada 30 segundos mientras la sesión permanezca abierta.")
    _configurar_fuente()
    if st.session_state.get("live_tipo_fuente", "Base de datos") == "Base de datos":
        if st.button("Actualizar datos SQL ahora", key="live_actualizar_sql"):
            invalidar_cache_lectura()
    df = _obtener_fuente()
    if df is None or df.empty:
        estado_vacio("📡", "Esperando una fuente de ventas", "Conecta una base de datos o carga un Excel/CSV para iniciar el monitoreo.")
        return

    st.caption(f"Datos recibidos: {len(df):,} filas · {len(df.columns)} columnas.")
    metricas = st.session_state.get("live_lectura_metricas")
    if metricas:
        st.caption("Medición de lectura: " + formatear_metricas(metricas))
    _preparar_mapeo(df)
    with tarjeta("live_mapeo"):
        titulo_seccion("Identificación de campos", "Indica qué columnas representan cada dato de la venta.")
        cols = list(df.columns)
        a, b, c = st.columns(3)
        fecha = a.selectbox("Fecha de venta", cols, index=cols.index(st.session_state["live_col_fecha"]), key="live_col_fecha")
        articulo = b.selectbox("Código o artículo", cols, index=cols.index(st.session_state["live_col_articulo"]), key="live_col_articulo")
        cantidad = c.selectbox("Cantidad vendida", cols, index=cols.index(st.session_state["live_col_cantidad"]), key="live_col_cantidad")
        umbral = st.slider("Sensibilidad para detectar picos", 1.0, 4.0, 2.0, 0.25, key="live_umbral")
        ventana = st.select_slider("Periodo de comparación (días)", options=[7, 14, 30, 60, 90], value=30, key="live_ventana")
    try:
        resultado = analizar_ventas(df, fecha, articulo, cantidad, umbral, ventana)
        _panel(resultado, st.session_state.get("live_tabla") or getattr(st.session_state.get("live_uploader"), "name", "Excel / CSV"))
    except Exception as exc:
        st.warning(f"No se pudo analizar esta fuente: {str(exc)[:400]}", icon="⚠️")
