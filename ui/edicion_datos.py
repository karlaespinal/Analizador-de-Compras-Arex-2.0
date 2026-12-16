"""Interfaz para preparar una copia de trabajo de archivos Excel y CSV."""
from __future__ import annotations

import hashlib
import re

import numpy as np
import pandas as pd
import streamlit as st
from streamlit.errors import StreamlitAPIException

from core.carga import exportar_excel
from core.edicion_arex import aplicar_plan_preparado, preparar_plan_edicion, solicitar_plan_edicion
from core.edicion_datos import (
    aplicar_resultado,
    concatenar_columnas,
    convertir_tipo,
    contar_columnas_vacias,
    contar_filas_vacias,
    deshacer_ultima,
    eliminar_columnas,
    eliminar_columnas_vacias,
    eliminar_duplicados,
    eliminar_filas_vacias,
    gestionar_nulos,
    iniciar_edicion,
    limpiar_espacios,
    publicar_para_proyectado,
    reiniciar_edicion,
    reemplazar_valores,
    renombrar_columna,
    separar_por_delimitador,
)
from ui.estilos import estado_vacio, mostrar_df, tarjeta, titulo_seccion

FILAS_POR_PAGINA = 500
MAX_FILAS_EXCEL = 50_000


def listar_fuentes_compatibles(fuentes: dict) -> list[tuple[str, dict]]:
    """Limita el selector a DataFrames procedentes de una carga Excel/CSV."""
    compatibles = []
    for clave, info in (fuentes or {}).items():
        if not isinstance(info, dict) or not str(info.get("origen", "")).casefold().startswith("archivo"):
            continue
        if isinstance(info.get("df"), pd.DataFrame):
            compatibles.append((str(clave), info))
    return sorted(compatibles, key=lambda par: str(par[1].get("nombre") or par[0]).casefold())


def _sufijo(*valores) -> str:
    return hashlib.sha1(repr(valores).encode("utf-8")).hexdigest()[:10]


def _tamano_legible(tamano: int | None) -> str:
    if tamano is None:
        return "No disponible"
    valor = max(0, int(tamano))
    for unidad in ("B", "KB", "MB", "GB"):
        if valor < 1024 or unidad == "GB":
            return f"{valor:.1f} {unidad}" if unidad != "B" else f"{valor:,} B"
        valor /= 1024
    return "No disponible"


def _metadatos_fuente(clave: str, info: dict) -> tuple[str | None, int | None]:
    estado = st.session_state
    hoja = info.get("hoja")
    if not hoja and clave == "Excel / CSV":
        hoja = estado.get("hoja_sel")
    tamano = info.get("tamano_archivo_bytes")
    metricas = estado.get("ultima_lectura_metricas")
    if (tamano is None and clave == "Excel / CSV" and isinstance(metricas, dict)
            and metricas.get("fuente") == info.get("nombre")):
        tamano = metricas.get("tamano_archivo_bytes")
    if tamano is None and clave == "Excel / CSV":
        contenido = estado.get("archivo_bytes")
        if estado.get("archivo_nombre") == info.get("nombre") and isinstance(contenido, bytes):
            tamano = len(contenido)
    try:
        tamano = None if tamano is None else int(tamano)
    except (TypeError, ValueError, OverflowError):
        tamano = None
    return (None if hoja is None else str(hoja), tamano)


def _aplicar(resultado) -> None:
    try:
        aplicar_resultado(st.session_state, resultado)
        st.session_state.pop("_edicion_conversion_previa", None)
        st.session_state.pop("_edicion_duplicados_previa", None)
        st.session_state.pop("_edicion_vacios_previa", None)
        st.toast(resultado.resumen, icon="✅")
        _rerun_editor()
    except Exception as exc:
        st.error(f"No se pudo aplicar la transformación: {exc}")


def _rerun_editor() -> None:
    try:
        st.rerun(scope="fragment")
    except StreamlitAPIException:
        st.rerun()


def _columna(df: pd.DataFrame, etiqueta: str, key: str):
    return st.selectbox(etiqueta, list(df.columns), key=key, format_func=lambda valor: str(valor))


def _valor_para_columna(serie: pd.Series, texto: str):
    if pd.api.types.is_bool_dtype(serie.dtype):
        valores = {"true": True, "verdadero": True, "1": True, "false": False, "falso": False, "0": False}
        normalizado = str(texto).strip().casefold()
        if normalizado not in valores:
            raise ValueError("Para una columna lógica, indica true/false o verdadero/falso.")
        return valores[normalizado]
    if pd.api.types.is_integer_dtype(serie.dtype) or pd.api.types.is_float_dtype(serie.dtype):
        valor = pd.to_numeric(texto, errors="raise")
        if pd.api.types.is_integer_dtype(serie.dtype):
            if not np.isfinite(float(valor)) or not float(valor).is_integer():
                raise ValueError("El valor debe ser un número entero para esa columna.")
            return int(valor)
        return float(valor)
    if pd.api.types.is_datetime64_any_dtype(serie.dtype):
        return pd.to_datetime(texto, errors="raise")
    return texto


def _mostrar_resultado_conversion(df: pd.DataFrame, resultado) -> None:
    st.info(resultado.resumen)
    st.caption("La vista previa se limita a 20 filas; el conteo de conversiones cubre toda la columna.")
    muestra = pd.DataFrame({
        "Valor original": df[resultado.columnas_afectadas[0]].head(20),
        "Resultado": resultado.df[resultado.columnas_afectadas[0]].head(20),
    })
    mostrar_df(muestra, hide_index=True)


def _funciones_avanzadas(df: pd.DataFrame, version: int) -> None:
    columnas = list(df.columns)
    if not columnas:
        st.warning("No hay columnas disponibles para editar.")
        return
    opciones = [
        "Separar por delimitador", "Convertir tipo de dato", "Concatenar columnas",
        "Eliminar duplicados", "Limpiar espacios", "Eliminar filas vacías",
        "Eliminar columnas vacías", "Reemplazar valores", "Eliminar columnas",
        "Renombrar columna", "Gestionar valores nulos",
    ]
    with st.popover("⚙️ Funciones Avanzadas"):
        operacion = st.selectbox("Selecciona una operación", opciones, key=f"edicion_operacion_{version}")
        if operacion == "Separar por delimitador":
            columna = _columna(df, "Columna de origen", f"edicion_separar_columna_{version}")
            delimitadores = {
                "Coma": ",", "Punto y coma": ";", "Guion": "-", "Guion bajo": "_",
                "Espacio": " ", "Barra diagonal": "/", "Personalizado": "",
            }
            tipo_delimitador = st.selectbox(
                "Delimitador", list(delimitadores), key=f"edicion_delimitador_tipo_{version}"
            )
            delimitador = delimitadores[tipo_delimitador]
            if tipo_delimitador == "Personalizado":
                delimitador = st.text_input("Delimitador personalizado", key=f"edicion_delimitador_custom_{version}")
            max_divisiones = int(st.number_input(
                "Máximo de divisiones (0 = sin límite)", min_value=0, max_value=100,
                value=0, step=1, key=f"edicion_max_divisiones_{version}",
            ))
            conservar = st.checkbox("Conservar la columna original", value=True, key=f"edicion_conservar_origen_{version}")
            vacios_nulos = st.checkbox("Tratar las partes vacías como nulas", key=f"edicion_partes_vacias_{version}")
            if delimitador:
                firma = (version, str(columna), delimitador, max_divisiones)
                cache = st.session_state.setdefault("_edicion_conteo_split", {})
                if firma not in cache:
                    conteos = df[columna].astype("string").str.count(re.escape(delimitador))
                    cantidad = int(conteos.max()) if not conteos.empty and conteos.notna().any() else 0
                    cache[firma] = min(cantidad, max_divisiones) if max_divisiones else cantidad
                    if len(cache) > 8:
                        cache.pop(next(iter(cache)))
                cantidad_partes = max(1, int(cache[firma]) + 1)
                nombres_base = [f"{columna}_{i + 1}" for i in range(cantidad_partes)]
                llave = _sufijo(firma)
                nombres_texto = st.text_input(
                    "Nombres de las columnas nuevas (separados por coma)",
                    value=", ".join(nombres_base), key=f"edicion_nombres_split_{llave}",
                )
                nombres = [nombre.strip() for nombre in nombres_texto.split(",")]
                muestra = df[columna].head(12).astype("string").str.split(
                    delimitador, n=max_divisiones or -1, expand=True, regex=False,
                )
                nombres_validos = len(nombres) == cantidad_partes and all(nombres)
                if nombres_validos:
                    muestra.columns = nombres[:muestra.shape[1]]
                    with st.expander("Vista previa de separación", expanded=False):
                        vista = pd.concat([df[[columna]].head(12), muestra], axis=1)
                        mostrar_df(vista, hide_index=True)
                else:
                    st.error(f"Indica exactamente {cantidad_partes} nombres distintos de columna.")
                confirmar = True
                if not conservar:
                    confirmar = st.checkbox(
                        "Confirmo eliminar la columna original al aplicar",
                        key=f"edicion_confirmar_split_{llave}",
                    )
                if st.button(
                    "Aplicar separación", key=f"edicion_aplicar_split_{llave}",
                    disabled=not confirmar or not delimitador or not nombres_validos,
                ):
                    try:
                        resultado = separar_por_delimitador(
                            df, columna, delimitador, max_divisiones or None, nombres,
                            conservar, vacios_nulos,
                        )
                        _aplicar(resultado)
                    except Exception as exc:
                        st.error(str(exc))
            else:
                st.info("Indica un delimitador para preparar la vista previa.")

        elif operacion == "Convertir tipo de dato":
            columna = _columna(df, "Columna", f"edicion_convertir_columna_{version}")
            tipo = st.selectbox(
                "Tipo destino", ["Texto", "Número entero", "Número decimal", "Fecha", "Fecha y hora", "Detección automática"],
                key=f"edicion_tipo_destino_{version}",
            )
            formato = st.text_input("Formato de fecha (opcional, p. ej. %d/%m/%Y)", key=f"edicion_formato_fecha_{version}")
            c_decimal, c_miles = st.columns(2)
            decimal = c_decimal.selectbox("Separador decimal", [".", ","], key=f"edicion_decimal_{version}")
            miles_label = c_miles.selectbox(
                "Separador de miles", ["Coma", "Punto", "Espacio", "Apóstrofo", "Ninguno"],
                key=f"edicion_miles_{version}",
            )
            miles = {"Coma": ",", "Punto": ".", "Espacio": " ", "Apóstrofo": "'", "Ninguno": None}[miles_label]
            firma = (version, str(columna), tipo, formato, decimal, miles)
            llave = _sufijo(firma)
            if st.button("Previsualizar conversión", key=f"edicion_previsualizar_conversion_{llave}"):
                try:
                    resultado = convertir_tipo(
                        df, columna, tipo, formato or None, decimal, miles,
                    )
                    st.session_state["_edicion_conversion_previa"] = (firma, resultado)
                except Exception as exc:
                    st.error(str(exc))
            previa = st.session_state.get("_edicion_conversion_previa")
            if previa and previa[0] == firma:
                resultado = previa[1]
                _mostrar_resultado_conversion(df, resultado)
                confirmar = resultado.valores_invalidos == 0
                if resultado.valores_invalidos:
                    st.warning(
                        f"{resultado.valores_invalidos:,} valores no se pudieron convertir y quedarán vacíos. "
                        "Confirma explícitamente si deseas continuar."
                    )
                    confirmar = st.checkbox(
                        "Confirmo aplicar la conversión dejando los inválidos como nulos",
                        key=f"edicion_confirmar_conversion_{llave}",
                    )
                if st.button(
                    "Aplicar conversión", key=f"edicion_aplicar_conversion_{llave}", disabled=not confirmar,
                ):
                    _aplicar(resultado)
            elif previa:
                st.session_state.pop("_edicion_conversion_previa", None)

        elif operacion == "Concatenar columnas":
            if len(columnas) < 2:
                st.warning("Se necesitan al menos dos columnas para concatenar.")
            else:
                cantidad = int(st.number_input(
                    "Cantidad de columnas", min_value=2, max_value=len(columnas), value=2,
                    step=1, key=f"edicion_concat_cantidad_{version}",
                ))
                seleccionadas = [
                    st.selectbox(
                        f"Columna {indice + 1}", columnas,
                        key=f"edicion_concat_columna_{indice}_{version}",
                        format_func=lambda valor: str(valor),
                    )
                    for indice in range(cantidad)
                ]
                modo = st.selectbox(
                    "Separador", ["Espacio", "Sin separador", "Personalizado"],
                    key=f"edicion_concat_separador_{version}",
                )
                separador = {"Espacio": " ", "Sin separador": "", "Personalizado": ""}[modo]
                if modo == "Personalizado":
                    separador = st.text_input("Delimitador personalizado", key=f"edicion_concat_custom_{version}")
                nombre = st.text_input("Nombre de la nueva columna", key=f"edicion_concat_nombre_{version}")
                omitir = st.checkbox("Omitir celdas vacías y nulas", value=True, key=f"edicion_concat_omitir_{version}")
                sobrescribir = st.checkbox("Sobrescribir si ya existe ese nombre", key=f"edicion_concat_sobrescribir_{version}")
                if st.button("Vista previa de concatenación", key=f"edicion_concat_preview_{version}"):
                    try:
                        resultado = concatenar_columnas(
                            df.head(12), seleccionadas, nombre or "Resultado", separador, omitir, True,
                        )
                        mostrar_df(resultado.df, hide_index=True)
                    except Exception as exc:
                        st.error(str(exc))
                if st.button("Aplicar concatenación", key=f"edicion_aplicar_concat_{version}"):
                    try:
                        _aplicar(concatenar_columnas(df, seleccionadas, nombre, separador, omitir, sobrescribir))
                    except Exception as exc:
                        st.error(str(exc))

        elif operacion == "Eliminar duplicados":
            criterio = st.selectbox(
                "Comparar por", ["Todas las columnas", "Columnas seleccionadas"],
                key=f"edicion_dedupe_criterio_{version}",
            )
            elegidas = None
            if criterio == "Columnas seleccionadas":
                elegidas = st.multiselect("Columnas clave", columnas, key=f"edicion_dedupe_columnas_{version}")
            retener_label = st.selectbox(
                "Tratamiento", ["Conservar primera aparición", "Conservar última aparición", "Eliminar todas las repeticiones"],
                key=f"edicion_dedupe_retener_{version}",
            )
            retener = {
                "Conservar primera aparición": "first", "Conservar última aparición": "last",
                "Eliminar todas las repeticiones": False,
            }[retener_label]
            firma = (version, tuple(elegidas or []), retener_label, criterio)
            llave = _sufijo(firma)
            if st.button("Contar duplicados", key=f"edicion_contar_duplicados_{llave}"):
                if criterio == "Columnas seleccionadas" and not elegidas:
                    st.error("Selecciona al menos una columna clave.")
                else:
                    mascara = df.duplicated(subset=elegidas, keep=retener)
                    st.session_state["_edicion_duplicados_previa"] = (firma, int(mascara.sum()))
            previa = st.session_state.get("_edicion_duplicados_previa")
            if previa and previa[0] == firma:
                cantidad = previa[1]
                st.info(f"Se eliminarían {cantidad:,} filas.")
                confirmar = st.checkbox(
                    "Confirmo eliminar las filas duplicadas", key=f"edicion_confirmar_duplicados_{llave}",
                )
                if st.button(
                    "Eliminar duplicados", key=f"edicion_aplicar_duplicados_{llave}",
                    disabled=not confirmar or cantidad == 0,
                ):
                    _aplicar(eliminar_duplicados(df, elegidas, retener))
            elif previa:
                st.session_state.pop("_edicion_duplicados_previa", None)

        elif operacion == "Limpiar espacios":
            seleccionadas = st.multiselect(
                "Columnas de texto (vacío = todas)", columnas, key=f"edicion_limpiar_columnas_{version}"
            )
            normalizar = st.checkbox(
                "Normalizar espacios repetidos", value=True, key=f"edicion_limpiar_repetidos_{version}"
            )
            if st.button("Limpiar espacios", key=f"edicion_aplicar_espacios_{version}"):
                _aplicar(limpiar_espacios(df, seleccionadas or None, normalizar))

        elif operacion in {"Eliminar filas vacías", "Eliminar columnas vacías"}:
            firma = (version, operacion)
            llave = _sufijo(firma)
            if st.button("Contar elementos vacíos", key=f"edicion_contar_vacios_{llave}"):
                if operacion == "Eliminar filas vacías":
                    cantidad = contar_filas_vacias(df)
                else:
                    cantidad = len(contar_columnas_vacias(df))
                st.session_state["_edicion_vacios_previa"] = (firma, cantidad)
            previa = st.session_state.get("_edicion_vacios_previa")
            if previa and previa[0] == firma:
                cantidad = previa[1]
                st.info(f"Se eliminarían {cantidad:,} {('filas' if operacion == 'Eliminar filas vacías' else 'columnas')}.")
                confirmar = st.checkbox("Confirmo la eliminación", key=f"edicion_confirmar_vacios_{llave}")
                if st.button(
                    "Aplicar eliminación", key=f"edicion_aplicar_vacios_{llave}",
                    disabled=not confirmar or cantidad == 0,
                ):
                    try:
                        resultado = eliminar_filas_vacias(df) if operacion == "Eliminar filas vacías" else eliminar_columnas_vacias(df)
                        _aplicar(resultado)
                    except Exception as exc:
                        st.error(str(exc))
            elif previa:
                st.session_state.pop("_edicion_vacios_previa", None)

        elif operacion == "Reemplazar valores":
            seleccionadas = st.multiselect("Columnas", columnas, key=f"edicion_reemplazo_columnas_{version}")
            anterior = st.text_input("Valor que se reemplazará", key=f"edicion_reemplazo_anterior_{version}")
            nuevo = st.text_input("Valor nuevo", key=f"edicion_reemplazo_nuevo_{version}")
            if st.button("Aplicar reemplazo", key=f"edicion_aplicar_reemplazo_{version}"):
                try:
                    valores_anteriores = {columna: _valor_para_columna(df[columna], anterior) for columna in seleccionadas}
                    valores_nuevos = {columna: _valor_para_columna(df[columna], nuevo) for columna in seleccionadas}
                    _aplicar(reemplazar_valores(df, seleccionadas, valores_anteriores, valores_nuevos))
                except Exception as exc:
                    st.error(str(exc))

        elif operacion == "Eliminar columnas":
            seleccionadas = st.multiselect("Columnas a eliminar", columnas, key=f"edicion_drop_columnas_{version}")
            confirmar = st.checkbox("Confirmo eliminar las columnas seleccionadas", key=f"edicion_confirmar_drop_{version}")
            if st.button(
                "Eliminar columnas", key=f"edicion_aplicar_drop_{version}",
                disabled=not confirmar or not seleccionadas or len(seleccionadas) >= len(columnas),
            ):
                try:
                    _aplicar(eliminar_columnas(df, seleccionadas))
                except Exception as exc:
                    st.error(str(exc))

        elif operacion == "Renombrar columna":
            columna = _columna(df, "Columna", f"edicion_renombrar_columna_{version}")
            nombre = st.text_input("Nuevo nombre", key=f"edicion_renombrar_nombre_{version}")
            reemplazar = st.checkbox("Reemplazar una columna existente con ese nombre", key=f"edicion_renombrar_sobrescribir_{version}")
            if st.button("Renombrar", key=f"edicion_aplicar_renombrar_{version}"):
                try:
                    _aplicar(renombrar_columna(df, columna, nombre, reemplazar))
                except Exception as exc:
                    st.error(str(exc))

        elif operacion == "Gestionar valores nulos":
            seleccionadas = st.multiselect("Columnas", columnas, key=f"edicion_nulos_columnas_{version}")
            estrategia_label = st.selectbox(
                "Acción", ["Eliminar filas con nulos", "Rellenar con un valor", "Rellenar hacia adelante", "Rellenar hacia atrás"],
                key=f"edicion_nulos_estrategia_{version}",
            )
            estrategia = {
                "Eliminar filas con nulos": "eliminar_filas", "Rellenar con un valor": "rellenar",
                "Rellenar hacia adelante": "adelante", "Rellenar hacia atrás": "atras",
            }[estrategia_label]
            relleno = st.text_input("Valor de relleno", key=f"edicion_nulos_valor_{version}") if estrategia == "rellenar" else ""
            confirmar = True
            if estrategia == "eliminar_filas":
                confirmar = st.checkbox("Confirmo eliminar filas que contengan nulos", key=f"edicion_nulos_confirmar_{version}")
            if st.button(
                "Aplicar gestión de nulos", key=f"edicion_aplicar_nulos_{version}",
                disabled=not seleccionadas or not confirmar,
            ):
                try:
                    valor = {
                        columna: _valor_para_columna(df[columna], relleno)
                        for columna in seleccionadas
                    } if estrategia == "rellenar" else relleno
                    _aplicar(gestionar_nulos(df, seleccionadas, estrategia, valor))
                except Exception as exc:
                    st.error(str(exc))


def _buscar(df: pd.DataFrame, texto: str, version: int) -> np.ndarray | None:
    if not texto:
        return None
    cache = st.session_state.get("_edicion_busquedas")
    if not isinstance(cache, dict) or cache.get("version") != version:
        cache = {"version": version, "resultados": {}}
        st.session_state["_edicion_busquedas"] = cache
    resultados = cache["resultados"]
    if texto in resultados:
        return resultados[texto]
    mascara = np.zeros(len(df), dtype=bool)
    for posicion in range(len(df.columns)):
        coincidencias = df.iloc[:, posicion].astype("string").str.contains(
            texto, case=False, na=False, regex=False,
        )
        mascara |= coincidencias.to_numpy(dtype=bool)
    indices = np.flatnonzero(mascara)
    resultados[texto] = indices
    while len(resultados) > 5:
        resultados.pop(next(iter(resultados)))
    return indices


def _nombres_para_vista(columnas) -> list[str]:
    vistos = {}
    nombres = []
    for columna in columnas:
        base = str(columna)
        vistos[base] = vistos.get(base, 0) + 1
        nombre = base if vistos[base] == 1 else f"{base} ({vistos[base]})"
        while nombre in nombres:
            vistos[base] += 1
            nombre = f"{base} ({vistos[base]})"
        nombres.append(nombre)
    return nombres


def _asistente_edicion(df: pd.DataFrame, version: int) -> None:
    with tarjeta("edicion_asistente_arex"):
        titulo_seccion(
            "Asistente Arex · Edición inteligente",
            "Arex propone operaciones permitidas sobre la copia temporal; no ejecuta código ni modifica los datos generales.",
        )
        st.caption(
            "Al consultar Gemini se envían los nombres/tipos de hasta 40 columnas y hasta 3 valores de muestra "
            "por columna (máximo 120 caracteres por valor), no el DataFrame completo."
        )
        modo_etiqueta = st.radio(
            "Modalidad", ["Solo recomendar", "Preparar cambios para aplicar"],
            horizontal=True, key=f"edicion_arex_modo_{version}",
        )
        modo = "recomendar" if modo_etiqueta == "Solo recomendar" else "aplicar"
        instruccion = st.text_area(
            "¿Qué deseas revisar o transformar?", max_chars=2000,
            key=f"edicion_arex_instruccion_{version}",
            placeholder="Ej.: Separa Código de fabricante por guiones y conserva la columna original.",
        )
        firma = (version, instruccion.strip(), modo)
        if st.button(
            "Consultar a Arex", key=f"edicion_arex_consultar_{version}",
            disabled=not instruccion.strip(),
        ):
            try:
                plan = solicitar_plan_edicion(instruccion, df, modo)
                resultado = {"firma": firma, "plan": plan, "df_final": None, "registros": []}
                if modo == "aplicar" and not plan["necesita_aclaracion"] and plan["transformaciones"]:
                    resultado["df_final"], resultado["registros"] = preparar_plan_edicion(df, plan)
                st.session_state["_edicion_arex_plan"] = resultado
            except Exception as exc:
                st.session_state.pop("_edicion_arex_plan", None)
                st.error(f"No se pudo preparar la respuesta de Arex: {exc}")

        resultado = st.session_state.get("_edicion_arex_plan")
        if not isinstance(resultado, dict):
            return
        if resultado.get("firma") != firma:
            st.session_state.pop("_edicion_arex_plan", None)
            return
        plan = resultado["plan"]
        if plan["respuesta"]:
            st.write(plan["respuesta"])
        if plan["necesita_aclaracion"]:
            st.info(plan["pregunta_aclaracion"] or "Arex necesita más información antes de sugerir una transformación.")
            return
        transformaciones = plan["transformaciones"]
        if not transformaciones:
            st.caption("No hay operaciones para aplicar; revisa la recomendación de Arex.")
            return
        st.markdown("**Operaciones propuestas**")
        if resultado["registros"]:
            for registro in resultado["registros"]:
                st.write(f"• {registro['resultado']}")
        else:
            for operacion in transformaciones:
                st.write(f"• {operacion.get('tipo', 'Transformación')}")
        if modo != "aplicar":
            st.caption("Esta modalidad solo recomienda; no cambia la copia de trabajo.")
            return
        registros = resultado["registros"]
        requiere_confirmacion = any(registro.get("requiere_confirmacion") for registro in registros)
        confirmado = True
        if requiere_confirmacion:
            st.warning("El plan incluye cambios destructivos o valores no convertibles; verifica el resumen antes de continuar.")
            confirmado = st.checkbox(
                "Confirmo aplicar todas las operaciones propuestas",
                key=f"edicion_arex_confirmar_{_sufijo(firma)}",
            )
        if st.button(
            "Aplicar plan a la copia de trabajo",
            key=f"edicion_arex_aplicar_{_sufijo(firma)}",
            disabled=not confirmado or resultado.get("df_final") is None,
        ):
            try:
                aplicar_plan_preparado(st.session_state, resultado["df_final"], registros)
                st.session_state.pop("_edicion_arex_plan", None)
                st.toast("Plan de Arex aplicado a la copia de trabajo.", icon="✅")
                _rerun_editor()
            except Exception as exc:
                st.error(f"No se pudo aplicar el plan: {exc}")


def _vista_datos(df: pd.DataFrame, version: int) -> None:
    with tarjeta("edicion_vista_trabajo"):
        titulo_seccion("Hoja de trabajo", "Vista paginada; el archivo y la fuente originales permanecen intactos.")
        columnas_duplicadas = bool(df.columns.has_duplicates)
        c_busqueda, c_columnas = st.columns([1.2, 2], gap="medium")
        texto = c_busqueda.text_input("Buscar", key=f"edicion_buscar_{version}", placeholder="Buscar en todas las columnas…")
        opciones = list(df.columns)
        visibles = []
        if columnas_duplicadas:
            c_columnas.caption("Selección de columnas deshabilitada: hay encabezados repetidos.")
        else:
            key_columnas = f"edicion_columnas_visibles_{version}"
            visibles = c_columnas.multiselect(
                "Columnas visibles (vacío = todas)", opciones, key=key_columnas,
                format_func=lambda valor: str(valor),
            )
        indices = _buscar(df, texto, version)
        total = len(df) if indices is None else len(indices)
        cache_key = f"edicion_pagina_{version}"
        tamano = st.selectbox("Filas por página", [100, FILAS_POR_PAGINA, 1000], index=1, key=f"edicion_tamano_{version}")
        paginas = max(1, (total + int(tamano) - 1) // int(tamano))
        pagina = int(st.number_input(
            "Página", min_value=1, max_value=paginas, value=min(int(st.session_state.get(cache_key, 1)), paginas),
            step=1, key=cache_key,
        ))
        inicio = (pagina - 1) * int(tamano)
        fin = min(inicio + int(tamano), total)
        indices_pagina = None if indices is None else indices[inicio:fin]
        vista = df.iloc[inicio:fin] if indices_pagina is None else df.iloc[indices_pagina]
        if visibles:
            vista = vista.loc[:, visibles]
        if columnas_duplicadas:
            vista = vista.copy()
            vista.columns = _nombres_para_vista(vista.columns)
        st.caption(
            f"Mostrando filas {inicio + 1 if total else 0:,}–{fin:,} de {total:,} filtradas "
            f"({len(df):,} totales) · {vista.shape[1]:,} columnas visibles"
        )
        mostrar_df(vista, hide_index=True, height=560)
        c_csv, c_excel, _ = st.columns([1, 1, 2])
        c_csv.download_button(
            "Descargar CSV trabajado", lambda: df.to_csv(index=False).encode("utf-8-sig"),
            file_name="datos_editados.csv", mime="text/csv", key=f"edicion_descargar_csv_{version}",
            on_click="ignore",
        )
        if len(df) <= MAX_FILAS_EXCEL:
            c_excel.download_button(
                "Descargar Excel trabajado", lambda: exportar_excel(df, "Datos editados"),
                file_name="datos_editados.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"edicion_descargar_excel_{version}", on_click="ignore",
            )
        else:
            c_excel.caption("Para este volumen, descarga CSV; la exportación Excel se limita a 50.000 filas.")


def render() -> None:
    """Renderiza el editor dentro de Datos lineal → Excel / CSV."""
    fuentes = listar_fuentes_compatibles(st.session_state.get("df_fuentes") or {})
    if not fuentes:
        with tarjeta("edicion_sin_fuentes"):
            estado_vacio(
                "🧹", "No hay archivos para editar",
                "Primero importa un archivo Excel o CSV desde Datos lineal → Excel / CSV → Carga individual.",
            )
        return

    claves = [clave for clave, _ in fuentes]
    nombres = {clave: str(info.get("nombre") or clave) for clave, info in fuentes}
    actual = st.session_state.get("edicion_fuente_actual")
    indice = claves.index(actual) if actual in claves else 0
    if st.session_state.get("edicion_fuente_selector") not in claves:
        st.session_state["edicion_fuente_selector"] = claves[indice]
    seleccion = st.selectbox(
        "Archivo Excel / CSV", claves, index=indice,
        format_func=lambda clave: nombres.get(clave, clave), key="edicion_fuente_selector",
    )
    info = dict(next(info for clave, info in fuentes if clave == seleccion))
    df_original = info["df"]
    iniciar_edicion(st.session_state, seleccion, nombres[seleccion], df_original)
    df = st.session_state["edicion_df_trabajo"]
    version = int(st.session_state.get("edicion_version", 0))
    hoja, tamano_archivo = _metadatos_fuente(seleccion, info)

    with tarjeta("edicion_resumen_fuente"):
        titulo_seccion("Edición de Datos", "Limpia y prepara una copia de trabajo para analizarla sin alterar el origen.")
        st.write(f"**Archivo:** {nombres[seleccion]}")
        metricas = st.columns(4)
        metricas[0].metric("Hoja", hoja or "No aplica / no disponible")
        metricas[1].metric("Filas", f"{len(df):,}")
        metricas[2].metric("Columnas", f"{len(df.columns):,}")
        metricas[3].metric("Tamaño original", _tamano_legible(tamano_archivo))
        if st.session_state.get("edicion_cambios_pendientes"):
            st.warning("Hay cambios pendientes en la copia de trabajo; el archivo original no se ha modificado.")
        else:
            st.success("Copia de trabajo lista; todavía no hay transformaciones aplicadas.")
        c_deshacer, c_reiniciar, c_proyectado = st.columns([1, 1, 1.5])
        if c_deshacer.button(
            "↩️ Deshacer última operación", key=f"edicion_deshacer_{version}",
            disabled=not st.session_state.get("edicion_historial"),
        ):
            deshacer_ultima(st.session_state)
            _rerun_editor()
        with c_reiniciar.popover("Reiniciar edición"):
            confirmar_reinicio = st.checkbox("Confirmo descartar todos los cambios", key=f"edicion_confirmar_reinicio_{version}")
            if st.button("Restaurar desde el original", key=f"edicion_reiniciar_{version}", disabled=not confirmar_reinicio):
                reiniciar_edicion(st.session_state)
                _rerun_editor()
        if c_proyectado.button("Enviar a Proyectado", key=f"edicion_enviar_proyectado_{version}", disabled=df.empty or not len(df.columns)):
            try:
                publicar_para_proyectado(st.session_state)
                st.rerun(scope="app")
            except Exception as exc:
                st.error(f"No se pudo preparar Proyectado: {exc}")

    columnas_duplicadas = bool(df.columns.has_duplicates)
    if columnas_duplicadas:
        st.warning(
            "Esta hoja contiene encabezados duplicados. Puedes revisar y descargar los datos, "
            "pero las transformaciones quedan deshabilitadas para evitar editar una columna ambigua. "
            "Corrige esos encabezados en el archivo y vuelve a importarlo."
        )
    else:
        _funciones_avanzadas(df, version)
    _vista_datos(df, version)
    if not columnas_duplicadas:
        _asistente_edicion(df, version)

    historial = st.session_state.get("edicion_historial") or []
    with tarjeta("edicion_historial_tarjeta"):
        titulo_seccion("Historial de transformaciones", "Últimas operaciones en esta sesión; deshacer restaura la versión anterior.")
        if historial:
            vista_historial = pd.DataFrame([
                {
                    "Fecha y hora": registro.get("fecha"),
                    "Operación": registro.get("operacion"),
                    "Columnas afectadas": ", ".join(registro.get("columnas", [])),
                    "Filas afectadas": registro.get("filas_afectadas", 0),
                    "Resultado": registro.get("resultado"),
                }
                for registro in reversed(historial)
            ])
            mostrar_df(vista_historial, hide_index=True)
        else:
            st.caption("Todavía no se han aplicado operaciones.")