"""Pestaña "Datos lineal": importación de Excel/CSV y vista tipo hoja de cálculo."""
from __future__ import annotations

import streamlit as st
import numpy as np

from core.carga import EXTENSIONES, exportar_excel, perfil_columnas
from core.estado import al_subir_archivo, cargar_demo, limpiar_datos, registrar_fuente, releer_archivo
from core.medicion_lectura import formatear_metricas, recomendar_csv
from ui.estilos import espacio, estado_vacio, mostrar_df, pestañas_con_carga_diferida, tarjeta, titulo_seccion
from ui import explorador_bd, integracion_datos, edicion_datos

LIMITE_EXCEL = 50_000  # por encima, la descarga en Excel se omite para no frenar la página
FILAS_POR_PAGINA = 500
MAX_BUSQUEDAS_CACHE = 8


def _buscar_indices(df, texto: str) -> np.ndarray | None:
    """Busca por columnas, manteniendo solo una máscara en memoria en cada iteración."""
    if not texto:
        return None
    cache = st.session_state.get("_datos_lineal_busqueda_cache")
    if not isinstance(cache, dict) or cache.get("df") is not df:
        cache = {"df": df, "busquedas": {}}
        st.session_state["_datos_lineal_busqueda_cache"] = cache
    busquedas = cache["busquedas"]
    if texto in busquedas:
        return busquedas[texto]

    coincidencias = np.zeros(len(df), dtype=bool)
    for columna in df.columns:
        valores = df[columna].astype("string")
        coincidencias |= valores.str.contains(texto, case=False, na=False, regex=False).to_numpy(dtype=bool)
    indices = np.flatnonzero(coincidencias)
    busquedas[texto] = indices
    while len(busquedas) > MAX_BUSQUEDAS_CACHE:
        busquedas.pop(next(iter(busquedas)))
    return indices


def _filas_filtradas(df, indices: np.ndarray | None, columnas: list[str] | None = None):
    filas = df if indices is None else df.iloc[indices]
    return filas.loc[:, columnas] if columnas else filas


def _exportar_csv(df, indices: np.ndarray | None, columnas: list[str] | None) -> bytes:
    return _filas_filtradas(df, indices, columnas).to_csv(index=False).encode("utf-8-sig")


def _exportar_xlsx(df, indices: np.ndarray | None, columnas: list[str] | None) -> bytes:
    return exportar_excel(_filas_filtradas(df, indices, columnas))


def _actualizar_fuente_y_refrescar(accion) -> None:
    df_anterior = st.session_state.get("df")
    fuentes_anteriores = st.session_state.get("df_fuentes")
    accion()
    if (st.session_state.get("df") is not df_anterior
            or st.session_state.get("df_fuentes") is not fuentes_anteriores):
        # La fuente activa alimenta Dashboard, Proyectado, alertas y Arex en otros fragments.
        st.rerun()


def _al_subir_archivo_y_refrescar() -> None:
    _actualizar_fuente_y_refrescar(al_subir_archivo)


def _releer_archivo_y_refrescar() -> None:
    _actualizar_fuente_y_refrescar(releer_archivo)


def _cargar_demo_y_refrescar() -> None:
    _actualizar_fuente_y_refrescar(cargar_demo)


def _limpiar_datos_y_refrescar() -> None:
    _actualizar_fuente_y_refrescar(limpiar_datos)


def _importacion(df) -> None:
    c_archivo, c_bd = st.columns([2, 1], gap="medium")

    with c_archivo, tarjeta("importar"):
        titulo_seccion("Importar archivo", "Excel (.xlsx, .xlsm) o CSV. Las columnas se detectan automáticamente.")
        n = st.session_state.get("uploader_n", 0)
        st.file_uploader("Archivo", type=EXTENSIONES, key=f"uploader_{n}",
                         on_change=_al_subir_archivo_y_refrescar, label_visibility="collapsed")

        if st.session_state.get("origen") == "archivo":
            hojas = st.session_state.get("hojas") or []
            c1, c2, _ = st.columns([1.3, 1, 1.2])
            if hojas:
                c1.selectbox("Hoja", hojas, key="hoja_sel", on_change=_releer_archivo_y_refrescar)
            c2.number_input("Fila de encabezados", min_value=1, max_value=50, step=1,
                            key="fila_enc", on_change=_releer_archivo_y_refrescar)

        error = st.session_state.pop("error_carga", None)
        if error:
            st.toast(error, icon="⚠️")

        b1, b2, _ = st.columns([1, 1, 1.4])
        b1.button("Cargar datos de ejemplo", on_click=_cargar_demo_y_refrescar, key="btn_demo_datos")
        b2.button("Limpiar datos", on_click=_limpiar_datos_y_refrescar, key="btn_limpiar", disabled=df is None)
        if df is not None and st.session_state.get("origen") == "archivo":
            archivo = st.session_state.get("archivo_nombre") or "Datos activos"
            hoja = st.session_state.get("hoja_sel") or "CSV / datos"
            nombre_fuente = f"{archivo} · {hoja}"
            if st.button("Guardar esta hoja para Selección Manual del Dashboard", key="registrar_hoja_dashboard"):
                try:
                    registrar_fuente(df, nombre_fuente, "archivo", f"Archivo · {nombre_fuente}")
                    st.toast(f"«{nombre_fuente}» ya está disponible para las categorías del Dashboard.", icon="✅")
                    # La fuente registrada aparece en el fragment independiente de Dashboard.
                    st.rerun()
                except Exception as exc:
                    st.toast(str(exc), icon="⚠️")

    with c_bd, tarjeta("bd"):
        conectadas = list(st.session_state.get("bd_engines", {}).keys())
        titulo_seccion("Bases de datos", "Conexiones activas" if conectadas else "Conexión disponible en Configuraciones")
        if conectadas:
            st.success(" · ".join(conectadas))
            st.caption("Cada motor dispone de su propia pestaña en esta sección.")
        else:
            st.caption("Configura PostgreSQL, SQL Server, MySQL u Oracle en Configuraciones.")
        st.caption("Los datos se actualizan al cargarlos o consultarlos manualmente.")


def _tabla(df, fuente_key: str = "activa", nombre: str | None = None) -> None:
    sufijo = fuente_key.lower().replace(" ", "_").replace("/", "_").replace(":", "_")
    with tarjeta(f"tabla_{sufijo}"):
        nombre = nombre or st.session_state.get("archivo_nombre") or "Datos"
        titulo_seccion("Datos lineal", f"{nombre} · vista tipo hoja de cálculo")
        metricas = st.session_state.get("ultima_lectura_metricas")
        if metricas and metricas.get("fuente") == nombre:
            st.caption("Medición de carga: " + formatear_metricas(metricas))
            if recomendar_csv(
                nombre, metricas.get("filas"), metricas.get("tamano_archivo_bytes"),
            ):
                st.caption("Este Excel es grande; guardarlo como CSV puede agilizar futuras cargas.")

        c1, c2 = st.columns([1.4, 2], gap="medium")
        q = c1.text_input("Buscar", key=f"busqueda_{sufijo}", placeholder="🔎 Buscar en todas las columnas…",
                          label_visibility="collapsed")
        opciones = list(df.columns)
        st.session_state[f"cols_vis_{sufijo}"] = [c for c in st.session_state.get(f"cols_vis_{sufijo}", []) if c in opciones]
        sel = c2.multiselect("Columnas visibles", opciones, key=f"cols_vis_{sufijo}",
                             placeholder="Columnas visibles (todas)", label_visibility="collapsed")

        indices = _buscar_indices(df, q)
        total_filtrado = len(df) if indices is None else len(indices)
        clave_pagina = f"pagina_{sufijo}"
        clave_busqueda = f"{clave_pagina}_busqueda"
        if st.session_state.get(clave_busqueda) != q:
            st.session_state[clave_busqueda] = q
            st.session_state[clave_pagina] = 1

        c_pagina, c_tamano, _ = st.columns([1, 1, 2])
        tamano = c_tamano.selectbox(
            "Filas por página", [100, FILAS_POR_PAGINA, 1000], index=1, key=f"tamano_{sufijo}"
        )
        paginas = max(1, (total_filtrado + tamano - 1) // tamano)
        pagina_actual = min(max(int(st.session_state.get(clave_pagina, 1)), 1), paginas)
        st.session_state[clave_pagina] = pagina_actual
        pagina = c_pagina.number_input(
            "Página", min_value=1, max_value=paginas, step=1, key=clave_pagina
        )

        inicio = (int(pagina) - 1) * int(tamano)
        fin = min(inicio + int(tamano), total_filtrado)
        indices_pagina = None if indices is None else indices[inicio:fin]
        vista = df.iloc[inicio:fin] if indices_pagina is None else df.iloc[indices_pagina]
        if sel:
            vista = vista.loc[:, sel]

        celdas = max(vista.shape[0] * vista.shape[1], 1)
        vacias = float(vista.isna().sum().sum()) / celdas
        desde = inicio + 1 if total_filtrado else 0
        st.caption(f"Mostrando filas **{desde:,}–{fin:,}** de **{total_filtrado:,}** filtradas "
                   f"({len(df):,} totales) · **{vista.shape[1]}** columnas · "
                   f"{vacias:.1%} de celdas vacías en esta página")

        mostrar_df(vista, hide_index=True, height=560)

        d1, d2, _ = st.columns([1, 1, 3])
        d1.download_button("Descargar CSV", lambda: _exportar_csv(df, indices, sel),
                           file_name="datos_lineal.csv", mime="text/csv", key=f"dl_csv_{sufijo}",
                           on_click="ignore")
        if total_filtrado <= LIMITE_EXCEL:
            d2.download_button(
                "Descargar Excel", lambda: _exportar_xlsx(df, indices, sel), file_name="datos_lineal.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"dl_xlsx_{sufijo}", on_click="ignore")

        with st.expander("Perfil de columnas"):
            clave_perfil = f"perfil_{sufijo}"
            firma_df = (id(df), len(df), tuple(df.columns))
            if st.button("Calcular perfil", key=f"calcular_{clave_perfil}"):
                st.session_state[clave_perfil] = {"firma": firma_df, "df": perfil_columnas(df)}
            perfil = st.session_state.get(clave_perfil)
            if perfil and perfil.get("firma") == firma_df:
                mostrar_df(perfil["df"], hide_index=True)
            else:
                st.caption("Calcula el perfil cuando necesites estadísticas sobre todas las filas.")


@st.fragment
def render() -> None:
    """Cada fuente conserva su propio conjunto de datos y vista."""
    fuentes = st.session_state.setdefault("df_fuentes", {})
    pestañas, carga_diferida = pestañas_con_carga_diferida(
        ["Excel / CSV", "PostgreSQL", "SQL Server", "MySQL", "Oracle"], "datos_lineal_fuentes"
    )

    with pestañas[0]:
        if not carga_diferida or pestañas[0].open:
            subpestañas, carga_diferida_sub = pestañas_con_carga_diferida(
                ["Carga individual", "Integración de datos", "Edición de Datos"], "datos_lineal_excel_opciones"
            )
            with subpestañas[0]:
                if not carga_diferida_sub or subpestañas[0].open:
                    df_archivo = fuentes.get("Excel / CSV", {}).get("df")
                    _importacion(df_archivo)
                    if df_archivo is not None:
                        _tabla(df_archivo, "Excel CSV", fuentes["Excel / CSV"].get("nombre", "Datos"))
                    else:
                        with tarjeta("vacio_datos_excel"):
                            estado_vacio("🧾", "Sin archivos importados",
                                         "Importa un archivo Excel (.xlsx, .xlsm) o CSV para conservarlo en esta pestaña.")
            with subpestañas[1]:
                if not carga_diferida_sub or subpestañas[1].open:
                    integracion_datos.render()
            with subpestañas[2]:
                if not carga_diferida_sub or subpestañas[2].open:
                    edicion_datos.render()

    for motor, tab in zip(["PostgreSQL", "SQL Server", "MySQL", "Oracle"], pestañas[1:]):
        with tab:
            if carga_diferida and not tab.open:
                continue
            fuente = fuentes.get(motor)
            if fuente and fuente.get("df") is not None:
                _tabla(fuente["df"], motor, fuente.get("nombre", motor))
            engine = st.session_state.get("bd_engines", {}).get(motor)
            if engine is None:
                st.info(f"Configura y conecta {motor} desde Configuraciones → {motor} para explorar sus tablas.")
            else:
                st.success(f"Conexión disponible: {motor}")
                explorador_bd.render(engine=engine, motor=motor)
