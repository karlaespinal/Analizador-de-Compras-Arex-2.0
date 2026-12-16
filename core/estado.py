"""Estado de sesión y callbacks de carga de datos.

Los callbacks se ejecutan antes de redibujar la página, así que cualquier pestaña
(Dashboard, Datos lineal, Configuraciones) ve siempre los datos recién cargados.
"""
from __future__ import annotations

import json
import hashlib
import time
from pathlib import Path

import streamlit as st

from auth import metricas
from core.carga import ROLES, detectar_mapeo, leer_archivo, listar_hojas
from core.demo import generar_demo
from core.parametros import (
    normalizar_booleano,
    normalizar_meses_historico,
    normalizar_nivel_servicio,
    normalizar_porcentaje,
)

SIN_ASIGNAR = "— Sin asignar —"
CLAVES_FILTRO = ("f_proc", "f_grupo", "f_prov")


ARCHIVO_PERSISTENCIA = Path(__file__).resolve().parents[1] / "data" / "estado_analizador.json"
INTERVALO_GUARDADO_PREFERENCIAS_SEGUNDOS = 2


def _restaurar_estado() -> dict:
    cliente = st.session_state.get("_supabase_cliente")
    usuario_id = st.session_state.get("_auth_usuario_id")
    empresa_id = st.session_state.get("_auth_empresa_id")
    if cliente is not None and usuario_id and empresa_id:
        try:
            consulta = cliente.table("preferencias_usuario").select("preferencias").eq(
                "usuario_id", usuario_id
            ).eq("empresa_id", empresa_id).limit(1)
            respuesta = metricas.medir_operacion(
                "supabase.leer_preferencias", consulta.execute,
                llamada_supabase=True, remota=True,
            )
            filas = respuesta.data or []
            preferencias = filas[0].get("preferencias", {}) if filas else {}
            return preferencias if isinstance(preferencias, dict) else {}
        except Exception as exc:
            st.session_state["error_persistencia"] = str(exc)
            return {}
    try:
        if ARCHIVO_PERSISTENCIA.exists():
            with ARCHIVO_PERSISTENCIA.open("r", encoding="utf-8") as archivo:
                datos = json.load(archivo)
                return datos if isinstance(datos, dict) else {}
    except Exception:
        pass
    return {}


def _serializar_valor(valor):
    if hasattr(valor, "item"):
        return valor.item()
    if isinstance(valor, (set, frozenset)):
        return sorted(valor, key=repr)
    raise TypeError(f"Tipo de configuración no serializable: {type(valor).__name__}")


def _construir_preferencias() -> dict:
    claves = (
        "proy_nombre", "proy_mapeo", "proy_origen", "map_codigo", "map_descripcion",
        "map_grupo", "map_similar", "map_procedencia", "map_pais", "map_proveedor",
        "map_leadtime", "map_costo", "map_stock", "map_compra", "map_pendiente_despacho",
        "map_min_pedido_proveedor", "map_multiplo_proveedor", "map_precio_venta",
        "map_abc_sistema", "map_marca", "map_numero_interno", "map_fecha_llegada",
        "map_descripcion_en", "map_transito", "map_minimo", "map_maximo", "map_venta_prom",
        "map_prediccion", "map_tendencia", "map_sugerido", "map_fecha_venta",
        "map_unidades_venta", "map_unidad_medida", "map_ventas_ultimo", "map_ventas_actual",
        "bd_postgresql_host", "bd_postgresql_puerto", "bd_postgresql_nombre",
        "bd_postgresql_usuario", "bd_postgresql_extra", "bd_sql_server_host",
        "bd_sql_server_puerto", "bd_sql_server_nombre", "bd_sql_server_usuario",
        "bd_sql_server_extra", "bd_mysql_host", "bd_mysql_puerto", "bd_mysql_nombre",
        "bd_mysql_usuario", "bd_mysql_extra", "bd_oracle_host", "bd_oracle_puerto",
        "bd_oracle_nombre", "bd_oracle_usuario", "bd_oracle_extra", "cfg_empresa",
        "cfg_moneda", "cfg_fondo", "cfg_fondo_brillo", "cfg_leadtime", "cfg_seg", "cfg_servicio", "cfg_hist",
        "cfg_agrupar_codigos", "cfg_consolidar_equivalentes", "cfg_efectividad", "cfg_efectividad_min", "cfg_pendiente",
        "cfg_abc", "cfg_abc_base", "cfg_abc_origen", "cfg_transito_stock", "cfg_voz_mic", "cfg_voz_tts",
        "cfg_voz_auto", "cfg_voz_stream", "cfg_voz_idioma", "cfg_voz_voz", "cfg_voz_nombre", "cfg_voz_velocidad",
        "cfg_voz_tono", "cfg_voz_volumen",
        "integracion_plantillas", "integracion_historial",
    )
    datos = {clave: st.session_state.get(clave) for clave in claves}
    prefijos_dashboard = (
        "dash_fuente_", "dash_integrar_", "dash_llave_", "dash_map_",
        "dash_periodo_ventas", "dash_sql_", "dash_excel_hoja_", "espacio_", "vend_",
    )
    datos.update({
        clave: st.session_state[clave] for clave in st.session_state
        if clave.startswith(prefijos_dashboard)
    })
    return datos


def _persistir_preferencias(serializado: str) -> None:
    cliente = st.session_state.get("_supabase_cliente")
    usuario_id = st.session_state.get("_auth_usuario_id")
    empresa_id = st.session_state.get("_auth_empresa_id")
    if cliente is not None and usuario_id and empresa_id:
        consulta = cliente.table("preferencias_usuario").upsert({
            "usuario_id": usuario_id,
            "empresa_id": empresa_id,
            "preferencias": json.loads(serializado),
        }, on_conflict="usuario_id,empresa_id")
        metricas.medir_operacion(
            "supabase.guardar_preferencias", consulta.execute,
            llamada_supabase=True, remota=True,
        )
        return

    ARCHIVO_PERSISTENCIA.parent.mkdir(parents=True, exist_ok=True)
    temporal = ARCHIVO_PERSISTENCIA.with_suffix(".tmp")
    temporal.write_text(serializado, encoding="utf-8")
    temporal.replace(ARCHIVO_PERSISTENCIA)


def guardar_estado_persistente(inmediato: bool = False) -> None:
    """Persiste preferencias pequeñas; los datos tabulares permanecen en la sesión."""
    try:
        datos = _construir_preferencias()
        serializado = json.dumps(
            datos, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            default=_serializar_valor,
        )
        hash_actual = hashlib.sha256(serializado.encode("utf-8")).hexdigest()
        if hash_actual == st.session_state.get("_prefs_hash_guardado"):
            st.session_state["_prefs_pendientes"] = False
            return

        ahora = time.monotonic()
        ultimo_guardado = st.session_state.get("_prefs_ultimo_guardado_en")
        if (
            not inmediato
            and
            isinstance(ultimo_guardado, (int, float))
            and ahora - ultimo_guardado < INTERVALO_GUARDADO_PREFERENCIAS_SEGUNDOS
        ):
            st.session_state["_prefs_pendientes"] = True
            return

        st.session_state["_prefs_ultimo_guardado_en"] = ahora
        _persistir_preferencias(serializado)
        st.session_state["_prefs_hash_guardado"] = hash_actual
        st.session_state["_prefs_pendientes"] = False
        st.session_state.pop("error_persistencia", None)
    except Exception as exc:
        st.session_state["error_persistencia"] = str(exc)
        st.session_state["_prefs_pendientes"] = True


def iniciar_estado() -> None:
    if st.session_state.get("_estado_inicializado"):
        restaurado = {}
    else:
        restaurado = _restaurar_estado()
        st.session_state["_estado_inicializado"] = True
    # Descarta preferencias antiguas del selector de tema; el diseño claro es ahora fijo.
    restaurado.pop("ui_tema", None)
    st.session_state.pop("ui_tema", None)
    st.session_state.pop("ui_tema_widget", None)
    st.session_state.pop("_ui_tema_guardado", None)
    # Cambios de configuración/mapeo pedidos por Arex en el ciclo anterior: se aplican antes de dibujar widgets.
    pendientes = st.session_state.pop("arex_pendientes", None)
    if pendientes:
        for clave, valor in pendientes.items():
            st.session_state[clave] = valor
    for clave, valor in {
        "df": None,
        "df_fuentes": {},
        "archivo_nombre": None,
        "archivo_bytes": None,
        "hojas": [],
        "origen": None,        # "archivo" | "demo" | "sql" | None
        "error_carga": None,
        "uploader_n": 0,       # cambia para reiniciar el cargador de archivos
        "integracion_plantillas": [],
        "integracion_historial": [],
    }.items():
        st.session_state.setdefault(clave, restaurado.get(clave, valor))
    for clave, valor in restaurado.items():
        st.session_state.setdefault(clave, valor)
    st.session_state["cfg_hist"] = normalizar_meses_historico(st.session_state.get("cfg_hist"))
    st.session_state["cfg_efectividad_min"] = normalizar_porcentaje(
        st.session_state.get("cfg_efectividad_min")
    )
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
    if st.session_state.get("_prefs_pendientes"):
        ultimo_guardado = st.session_state.get("_prefs_ultimo_guardado_en")
        ahora = time.monotonic()
        if (
            not isinstance(ultimo_guardado, (int, float))
            or ahora - ultimo_guardado >= INTERVALO_GUARDADO_PREFERENCIAS_SEGUNDOS
        ):
            guardar_estado_persistente()
    leadtime = st.session_state.get("cfg_leadtime")
    if leadtime is None:
        leadtime = st.session_state.get("cfg_lt_local")
        if leadtime is None:
            leadtime = st.session_state.get("cfg_lt_int", 7)
    try:
        leadtime = min(max(int(float(leadtime)), 0), 365)
    except (TypeError, ValueError, OverflowError):
        leadtime = 7
    st.session_state["cfg_leadtime"] = leadtime
    if pendientes:
        parametros_proyectado = {
            "cfg_leadtime", "cfg_seg", "cfg_servicio", "cfg_hist", "cfg_agrupar_codigos",
            "cfg_consolidar_equivalentes",
            "cfg_efectividad", "cfg_efectividad_min",
            "cfg_pendiente", "cfg_transito_stock", "cfg_abc", "cfg_abc_base", "cfg_abc_origen",
        }
        if parametros_proyectado.intersection(pendientes):
            try:
                from ui.proyectado import recalcular_proyectado_actual
                recalcular_proyectado_actual()
            except Exception:
                pass
        guardar_estado_persistente()


def obtener_mapeo() -> dict[str, str | None]:
    """Rol -> columna asignada (None si no hay). Se guarda en los selectores de Configuraciones."""
    mapeo = {}
    for rol in ROLES:
        valor = st.session_state.get(f"map_{rol}", SIN_ASIGNAR)
        mapeo[rol] = None if valor == SIN_ASIGNAR else valor
    return mapeo


def _fijar_mapeo(mapeo: dict[str, str | None]) -> None:
    for rol in ROLES:
        st.session_state[f"map_{rol}"] = mapeo.get(rol) or SIN_ASIGNAR


def _reiniciar_vistas() -> None:
    for clave in (*CLAVES_FILTRO, "cols_vis", "busqueda"):
        st.session_state.pop(clave, None)


def _aplicar_df(df, nombre: str, origen: str, sql_refresh: dict | None = None) -> None:
    st.session_state["df"] = df
    st.session_state["archivo_nombre"] = nombre
    st.session_state["origen"] = origen
    if not origen.startswith("archivo"):
        st.session_state.pop("ultima_lectura_metricas", None)
    fuentes = st.session_state.get("df_fuentes")
    if not isinstance(fuentes, dict):
        fuentes = {}
        st.session_state["df_fuentes"] = fuentes
    if origen.startswith("sql:"):
        fuente = origen.split(":", 1)[1]
    else:
        fuente = "Excel / CSV"
    # La fuente activa y el registro de la misma fuente comparten el DataFrame;
    # así se evita mantener dos copias completas de archivos grandes en memoria.
    info = {"df": df, "nombre": nombre, "origen": origen}
    if sql_refresh:
        info["sql_refresh"] = dict(sql_refresh)
    fuentes[fuente] = info
    st.session_state["error_carga"] = None
    _fijar_mapeo(detectar_mapeo(list(df.columns)))
    _reiniciar_vistas()
    guardar_estado_persistente()


def aplicar_dataframe(df, nombre: str, origen: str = "sql", sql_refresh: dict | None = None) -> None:
    """Incorpora cualquier fuente externa al núcleo común de análisis."""
    from core.carga import limpiar
    df = limpiar(df)
    _aplicar_df(df, nombre, origen, sql_refresh)


def registrar_fuente(df, nombre: str, origen: str, clave: str | None = None,
                     sql_refresh: dict | None = None) -> str:
    """Guarda una hoja o tabla con nombre para seleccionarla después por categoría."""
    from core.carga import limpiar
    import pandas as pd

    if not isinstance(df, pd.DataFrame) or df.empty:
        raise ValueError("La fuente debe contener filas para registrarse en el Dashboard.")
    fuentes = st.session_state.get("df_fuentes")
    if not isinstance(fuentes, dict):
        fuentes = {}
        st.session_state["df_fuentes"] = fuentes
    identificador = clave or nombre
    info = {"df": limpiar(df), "nombre": nombre, "origen": origen}
    if sql_refresh:
        info["sql_refresh"] = dict(sql_refresh)
    fuentes[identificador] = info
    guardar_estado_persistente()
    return identificador


# --------------------------------------------------------------------- callbacks
def al_subir_archivo() -> None:
    archivo = st.session_state.get(f"uploader_{st.session_state.get('uploader_n', 0)}")
    if archivo is None:  # el usuario quitó el archivo con la "x"
        if st.session_state.get("origen") == "archivo":
            limpiar_datos()
        return
    try:
        contenido = archivo.getvalue()
        hojas = listar_hojas(contenido, archivo.name)
    except Exception as exc:  # archivo dañado o formato no soportado
        st.session_state["error_carga"] = f"No se pudo abrir el archivo: {exc}"
        return
    st.session_state.update(archivo_bytes=contenido, archivo_nombre=archivo.name, hojas=hojas, origen="archivo")
    if hojas:
        st.session_state["hoja_sel"] = hojas[0]
    else:
        st.session_state.pop("hoja_sel", None)
    st.session_state["fila_enc"] = 1
    releer_archivo()


def releer_archivo() -> None:
    """Vuelve a leer el archivo guardado con la hoja y la fila de encabezados elegidas."""
    try:
        metricas = {}
        with st.spinner("Leyendo y validando el archivo..."):
            contenido = st.session_state["archivo_bytes"]
            df = leer_archivo(
                contenido,
                st.session_state["archivo_nombre"],
                st.session_state.get("hoja_sel"),
                int(st.session_state.get("fila_enc", 1)),
                metricas=metricas,
            )
        metricas["tamano_archivo_bytes"] = len(contenido)
        if df.empty:
            raise ValueError("no hay filas de datos con esa hoja / fila de encabezados")
    except Exception as exc:
        st.session_state["error_carga"] = f"No se pudo leer el archivo: {exc}"
        return
    _aplicar_df(df, st.session_state["archivo_nombre"], "archivo")
    metricas["fuente"] = st.session_state["archivo_nombre"]
    st.session_state["ultima_lectura_metricas"] = metricas


def cargar_demo() -> None:
    st.session_state.update(archivo_bytes=None, hojas=[])
    st.session_state["uploader_n"] += 1  # descarta cualquier archivo pendiente en el cargador
    _aplicar_df(generar_demo(), "Datos de ejemplo", "demo")


def limpiar_datos() -> None:
    st.session_state.update(df=None, df_fuentes={}, archivo_nombre=None, archivo_bytes=None, hojas=[], origen=None,
                            error_carga=None)
    st.session_state.pop("ultima_lectura_metricas", None)
    st.session_state["uploader_n"] += 1
    _fijar_mapeo({})
    _reiniciar_vistas()
    guardar_estado_persistente()


def redetectar_mapeo() -> None:
    df = st.session_state.get("df")
    if df is not None:
        _fijar_mapeo(detectar_mapeo(list(df.columns)))
