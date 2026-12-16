"""Vista Proyectado: cálculo reproducible de necesidades de compra."""
from __future__ import annotations

import time

import streamlit as st
import pandas as pd
import numpy as np

from core.carga import EXTENSIONES, leer_archivo, detectar_mapeo, exportar_excel
from core.actualizacion_sql import fuente_tabla_sql, leer_fuente_sql
from core.proyectado import calcular_proyectado
from core.estado import SIN_ASIGNAR, guardar_estado_persistente, obtener_mapeo
from core.edicion_datos import CLAVE_FUENTE_EDITADA, obtener_fuente_publicada
from core.parametros import normalizar_booleano, normalizar_nivel_servicio, normalizar_porcentaje
from core.medicion_lectura import formatear_metricas, medir_dataframe, recomendar_csv
from ui.estilos import tarjeta, titulo_seccion, fila_kpis, estado_vacio, mostrar_df, espacio, rerun_fragmento
from ui.lectura_cache import invalidar_cache_lectura, listar_esquemas_cacheados, listar_tablas_cacheadas


def _cargar_archivo():
    archivo = st.session_state.get("proy_archivo")
    if archivo is None:
        return
    try:
        metricas = {}
        with st.spinner("Leyendo el archivo para Proyectado..."):
            contenido = archivo.getvalue()
            df = leer_archivo(contenido, archivo.name, metricas=metricas)
        metricas["tamano_archivo_bytes"] = len(contenido)
        st.session_state["proy_df"] = df
        st.session_state["proy_nombre"] = archivo.name
        st.session_state["proy_mapeo"] = detectar_mapeo(list(df.columns))
        metricas["fuente"] = archivo.name
        st.session_state["proy_archivo_metricas"] = metricas
        st.session_state["proy_error"] = None
    except Exception as exc:
        st.session_state["proy_error"] = str(exc)


def _fuente() -> pd.DataFrame | None:
    tipo = st.session_state.get("proy_origen", "Datos cargados")
    if tipo == "Datos cargados":
        st.session_state.pop("proy_sql_refresh", None)
        st.session_state.pop("proy_sql_metricas", None)
        return st.session_state.get("df")
    if tipo == "Excel / CSV independiente":
        st.session_state.pop("proy_sql_refresh", None)
        st.session_state.pop("proy_sql_metricas", None)
        return st.session_state.get("proy_df")
    if tipo == CLAVE_FUENTE_EDITADA:
        st.session_state.pop("proy_sql_refresh", None)
        st.session_state.pop("proy_sql_metricas", None)
        return obtener_fuente_publicada(
            st.session_state,
            st.session_state.get("_auth_usuario_id"),
            st.session_state.get("_auth_empresa_id"),
        )
    motor = st.session_state.get("proy_motor")
    tabla = st.session_state.get("proy_tabla")
    if not motor or not tabla:
        return None
    engine = st.session_state.get("bd_engines", {}).get(motor)
    if engine is None:
        return None
    limite = int(st.session_state.get("proy_limite_filas", 100000))
    especificacion = fuente_tabla_sql(
        motor, tabla, st.session_state.get("proy_esquema") or None,
        pagina=1, tamano=limite,
    )
    df = st.session_state.get("proy_datos_fuente")
    if st.session_state.get("proy_sql_refresh") != especificacion or not isinstance(df, pd.DataFrame):
        inicio = time.perf_counter()
        with st.spinner("Leyendo datos de la base de datos..."):
            df = leer_fuente_sql(engine, especificacion)
        metricas = medir_dataframe(df)
        metricas["consulta_s"] = time.perf_counter() - inicio
        metricas["total_s"] = metricas["consulta_s"]
        metricas["fuente"] = _nombre_fuente_proyectado()
        st.session_state["proy_sql_refresh"] = especificacion
        st.session_state["proy_datos_fuente"] = df
        st.session_state["proy_sql_metricas"] = metricas
        st.session_state.pop("proy_sql_refresh_error", None)
    return df


def _mapeo(df):
    roles = {
        "codigo": "Código", "descripcion": "Descripción", "stock": "Stock actual",
        "similar": "Código similar (grupo de equivalencia)",
        "transito": "Tránsito", "compra": "Compras abiertas / ordenadas (informativo)",
        "pendiente_despacho": "Pendiente de despacho", "min_pedido_proveedor": "Mínimo por proveedor",
        "multiplo_proveedor": "Múltiplo del proveedor", "minimo": "Stock mínimo",
        "maximo": "Stock máximo", "leadtime": "Lead time (días)",
        "venta_prom": "Venta promedio mensual", "prediccion": "Predicción mensual",
        "costo": "Costo unitario", "precio_venta": "Precio de venta",
        "abc_sistema": "Categoría ABC del sistema",
        "marca": "Marca", "numero_interno": "Número interno",
        "fecha_llegada": "Fecha prev. de llegada", "descripcion_en": "Descripción en inglés",
    }
    origen = st.session_state.get("proy_origen", "Datos cargados")
    mapeo_config = obtener_mapeo() if origen == "Datos cargados" else {}
    firma = (
        tuple(map(str, df.columns)),
        origen,
        st.session_state.get("proy_nombre"),
        st.session_state.get("proy_motor"),
        st.session_state.get("proy_esquema"),
        st.session_state.get("proy_tabla"),
        tuple(sorted(mapeo_config.items())),
    )
    if st.session_state.get("proy_mapeo_firma") != firma:
        m = detectar_mapeo(list(df.columns))
        for rol, columna in mapeo_config.items():
            if columna in df.columns:
                m[rol] = columna
        st.session_state["proy_mapeo"] = m
        st.session_state["proy_mapeo_firma"] = firma
        for rol in roles:
            st.session_state[f"proy_map_{rol}"] = m.get(rol) or SIN_ASIGNAR
    m = st.session_state.setdefault("proy_mapeo", detectar_mapeo(list(df.columns)))
    cols = [SIN_ASIGNAR] + list(df.columns)
    with st.expander("Asignación de columnas para el cálculo", expanded=False):
        for i, (rol, etiqueta) in enumerate(roles.items()):
            valor = m.get(rol)
            actual = valor if valor in df.columns else SIN_ASIGNAR
            widget_key = f"proy_map_{rol}"
            if st.session_state.get(widget_key) not in cols:
                st.session_state[widget_key] = actual
            seleccion = st.selectbox(etiqueta, cols, key=widget_key)
            m[rol] = None if seleccion == SIN_ASIGNAR else seleccion
        st.session_state["proy_mapeo"] = m
        ventas = [c for c in df.columns if c.lower().replace(" ", "_").startswith("venta_m-") or c.lower().replace(" ", "_").startswith("venta_m_")]
        if ventas:
            st.caption(f"Se detectaron {len(ventas)} columnas de ventas mensuales automáticamente.")


def recalcular_proyectado_actual() -> None:
    """Aplica inmediatamente los parámetros nuevos al último conjunto proyectado."""
    _limpiar_sobrescritura_arex()
    df = st.session_state.get("proy_datos_fuente")
    mapeo = st.session_state.get("proy_mapeo")
    if isinstance(df, pd.DataFrame) and not df.empty and isinstance(mapeo, dict):
        try:
            cfg = _config_calculo()
            resultado = calcular_proyectado(df, mapeo, cfg)
            st.session_state["proy_resultado_base"] = resultado
            st.session_state["proy_resultado_firma"] = _firma_calculo(df, mapeo, cfg)
            st.session_state["proy_resultado_firma_df"] = df
            st.session_state["proy_resultado"] = resultado
            st.session_state["proy_resultado_mapeo"] = dict(mapeo)
            st.session_state["proy_resultado_fuente"] = _nombre_fuente_proyectado()
        except Exception:
            st.session_state.pop("proy_resultado", None)
            st.session_state.pop("proy_resultado_base", None)
            st.session_state.pop("proy_resultado_firma", None)
            st.session_state.pop("proy_resultado_firma_df", None)
            st.session_state.pop("proy_resultado_mapeo", None)
            st.session_state.pop("proy_resultado_fuente", None)
    guardar_estado_persistente()


def _limpiar_sobrescritura_arex() -> None:
    for clave in (
        "proy_arex_resultado", "proy_arex_base_resultado", "proy_arex_fuente",
        "proy_arex_mapeo", "proy_arex_base_firma",
    ):
        st.session_state.pop(clave, None)


@st.dialog("Parámetros de análisis", width="large", on_dismiss="rerun")
def _dialogo_parametros() -> None:
    titulo_seccion("Parámetros de análisis", "Los cambios recalculan el sugerido y actualizan los indicadores del Dashboard.")
    st.session_state["cfg_seg"] = normalizar_porcentaje(
        st.session_state.get("cfg_seg"), predeterminado=20
    )
    st.session_state["cfg_servicio"] = normalizar_nivel_servicio(
        st.session_state.get("cfg_servicio")
    )
    st.session_state["cfg_agrupar_codigos"] = normalizar_booleano(
        st.session_state.get("cfg_agrupar_codigos"), predeterminado=True
    )
    st.session_state["cfg_consolidar_equivalentes"] = normalizar_booleano(
        st.session_state.get("cfg_consolidar_equivalentes"), predeterminado=False
    )
    st.session_state["cfg_efectividad"] = normalizar_booleano(
        st.session_state.get("cfg_efectividad"), predeterminado=True
    )
    st.session_state["cfg_pendiente"] = normalizar_booleano(
        st.session_state.get("cfg_pendiente"), predeterminado=True
    )
    st.session_state["cfg_transito_stock"] = normalizar_booleano(
        st.session_state.get("cfg_transito_stock"), predeterminado=False
    )
    st.session_state["cfg_abc"] = normalizar_booleano(
        st.session_state.get("cfg_abc"), predeterminado=True
    )
    a, b = st.columns(2)
    a.number_input("Lead Time (días)", min_value=0, max_value=365, value=7, key="cfg_leadtime",
                   on_change=recalcular_proyectado_actual,
                   help="Valor predeterminado usado cuando el artículo no tiene un lead time mapeado.")
    b.slider("Factor de seguridad (%)", 0, 100, 20, key="cfg_seg", on_change=recalcular_proyectado_actual)
    c, d = st.columns(2)
    c.slider("Nivel de servicio objetivo (%)", 80, 99, 95, key="cfg_servicio", on_change=recalcular_proyectado_actual)
    d.select_slider("Meses de histórico a considerar", options=[3, 6, 12, 18, 24], value=12, key="cfg_hist",
                    on_change=recalcular_proyectado_actual)
    st.divider()
    titulo_seccion("Reglas de pedido y sugerido", "Estas reglas se aplican al cálculo de cada artículo.")
    st.checkbox("Agrupar por códigos repetidos", value=True, key="cfg_agrupar_codigos",
                on_change=recalcular_proyectado_actual,
                help="Consolida por código y suma stock, tránsito, compras y ventas mensuales.")
    st.checkbox(
        "Consolidar códigos equivalentes", value=False, key="cfg_consolidar_equivalentes",
        on_change=recalcular_proyectado_actual,
        help="Agrupa solo los artículos que comparten el valor asignado a Código similar; el representante se elige por ABC y ventas.",
    )
    st.caption("El stock mínimo/máximo, el mínimo de pedido y el múltiplo se toman de las columnas mapeadas por artículo.")
    st.checkbox("Evaluar efectividad de ventas", value=True, key="cfg_efectividad",
                on_change=recalcular_proyectado_actual)
    st.slider("Efectividad mínima aceptable (%)", 0, 100, 50, key="cfg_efectividad_min",
              on_change=recalcular_proyectado_actual,
              help="Porcentaje de meses del histórico que registraron al menos una venta.")
    st.checkbox("Considerar pendiente de despacho", value=True, key="cfg_pendiente",
                on_change=recalcular_proyectado_actual,
                help="Resta del sugerido las unidades de órdenes de compra aún no despachadas.")
    st.checkbox("Considerar tránsito como parte del stock", value=False, key="cfg_transito_stock",
                on_change=recalcular_proyectado_actual,
                help="Suma el tránsito al stock considerado; el pendiente de despacho u órdenes abiertas también cubren la necesidad, sin duplicar cantidades.")
    if st.session_state.get("cfg_transito_stock") and st.session_state.get("map_transito", SIN_ASIGNAR) == SIN_ASIGNAR:
        st.caption(":material/info: Asigna la columna «Tránsito» en el mapeo de columnas para que este parámetro tenga efecto.")
    st.checkbox("Calcular categoría ABC", value=True, key="cfg_abc", on_change=recalcular_proyectado_actual)
    a1, a2 = st.columns(2)
    a1.selectbox("Base de clasificación ABC", ["Unidades vendidas", "Rentabilidad"], key="cfg_abc_base",
                 on_change=recalcular_proyectado_actual)
    a2.selectbox("Origen de categoría", ["Calculada por Arex", "Sistema"], key="cfg_abc_origen",
                 on_change=recalcular_proyectado_actual,
                 help="Si seleccionas Sistema, debes mapear la columna ABC existente en el origen.")


def _config_calculo():
    return {
        "agrupar": normalizar_booleano(
            st.session_state.get("cfg_agrupar_codigos"), predeterminado=True
        ),
        "consolidar_equivalentes": normalizar_booleano(
            st.session_state.get("cfg_consolidar_equivalentes"), predeterminado=False
        ),
        "usar_efectividad": normalizar_booleano(
            st.session_state.get("cfg_efectividad"), predeterminado=True
        ),
        "efectividad_min": normalizar_porcentaje(st.session_state.get("cfg_efectividad_min")),
        "usar_pendiente": normalizar_booleano(
            st.session_state.get("cfg_pendiente"), predeterminado=True
        ),
        "usar_abc": normalizar_booleano(
            st.session_state.get("cfg_abc"), predeterminado=True
        ),
        "abc_base": st.session_state.get("cfg_abc_base", "Unidades vendidas"),
        "abc_origen": st.session_state.get("cfg_abc_origen", "Calculada por Arex"),
        "hist": st.session_state.get("cfg_hist", 12),
        "ventas_ultimo": None if st.session_state.get("map_ventas_ultimo", SIN_ASIGNAR) == SIN_ASIGNAR else st.session_state.get("map_ventas_ultimo"),
        "ventas_actual": None if st.session_state.get("map_ventas_actual", SIN_ASIGNAR) == SIN_ASIGNAR else st.session_state.get("map_ventas_actual"),
        "seguridad": normalizar_porcentaje(st.session_state.get("cfg_seg"), predeterminado=20),
        "servicio": normalizar_nivel_servicio(st.session_state.get("cfg_servicio")),
        "leadtime": st.session_state.get("cfg_leadtime", 7),
        "usar_maximo": True,
        "transito_en_stock": normalizar_booleano(
            st.session_state.get("cfg_transito_stock"), predeterminado=False
        ),
    }


def _firma_calculo(df: pd.DataFrame, mapeo: dict, cfg: dict) -> tuple:
    """Firma ligera de una fuente publicada y su configuración, sin recorrer sus filas."""
    return (
        id(df),
        tuple(map(str, df.columns)), tuple(map(str, df.dtypes)),
        tuple(sorted((str(k), repr(v)) for k, v in mapeo.items())),
        tuple(sorted((str(k), repr(v)) for k, v in cfg.items())),
    )


def _filtrar_resultado(df: pd.DataFrame, solo_compra: bool, buscar: str) -> pd.DataFrame:
    """Aplica filtros de presentación sin alterar el resultado de planificación."""
    vista = df[df["Sugerido de compra"] > 0] if solo_compra else df
    if not buscar:
        return vista
    coincidencias = np.zeros(len(vista), dtype=bool)
    for columna in vista.columns:
        valores = vista[columna].astype(str)
        coincidencias |= valores.str.contains(buscar, case=False, na=False).to_numpy(dtype=bool)
    return vista.iloc[np.flatnonzero(coincidencias)]


def _pagina_resultado(df: pd.DataFrame, pagina: int, tamano: int) -> pd.DataFrame:
    inicio = max(int(pagina) - 1, 0) * int(tamano)
    return df.iloc[inicio:inicio + int(tamano)]


def _nombre_fuente_proyectado() -> str:
    tipo = st.session_state.get("proy_origen", "Datos cargados")
    if tipo == "Datos cargados":
        return st.session_state.get("archivo_nombre") or "Datos cargados"
    if tipo == "Excel / CSV independiente":
        return st.session_state.get("proy_nombre") or "Excel / CSV independiente"
    if tipo == CLAVE_FUENTE_EDITADA:
        return st.session_state.get("proy_nombre") or CLAVE_FUENTE_EDITADA
    motor = st.session_state.get("proy_motor") or "Base de datos"
    esquema = st.session_state.get("proy_esquema")
    tabla = st.session_state.get("proy_tabla") or "tabla seleccionada"
    return f"{motor} · {esquema + '.' if esquema else ''}{tabla}"


def _publicar_resultado_dashboard(firma, resultado) -> None:
    version = (firma, id(resultado)) if isinstance(resultado, pd.DataFrame) else None
    if st.session_state.get("_proy_dashboard_firma") != version:
        st.session_state["_proy_dashboard_firma"] = version
        if st.session_state.get("_app_dashboard_rendered_in_full_run", False):
            # Este resultado también alimenta KPIs visibles fuera del fragment de Proyectado.
            st.rerun(scope="app")


def _mostrar_resultado(df):
    if df is None or df.empty:
        _publicar_resultado_dashboard(None, None)
        estado_vacio("📈", "Proyección pendiente", "La fuente seleccionada no contiene filas para analizar.")
        return
    _mapeo(df)
    st.session_state["proy_datos_fuente"] = df
    cfg = _config_calculo()
    mapeo_actual = dict(st.session_state.get("proy_mapeo", {}))
    if cfg["consolidar_equivalentes"]:
        columna_similar = mapeo_actual.get("similar")
        if not columna_similar or columna_similar not in df.columns:
            st.warning("Para consolidar equivalencias, asigna la columna «Código similar» en la sección de mapeo. Mientras tanto, los artículos se analizarán por separado.")
        else:
            ids_equivalencia = df[columna_similar].astype("string").str.strip()
            if not (ids_equivalencia.notna() & ids_equivalencia.ne("")).any():
                st.warning("La columna «Código similar» no contiene identificadores; no se agruparán artículos.")
    firma = _firma_calculo(df, mapeo_actual, cfg)
    base_cache = st.session_state.get("proy_resultado_base")
    try:
        if (firma is not None and firma == st.session_state.get("proy_resultado_firma")
                and st.session_state.get("proy_resultado_firma_df") is df
                and isinstance(base_cache, pd.DataFrame)):
            resultado = base_cache
        else:
            resultado = calcular_proyectado(df, mapeo_actual, cfg)
            st.session_state["proy_resultado_base"] = resultado
            st.session_state["proy_resultado_firma"] = firma
            st.session_state["proy_resultado_firma_df"] = df
    except Exception as exc:
        st.session_state.pop("proy_resultado", None)
        st.session_state.pop("proy_resultado_mapeo", None)
        st.session_state.pop("proy_resultado_base", None)
        st.session_state.pop("proy_resultado_firma", None)
        st.session_state.pop("proy_resultado_firma_df", None)
        _publicar_resultado_dashboard(None, None)
        st.toast(f"No se pudo calcular el proyectado: {exc}", icon="⚠️")
        return
    resultado_arex = st.session_state.get("proy_arex_resultado")
    base_arex = st.session_state.get("proy_arex_base_resultado")
    fuente_arex = st.session_state.get("proy_arex_fuente")
    mapeo_arex = st.session_state.get("proy_arex_mapeo")
    if (isinstance(resultado_arex, pd.DataFrame) and isinstance(base_arex, pd.DataFrame)
            and isinstance(fuente_arex, pd.DataFrame) and base_arex is base_cache
            and fuente_arex is df and st.session_state.get("proy_arex_base_firma") == firma
            and mapeo_arex == mapeo_actual):
        resultado = resultado_arex
    elif any(clave in st.session_state for clave in (
            "proy_arex_resultado", "proy_arex_base_resultado", "proy_arex_fuente",
            "proy_arex_mapeo", "proy_arex_base_firma")):
        _limpiar_sobrescritura_arex()
    st.session_state["proy_resultado"] = resultado
    st.session_state["proy_resultado_mapeo"] = mapeo_actual
    st.session_state["proy_resultado_fuente"] = _nombre_fuente_proyectado()
    _publicar_resultado_dashboard(firma, resultado)
    total_sugerido = int(pd.to_numeric(resultado["Sugerido de compra"], errors="coerce").fillna(0).sum())
    requieren = int((resultado["Sugerido de compra"] > 0).sum())
    fila_kpis([
        {"titulo": "Artículos analizados", "valor": f"{len(resultado):,}", "icono": "📦", "tono": "indigo"},
        {"titulo": "Artículos a comprar", "valor": f"{requieren:,}", "icono": "🛒", "tono": "orange"},
        {"titulo": "Unidades sugeridas", "valor": f"{total_sugerido:,}", "icono": "📈", "tono": "green"},
        {"titulo": "Baja efectividad", "valor": f"{(resultado['Efectividad de ventas (%)'] < cfg['efectividad_min']).sum():,}", "icono": "⚠️", "tono": "red"},
    ])
    espacio(5)
    with tarjeta("proy_tabla"):
        titulo_seccion("Resultado de planificación", "Tabla dinámica con las métricas y condiciones activadas en Proyectado.")
        st.caption("Compras abiertas es solo informativo; el sugerido considera Tránsito y Pendiente de despacho cuando este último está activado y mapeado.")
        solo_compra = st.checkbox("Mostrar únicamente artículos con sugerido", value=False, key="proy_solo_compra")
        buscar = st.text_input("Buscar artículo", key="proy_buscar", placeholder="Código o descripción")
        vista = _filtrar_resultado(resultado, solo_compra, buscar)
        c_pagina, c_tamano, _ = st.columns([1, 1, 2])
        tamano = c_tamano.selectbox("Filas por página", [100, 500, 1000], index=1, key="proy_tamano_pagina")
        paginas = max(1, (len(vista) + tamano - 1) // tamano)
        clave_pagina = "proy_pagina_resultado"
        clave_filtro = (solo_compra, buscar, tamano)
        if st.session_state.get("proy_filtro_pagina") != clave_filtro:
            st.session_state[clave_pagina] = 1
            st.session_state["proy_filtro_pagina"] = clave_filtro
        pagina_actual = min(max(int(st.session_state.get(clave_pagina, 1)), 1), paginas)
        st.session_state[clave_pagina] = pagina_actual
        pagina = c_pagina.number_input(
            "Página", min_value=1, max_value=paginas, step=1, key=clave_pagina,
        )
        desde = (int(pagina) - 1) * int(tamano)
        hasta = min(desde + int(tamano), len(vista))
        st.caption(f"Mostrando {desde + 1 if len(vista) else 0:,}–{hasta:,} de {len(vista):,} artículos filtrados.")
        mostrar_df(_pagina_resultado(vista, int(pagina), int(tamano)), hide_index=True, height=560)
        c1, c2, c3 = st.columns([1, 1, 2])
        c1.download_button("Descargar Excel", lambda: exportar_excel(vista, "Proyectado"),
                           file_name="arex_proyectado.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           use_container_width=True, on_click="ignore")
        c2.download_button("Descargar CSV", lambda: vista.to_csv(index=False).encode("utf-8-sig"),
                           file_name="arex_proyectado.csv", mime="text/csv", use_container_width=True,
                           on_click="ignore")
        c3.caption("Los valores son sugerencias analíticas; revisa las condiciones comerciales antes de emitir una orden.")


@st.fragment
def render():
    st.markdown('<div class="live-header" style="border-color:#A7F3D0;background:linear-gradient(100deg,#ECFDF5,#F0FDFA);color:#065F46"><span>◈ MOTOR DE PLANIFICACIÓN · PROYECTADO</span><span class="live-badge" style="background:#D1FAE5;color:#047857">SUGERIDOS</span></div>', unsafe_allow_html=True)
    if st.button("⚙️ Parámetros de análisis", key="proy_btn_parametros"):
        _dialogo_parametros()
    with tarjeta("proy_fuente"):
        if not st.session_state.get("_proy_origen_inicializado"):
            st.session_state["proy_origen"] = "Datos cargados"
            st.session_state["_proy_origen_inicializado"] = True
        titulo_seccion("Origen de información", "Utiliza los datos activos, carga un archivo independiente o consulta una tabla conectada.")
        st.radio(
            "Fuente", ["Datos cargados", "Excel / CSV independiente", CLAVE_FUENTE_EDITADA, "Base de datos"],
            horizontal=True, key="proy_origen",
        )
        tipo = st.session_state["proy_origen"]
        if tipo == "Excel / CSV independiente":
            st.file_uploader("Subir Excel o CSV", type=EXTENSIONES, key="proy_archivo", on_change=_cargar_archivo)
            error = st.session_state.pop("proy_error", None)
            if error:
                st.toast(error, icon="⚠️")
        elif tipo == "Base de datos":
            motores = list(st.session_state.get("bd_engines", {}).keys())
            if not motores:
                st.info("Primero conecta una base de datos desde Configuraciones.")
            else:
                st.selectbox("Conexión", motores, key="proy_motor")
                motor = st.session_state["proy_motor"]
                engine = st.session_state["bd_engines"][motor]
                try:
                    esquemas = listar_esquemas_cacheados(engine, motor)
                except Exception as exc:
                    st.toast(f"No se pudieron leer los esquemas: {str(exc)[:300]}", icon="⚠️")
                    return
                opciones_esquema = [""] + esquemas
                if st.session_state.get("proy_esquema") not in opciones_esquema:
                    st.session_state["proy_esquema"] = ""
                st.selectbox("Esquema", opciones_esquema, key="proy_esquema")
                try:
                    tablas = listar_tablas_cacheadas(engine, st.session_state.get("proy_esquema") or None, motor)
                except Exception as exc:
                    st.toast(f"No se pudieron leer las tablas: {str(exc)[:300]}", icon="⚠️")
                    return
                if tablas:
                    if st.session_state.get("proy_tabla") not in tablas:
                        st.session_state["proy_tabla"] = tablas[0]
                    st.selectbox("Tabla / vista", tablas, key="proy_tabla")
                else:
                    st.warning("No se encontraron tablas disponibles en este esquema.")
                st.selectbox("Máximo de filas por consulta", [10000, 50000, 100000, 250000], index=2, key="proy_limite_filas")
                if st.button("Actualizar datos de la base", key="proy_refresh_now"):
                    invalidar_cache_lectura()
                    st.session_state.pop("proy_sql_refresh", None)
                    st.session_state.pop("proy_datos_fuente", None)
                    rerun_fragmento()
        try:
            df = _fuente()
        except Exception as exc:
            st.toast(f"No se pudo cargar la fuente: {str(exc)[:400]}", icon="⚠️")
            df = None
        if df is not None:
            st.caption(f"Fuente disponible: **{len(df):,} filas** · **{len(df.columns)} columnas**")
            clave_metricas = {
                "Base de datos": "proy_sql_metricas",
                "Excel / CSV independiente": "proy_archivo_metricas",
            }.get(tipo)
            metricas = st.session_state.get(clave_metricas) if clave_metricas else None
            if metricas:
                st.caption("Medición de lectura: " + formatear_metricas(metricas))
                if recomendar_csv(
                    st.session_state.get("proy_nombre", ""),
                    metricas.get("filas"), metricas.get("tamano_archivo_bytes"),
                ):
                    st.caption("Este Excel es grande; guardarlo como CSV puede agilizar futuras cargas.")
        else:
            st.caption("Selecciona una fuente con datos para comenzar la proyección.")

    if df is None or df.empty:
        st.session_state.pop("proy_resultado", None)
        st.session_state.pop("proy_resultado_mapeo", None)
        st.session_state.pop("proy_resultado_fuente", None)
        _publicar_resultado_dashboard(None, None)
        with tarjeta("proy_vacio"):
            estado_vacio("📈", "Proyección pendiente", "Carga datos o selecciona una tabla de base de datos para calcular los sugeridos.")
        return

    _mostrar_resultado(df)
