"""Pestaña "Configuraciones": parámetros, mapeo de columnas y conexión a base de datos."""
from __future__ import annotations

import streamlit as st

from core.carga import ROLES
from core.arex import MODELO_DEFAULT, fuente_api_key, obtener_api_key, probar_api_key
from core.estado import SIN_ASIGNAR, redetectar_mapeo, guardar_estado_persistente
from ui import estilos
from ui.estilos import espacio, tarjeta, titulo_seccion


def _guardar_y_actualizar_global() -> None:
    guardar_estado_persistente()
    # El mapeo y la moneda se usan en Dashboard y Proyectado, fuera de este fragment.
    st.rerun()


def _redetectar_mapeo_y_actualizar_global() -> None:
    redetectar_mapeo()
    _guardar_y_actualizar_global()


def _generales() -> None:
    with st.expander("General", expanded=True):
        with tarjeta("cfg_general"):
            st.caption("Se muestra en el encabezado y en los indicadores")
            st.text_input("Empresa / proyecto", key="cfg_empresa", placeholder="Ej. Compras Planta Norte", on_change=_guardar_y_actualizar_global)
            st.selectbox("Moneda", ["US$", "RD$", "€", "MX$", "$"], key="cfg_moneda", on_change=_guardar_y_actualizar_global)
            fondos = estilos.listar_fondos()
            opciones_fondo = ["Sin fondo"] + fondos
            if st.session_state.get("cfg_fondo") not in opciones_fondo:
                st.session_state["cfg_fondo"] = "Sin fondo"
            st.selectbox(
                "Fondo de pantalla", opciones_fondo, key="cfg_fondo",
                on_change=guardar_estado_persistente,
                help="El fondo seleccionado se adapta al tamaño de la pantalla.",
            )
            st.session_state.setdefault("cfg_fondo_brillo", 100)
            brillo = st.slider(
                "Brillo del fondo", min_value=40, max_value=160, step=5,
                key="cfg_fondo_brillo",
                on_change=guardar_estado_persistente,
                help="100 % conserva el brillo original; un valor menor oscurece y uno mayor aclara el fondo.",
            )
            if fondos:
                st.caption("Fondos disponibles en assets/fondos")
                columnas = st.columns(min(3, len(fondos)))
                for indice, fondo in enumerate(fondos):
                    with columnas[indice % len(columnas)]:
                        st.image(str(estilos.FONDOS_DIR / fondo), width=160)
                        marca = "✓ " if fondo == st.session_state.get("cfg_fondo") else ""
                        st.caption(f"{marca}{fondo}")
            else:
                st.info("Agrega imágenes JPG, PNG o WebP en assets/fondos para disponer de fondos.")
            st.markdown(
                estilos.generar_css_fondo(st.session_state.get("cfg_fondo"), brillo),
                unsafe_allow_html=True,
            )


def _mapeo() -> None:
    df = st.session_state.get("df")
    with st.expander("Mapeo de columnas", expanded=True):
        with tarjeta("cfg_mapeo"):
            h1, h2 = st.columns([3, 1])
            with h1:
                st.caption("Indica qué columna de tu archivo cumple cada función en el análisis")
            with h2:
                st.button("Re-detectar automáticamente", on_click=_redetectar_mapeo_y_actualizar_global, key="btn_redetectar",
                          disabled=df is None)

            if df is None:
                st.info("Carga un archivo en «Datos lineal» para asignar sus columnas.")
            columnas_ordenadas = sorted(df.columns, key=lambda columna: str(columna).casefold()) if df is not None else []
            opciones = [SIN_ASIGNAR] + columnas_ordenadas

            roles = sorted(ROLES.items(), key=lambda item: item[1][0].casefold())
            for i in range(0, len(roles), 3):
                for col_ui, (rol, (etiqueta, _)) in zip(st.columns(3, gap="medium"), roles[i:i + 3]):
                    col_ui.selectbox(
                        etiqueta, opciones, key=f"map_{rol}", disabled=df is None,
                        on_change=_guardar_y_actualizar_global,
                        help="Este mapeo corresponde a la unidad de medida." if rol == "unidad_medida" else None,
                    )

            if df is not None:
                asignadas = sum(1 for rol in ROLES if st.session_state.get(f"map_{rol}", SIN_ASIGNAR) != SIN_ASIGNAR)
                st.caption(f"{asignadas} de {len(ROLES)} funciones con columna asignada.")
                from core.carga import resolver_columnas_venta
                columnas = opciones
                for clave in ("map_ventas_ultimo", "map_ventas_actual"):
                    if st.session_state.get(clave, SIN_ASIGNAR) not in columnas:
                        st.session_state[clave] = SIN_ASIGNAR
                titulo_seccion("Ventas mensuales", "M.12 es el mes más antiguo del histórico y M.1 el mes actual.")
                c_ultimo, c_actual = st.columns(2)
                c_ultimo.selectbox("Último mes de ventas (M.12)", columnas, key="map_ventas_ultimo",
                                   on_change=_guardar_y_actualizar_global)
                c_actual.selectbox("Mes de venta actual (M.1)", columnas, key="map_ventas_actual",
                                   on_change=_guardar_y_actualizar_global)
                ultimo = st.session_state.get("map_ventas_ultimo")
                actual = st.session_state.get("map_ventas_actual")
                resueltas = resolver_columnas_venta(
                    list(df.columns), None if ultimo == SIN_ASIGNAR else ultimo,
                    None if actual == SIN_ASIGNAR else actual,
                )
                if resueltas:
                    st.caption(f"Se usarán {len(resueltas)} columnas: «{resueltas[0]}» → «{resueltas[-1]}».")
                else:
                    st.caption("No se detectaron columnas por nombre; asigna manualmente los dos extremos del histórico.")



def _configuracion_arex() -> None:
    with st.expander("Agente Arex · Gemini", expanded=True):
        with tarjeta("cfg_arex"):
            st.caption("Configuración y validación de la conexión con Google AI")
            st.caption(f"Modelo configurado: **{MODELO_DEFAULT}**")
            origen = fuente_api_key()
            if origen:
                st.success(f"API Key detectada desde: {origen}. El contenido permanece oculto.")
            else:
                st.warning("No se detectó ninguna API Key. Puedes introducirla aquí para esta sesión o configurarla en Streamlit Secrets.")
            clave = st.text_input(
                "Google Gemini API Key",
                type="password",
                key="gemini_key_input",
                placeholder="Pega aquí tu API Key",
                help="La clave introducida aquí se conserva únicamente durante esta sesión. Para producción, utiliza Streamlit Secrets.",
            )
            c1, c2 = st.columns(2)
            if c1.button("Guardar y probar API Key", key="btn_gemini_test", use_container_width=True):
                candidata = clave.strip() or obtener_api_key()
                if not candidata:
                    st.toast("Introduce una API Key o configúrala en Streamlit Secrets.", icon="⚠️")
                else:
                    try:
                        resultado = probar_api_key(candidata)
                        st.session_state["gemini_api_key_session"] = candidata
                        st.toast(resultado, icon="✅")
                        # Arex se renderiza fuera de este fragment de configuración.
                        st.rerun()
                    except Exception as exc:
                        st.toast(str(exc), icon="⚠️")
            if c2.button("Limpiar clave de esta sesión", key="btn_gemini_clear", use_container_width=True):
                st.session_state.pop("gemini_api_key_session", None)
                # El chatbot flotante de Arex debe observar que se eliminó la clave.
                st.rerun()
            st.caption("En Streamlit Cloud configura GEMINI_API_KEY en App settings → Secrets. No publiques la clave en GitHub ni dentro del código.")

def _conexion_bd() -> None:
    from database.conexion import PUERTOS, crear_engine, probar_engine

    with st.expander("Conexiones de datos", expanded=True):
        with tarjeta("cfg_bd"):
            st.caption("Cada motor tiene parámetros independientes; puedes mantener varias conexiones configuradas.")
            motores = ["PostgreSQL", "SQL Server", "MySQL", "Oracle"]
            pestañas = st.tabs(motores)
            for motor, tab in zip(motores, pestañas):
                with tab:
                    titulo_seccion(motor, f"Configuración independiente de {motor}")
                    prefijo = f"bd_{motor.lower().replace(' ', '_')}"
                    with st.form(f"form_conexion_{prefijo}", clear_on_submit=False):
                        a, b, c = st.columns([1.5, 1, 1.3])
                        host = a.text_input("Servidor / Host", key=f"{prefijo}_host", placeholder="servidor.empresa.com")
                        puerto = b.number_input("Puerto", min_value=1, max_value=65535,
                                                 value=PUERTOS[motor], key=f"{prefijo}_puerto")
                        base = c.text_input("Base de datos / Servicio", key=f"{prefijo}_nombre")
                        d, e = st.columns(2)
                        usuario = d.text_input("Usuario", key=f"{prefijo}_usuario")
                        clave = e.text_input("Contraseña", type="password", key=f"{prefijo}_clave")
                        extra = st.text_input("Driver ODBC (SQL Server) / Service name (Oracle)",
                                              key=f"{prefijo}_extra",
                                              placeholder="ODBC Driver 18 for SQL Server")
                        conectar = st.form_submit_button("Probar y conectar", type="primary", use_container_width=True)
                    if conectar:
                        try:
                            engine = crear_engine(motor, host, puerto, base, usuario, clave, extra)
                            mensaje = probar_engine(engine)
                            engines = st.session_state.setdefault("bd_engines", {})
                            anterior = engines.get(motor)
                            if anterior is not None:
                                anterior.dispose()
                            engines[motor] = engine
                            infos = st.session_state.setdefault("bd_conexiones_info", {})
                            infos[motor] = {"motor": motor, "host": host, "base": base, "usuario": usuario}
                            guardar_estado_persistente()
                            st.toast(mensaje, icon="✅")
                            # El motor nuevo se comparte con Datos lineal, Proyectado y Tablas relacionadas.
                            st.rerun()
                        except Exception as exc:
                            st.toast(f"No se pudo conectar: {str(exc)[:500]}", icon="⚠️")
                    engine = st.session_state.get("bd_engines", {}).get(motor)
                    if engine is not None:
                        info = st.session_state.get("bd_conexiones_info", {}).get(motor, {})
                        st.success(f"Conectado · {info.get('base', '')}")
                        if st.button(f"Desconectar {motor}", key=f"disconnect_{prefijo}"):
                            engine.dispose()
                            st.session_state["bd_engines"].pop(motor, None)
                            # Los otros fragments usan este motor y deben actualizar su conexión.
                            st.rerun()
                    st.caption("Los parámetros no sensibles se guardan por usuario y empresa en Supabase; la contraseña SQL no se persiste y debe introducirse al conectar. En producción utiliza usuarios SQL de solo lectura.")


def render() -> None:
    _generales()
    espacio(6)
    _mapeo()
    espacio(6)
    from ui.vendedores import render_mapeo
    render_mapeo()
    espacio(6)
    _configuracion_arex()
    espacio(6)
    from ui.voz import render_configuracion as render_configuracion_voz
    render_configuracion_voz()
    espacio(6)
    _conexion_bd()
