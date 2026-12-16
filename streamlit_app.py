"""Analizador de Compra · punto de entrada heredado.

Ejecutar desde esta carpeta:  streamlit run streamlit_app.py
"""
import streamlit as st

st.set_page_config(
    page_title="Analizador de Compra",
    page_icon="🛒",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    [data-testid="stToolbar"],
    [data-testid="stDeployButton"],
    [data-testid="stMainMenu"],
    #MainMenu {
        display: none !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


@st.fragment
def _render_configuraciones() -> None:
    from auth import companies as auth_companies
    from ui import configuraciones, panel_control

    if st.session_state.get("_auth_rol_actual") == "superadmin_arex":
        tab_ajustes, tab_control = st.tabs(["Configuraciones", "Panel de control"])
        with tab_ajustes:
            configuraciones.render()
            auth_companies.render_gestion_equipo()
        with tab_control:
            panel_control.render()
    else:
        configuraciones.render()
        auth_companies.render_gestion_equipo()


def main() -> None:
    # La pantalla de acceso no necesita cargar Pandas, gráficos ni módulos de análisis.
    from auth import metricas, session as auth_session

    metricas.registrar_rerun()
    if not auth_session.render_gate():
        return

    # Importar los módulos de la aplicación solo después de autorizar al usuario.
    from auth import logout as auth_logout
    from core.estado import iniciar_estado
    from ui import (
        alertas, arex, dashboard, datos_lineal, estilos,
        tablas_relacionadas, en_vivo, proyectado,
    )

    metricas.medir_operacion("preparacion_sesion", iniciar_estado)
    if st.session_state.pop("_ir_a_proyectado", False):
        st.session_state["pestanas_principales"] = "📈 Proyectado"
    estilos.aplicar_estilos()
    estilos.encabezado(
        "Analizador de Compra",
        "Compras locales e internacionales · stock, lead time, mínimos y máximos, sugeridos y tendencias",
    )
    if st.button("Cerrar sesión", key="auth_cerrar_sesion_principal"):
        auth_logout.cerrar_sesion(st.session_state["_supabase_cliente"])

    # La alerta de rotura se posiciona (CSS) sobre la misma línea que las pestañas.
    with st.container(key="tabs_wrap"):
        alertas.render()
        pestañas, carga_diferida = estilos.pestañas_con_carga_diferida(
            ["Dashboard", "Datos lineal", "Tablas relacionadas", "🔴 En vivo", "📈 Proyectado",
             "Configuraciones"],
            key="pestanas_principales",
        )
    tab_dashboard, tab_datos, tab_rel, tab_live, tab_proy, tab_config = pestañas
    st.session_state["_app_tab_en_vivo_abierta"] = (
        not carga_diferida or bool(getattr(tab_live, "open", True))
    )
    st.session_state["_app_dashboard_rendered_in_full_run"] = False
    for tab, renderizador in (
        (tab_proy, proyectado.render),
        (tab_dashboard, dashboard.render),
        (tab_datos, datos_lineal.render),
        (tab_rel, tablas_relacionadas.render),
        (tab_live, en_vivo.render),
    ):
        if not carga_diferida or bool(getattr(tab, "open", True)):
            with tab:
                renderizador()
            if tab is tab_dashboard:
                st.session_state["_app_dashboard_rendered_in_full_run"] = True
    if not carga_diferida or bool(getattr(tab_config, "open", True)):
        with tab_config:
            _render_configuraciones()
    # Chatbot flotante (abajo a la derecha): permanece disponible en todas las pestañas.
    arex.render()
    metricas.registrar_llegada_dashboard()


main()