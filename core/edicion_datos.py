"""Transformaciones seguras y estado de sesión para Edición de Datos."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any

import numpy as np
import pandas as pd

MAX_HISTORIAL = 100
# Un único snapshot anterior basta para la acción «Deshacer» y limita la memoria extra.
MAX_DESHACER = 1
CLAVE_FUENTE_EDITADA = "Datos editados"


@dataclass(frozen=True)
class ResultadoEdicion:
    df: pd.DataFrame
    operacion: str
    columnas_afectadas: tuple[str, ...]
    filas_afectadas: int
    resumen: str
    conversiones_exitosas: int | None = None
    valores_invalidos: int | None = None
    detalles: dict[str, Any] = field(default_factory=dict)


def _columna_unica(df: pd.DataFrame, columna: str) -> pd.Series:
    if columna not in df.columns:
        raise ValueError(f"No existe la columna «{columna}».")
    if list(df.columns).count(columna) != 1:
        raise ValueError(f"La columna «{columna}» aparece más de una vez; renómbrala antes de editarla.")
    return df[columna]


def _validar_dataframe(df: pd.DataFrame) -> None:
    if not isinstance(df, pd.DataFrame):
        raise TypeError("La operación requiere un DataFrame.")


def _es_columna_texto(serie: pd.Series) -> bool:
    return pd.api.types.is_object_dtype(serie.dtype) or pd.api.types.is_string_dtype(serie.dtype)


def contar_filas_vacias(df: pd.DataFrame) -> int:
    _validar_dataframe(df)
    vacias = df.isna()
    for columna in df.columns:
        if _es_columna_texto(df[columna]):
            vacias[columna] |= df[columna].astype("string").str.strip().eq("").fillna(False)
    return int(vacias.all(axis=1).sum())


def contar_columnas_vacias(df: pd.DataFrame) -> list:
    _validar_dataframe(df)
    vacias = df.isna()
    for columna in df.columns:
        if _es_columna_texto(df[columna]):
            vacias[columna] |= df[columna].astype("string").str.strip().eq("").fillna(False)
    return [columna for columna in df.columns if bool(vacias[columna].all())]


def _resultado(
    df: pd.DataFrame,
    operacion: str,
    columnas: tuple[str, ...] | list[str],
    filas: int,
    resumen: str,
    **detalles,
) -> ResultadoEdicion:
    _validar_dataframe(df)
    return ResultadoEdicion(
        df=df,
        operacion=operacion,
        columnas_afectadas=tuple(map(str, columnas)),
        filas_afectadas=max(0, int(filas)),
        resumen=resumen,
        **detalles,
    )


def separar_por_delimitador(
    df: pd.DataFrame,
    columna: str,
    delimitador: str,
    max_divisiones: int | None = None,
    nombres: list[str] | None = None,
    conservar_original: bool = True,
    vacios_como_nulos: bool = False,
) -> ResultadoEdicion:
    """Separa una columna sin alterar la entrada y añade columnas contiguas."""
    _validar_dataframe(df)
    serie = _columna_unica(df, columna)
    if not delimitador:
        raise ValueError("El delimitador no puede estar vacío.")
    if max_divisiones is not None and int(max_divisiones) < 1:
        raise ValueError("La cantidad de divisiones debe ser al menos 1.")

    limite = -1 if max_divisiones is None else int(max_divisiones)
    partes = serie.astype("string").str.split(delimitador, n=limite, expand=True, regex=False)
    if partes.shape[1] == 0:
        partes = pd.DataFrame(index=df.index)
    if nombres is None:
        nombres = [f"{columna}_{indice + 1}" for indice in range(partes.shape[1])]
    if len(nombres) != partes.shape[1]:
        raise ValueError(f"Se requieren {partes.shape[1]} nombres para las nuevas columnas.")
    if any(not str(nombre).strip() for nombre in nombres):
        raise ValueError("Los nombres de columna no pueden estar vacíos.")
    if len(set(nombres)) != len(nombres):
        raise ValueError("Los nombres de las nuevas columnas deben ser distintos.")
    columnas_existentes = set(df.columns)
    if not conservar_original:
        columnas_existentes.discard(columna)
    conflictos = columnas_existentes.intersection(nombres)
    if conflictos:
        raise ValueError("Ya existen estas columnas: " + ", ".join(map(str, sorted(conflictos))))

    partes.columns = nombres
    if vacios_como_nulos:
        partes = partes.replace(r"^\s*$", pd.NA, regex=True)
    posicion = list(df.columns).index(columna)
    base = df.copy(deep=True)
    if not conservar_original:
        base = base.drop(columns=[columna])
    antes = base.iloc[:, :posicion + 1] if conservar_original else base.iloc[:, :posicion]
    despues = base.iloc[:, posicion + 1:] if conservar_original else base.iloc[:, posicion:]
    nuevo = pd.concat([antes, partes, despues], axis=1)
    afectadas = int(serie.astype("string").str.contains(delimitador, regex=False, na=False).sum())
    descripcion = f"Separación de «{columna}» en {len(nombres)} columna(s) usando {delimitador!r}."
    return _resultado(nuevo, "Separar por delimitador", [columna, *nombres], afectadas, descripcion)


def _parsear_numeros(
    serie: pd.Series,
    separador_decimal: str = ".",
    separador_miles: str | None = ",",
) -> pd.Series:
    if separador_decimal not in {".", ","}:
        raise ValueError("El separador decimal debe ser punto o coma.")
    if separador_miles not in {None, "", ".", ",", " ", " ", "'"}:
        raise ValueError("El separador de miles seleccionado no es válido.")
    if separador_miles and separador_miles == separador_decimal:
        raise ValueError("Los separadores decimal y de miles deben ser distintos.")

    texto = serie.astype("string").str.strip()
    texto = texto.str.replace(r"(?i)(US\$|USD|EUR|GBP|CAD|MXN|DOP|€|£|¥|\$)", "", regex=True)
    texto = texto.str.replace(r"\s+", "", regex=True)
    if separador_miles:
        texto = texto.str.replace(separador_miles, "", regex=False)
    if separador_decimal != ".":
        texto = texto.str.replace(separador_decimal, ".", regex=False)
    parentesis_negativos = texto.str.fullmatch(r"\(.*\)", na=False)
    texto = texto.str.replace(r"^\((.*)\)$", r"-\1", regex=True)
    formato_valido = texto.str.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", na=False)
    texto = texto.where(formato_valido | parentesis_negativos)
    return pd.to_numeric(texto, errors="coerce")


def convertir_tipo(
    df: pd.DataFrame,
    columna: str,
    tipo_destino: str,
    formato_fecha: str | None = None,
    separador_decimal: str = ".",
    separador_miles: str | None = ",",
) -> ResultadoEdicion:
    """Convierte explícitamente y contabiliza valores que no pudo interpretar."""
    _validar_dataframe(df)
    original = _columna_unica(df, columna)
    no_vacios = original.notna()
    if pd.api.types.is_string_dtype(original.dtype) or original.dtype == object:
        no_vacios &= original.astype("string").str.strip().ne("").fillna(False)

    tipo = str(tipo_destino).strip().lower()
    detectado = tipo
    if tipo in {"texto", "string"}:
        convertida = original.astype("string")
        exitosas = int(no_vacios.sum())
        invalidas = 0
    elif tipo in {"entero", "número entero", "numero entero", "decimal", "número decimal", "numero decimal"}:
        numeros = _parsear_numeros(original, separador_decimal, separador_miles)
        if tipo in {"entero", "número entero", "numero entero"}:
            integrales = numeros.notna() & np.isclose(numeros.fillna(0), np.round(numeros.fillna(0)))
            numeros = numeros.where(integrales)
            convertida = numeros.round().astype("Int64")
            detectado = "entero"
        else:
            convertida = numeros.astype("Float64")
            detectado = "decimal"
        exitosas = int((convertida.notna() & no_vacios).sum())
        invalidas = int((convertida.isna() & no_vacios).sum())
    elif tipo in {"fecha", "fecha y hora", "fecha-hora", "datetime"}:
        try:
            convertida = pd.to_datetime(original, format=formato_fecha or None, errors="coerce")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"No se pudo interpretar el formato de fecha: {exc}") from exc
        exitosas = int((convertida.notna() & no_vacios).sum())
        invalidas = int((convertida.isna() & no_vacios).sum())
        detectado = "fecha" if tipo == "fecha" else "fecha y hora"
    elif tipo in {"automático", "automatico", "auto"}:
        numeros = _parsear_numeros(original, separador_decimal, separador_miles)
        exitosas_numero = int((numeros.notna() & no_vacios).sum())
        if exitosas_numero == int(no_vacios.sum()):
            exitosas, detectado, convertida = exitosas_numero, "decimal", numeros.astype("Float64")
        else:
            fechas = pd.to_datetime(original, errors="coerce")
            exitosas_fecha = int((fechas.notna() & no_vacios).sum())
            if exitosas_fecha > exitosas_numero:
                exitosas, detectado, convertida = exitosas_fecha, "fecha y hora", fechas
            else:
                exitosas, detectado, convertida = exitosas_numero, "decimal", numeros.astype("Float64")
        if exitosas == 0:
            convertida = original.astype("string")
            detectado = "texto"
            exitosas = int(no_vacios.sum())
        invalidas = int((convertida.isna() & no_vacios).sum()) if detectado != "texto" else 0
    else:
        raise ValueError(f"Tipo de destino no reconocido: {tipo_destino}.")

    nuevo = df.copy(deep=True)
    nuevo[columna] = convertida
    filas_afectadas = int(no_vacios.sum())
    resumen = (f"Conversión de «{columna}» a {detectado}: {exitosas:,} correctas, "
               f"{invalidas:,} inválidas.")
    return _resultado(
        nuevo, "Convertir tipo de dato", [columna], filas_afectadas, resumen,
        conversiones_exitosas=exitosas, valores_invalidos=invalidas,
        detalles={"tipo_detectado": detectado},
    )


def concatenar_columnas(
    df: pd.DataFrame,
    columnas: list[str],
    nombre_nueva: str,
    separador: str = " ",
    omitir_vacios: bool = True,
    sobrescribir: bool = False,
) -> ResultadoEdicion:
    _validar_dataframe(df)
    if len(columnas) < 2 or len(set(columnas)) != len(columnas):
        raise ValueError("Selecciona al menos dos columnas distintas.")
    if not nombre_nueva.strip():
        raise ValueError("Indica el nombre de la columna nueva.")
    for columna in columnas:
        _columna_unica(df, columna)
    if nombre_nueva in df.columns and not sobrescribir:
        raise ValueError(f"La columna «{nombre_nueva}» ya existe; habilita sobrescribir para reemplazarla.")
    if list(df.columns).count(nombre_nueva) > 1:
        raise ValueError(f"La columna «{nombre_nueva}» aparece más de una vez.")

    partes = [df[columna].astype("string") for columna in columnas]
    if omitir_vacios:
        combinada = pd.Series("", index=df.index, dtype="string")
        hay_valor = pd.Series(False, index=df.index, dtype=bool)
        for parte in partes:
            presente = parte.notna() & parte.str.strip().ne("").fillna(False)
            combinada = combinada + np.where(hay_valor & presente, separador, "") + parte.fillna("")
            hay_valor |= presente
        combinada = combinada.mask(~hay_valor, pd.NA)
    else:
        combinada = partes[0].fillna("")
        for parte in partes[1:]:
            combinada = combinada + separador + parte.fillna("")

    nuevo = df.copy(deep=True)
    nuevo[nombre_nueva] = combinada
    afectadas = int(combinada.notna().sum())
    return _resultado(
        nuevo, "Concatenar columnas", [*columnas, nombre_nueva], afectadas,
        f"Se creó «{nombre_nueva}» concatenando {len(columnas)} columnas.",
    )


def eliminar_duplicados(
    df: pd.DataFrame,
    columnas: list[str] | None = None,
    conservar: str | bool = "first",
) -> ResultadoEdicion:
    _validar_dataframe(df)
    if columnas:
        for columna in columnas:
            _columna_unica(df, columna)
        subconjunto = columnas
    else:
        subconjunto = None
    if conservar not in {"first", "last", False}:
        raise ValueError("La opción de conservación debe ser primera, última o eliminar todas las repeticiones.")
    mascara = df.duplicated(subset=subconjunto, keep=conservar)
    eliminadas = int(mascara.sum())
    nuevo = df.loc[~mascara].copy()
    afectadas = list(df.columns) if subconjunto is None else columnas
    return _resultado(
        nuevo, "Eliminar duplicados", afectadas, eliminadas,
        f"Se eliminarían {eliminadas:,} filas duplicadas.",
    )


def limpiar_espacios(df: pd.DataFrame, columnas: list[str] | None = None, normalizar_repetidos: bool = True) -> ResultadoEdicion:
    _validar_dataframe(df)
    elegidas = list(df.columns) if columnas is None else list(columnas)
    for columna in elegidas:
        _columna_unica(df, columna)
    nuevo = df.copy(deep=True)
    filas = pd.Series(False, index=df.index)
    afectadas = []
    for columna in elegidas:
        serie = df[columna]
        if not _es_columna_texto(serie):
            continue
        limpio = serie.str.strip()
        mascara_texto = limpio.notna()
        if normalizar_repetidos:
            limpio = limpio.str.replace(r"\s+", " ", regex=True)
        valores = serie.astype("string")
        cambiado = mascara_texto & valores.ne(limpio.astype("string")).fillna(False)
        nuevo.loc[mascara_texto, columna] = limpio.loc[mascara_texto]
        filas |= cambiado
        if cambiado.any():
            afectadas.append(columna)
    total = int(filas.sum())
    return _resultado(
        nuevo, "Limpiar espacios", afectadas, total,
        f"Se limpiaron espacios en {total:,} fila(s) de texto.",
    )


def eliminar_filas_vacias(df: pd.DataFrame) -> ResultadoEdicion:
    _validar_dataframe(df)
    vacias = df.isna()
    for columna in df.columns:
        if _es_columna_texto(df[columna]):
            vacias[columna] |= df[columna].astype("string").str.strip().eq("").fillna(False)
    eliminar = vacias.all(axis=1)
    cantidad = int(eliminar.sum())
    return _resultado(
        df.loc[~eliminar].copy(), "Eliminar filas vacías", list(df.columns), cantidad,
        f"Se eliminaron {cantidad:,} fila(s) completamente vacías.",
    )


def eliminar_columnas_vacias(df: pd.DataFrame) -> ResultadoEdicion:
    _validar_dataframe(df)
    eliminar = contar_columnas_vacias(df)
    if len(eliminar) == len(df.columns):
        raise ValueError("No se pueden eliminar todas las columnas del DataFrame.")
    nuevo = df.drop(columns=eliminar).copy()
    return _resultado(
        nuevo, "Eliminar columnas vacías", eliminar, len(df) if eliminar else 0,
        f"Se eliminaron {len(eliminar)} columna(s) completamente vacías.",
    )


def reemplazar_valores(
    df: pd.DataFrame,
    columnas: list[str],
    valor_anterior: Any,
    valor_nuevo: Any,
) -> ResultadoEdicion:
    _validar_dataframe(df)
    if not columnas:
        raise ValueError("Selecciona al menos una columna.")
    if len(set(columnas)) != len(columnas):
        raise ValueError("No repitas columnas en la selección.")
    mascaras = {}
    for columna in columnas:
        serie = _columna_unica(df, columna)
        anterior = valor_anterior.get(columna) if isinstance(valor_anterior, dict) else valor_anterior
        mascaras[columna] = serie.eq(anterior).fillna(False)
    cantidad = sum(int(mascara.sum()) for mascara in mascaras.values())
    nuevo = df.copy(deep=True)
    for columna, mascara in mascaras.items():
        valor = valor_nuevo.get(columna) if isinstance(valor_nuevo, dict) else valor_nuevo
        serie = nuevo[columna]
        if isinstance(serie.dtype, pd.CategoricalDtype) and pd.notna(valor) and valor not in serie.cat.categories:
            serie = serie.cat.add_categories([valor])
        serie.loc[mascara] = valor
        nuevo[columna] = serie
    return _resultado(
        nuevo, "Reemplazar valores", columnas, cantidad,
        f"Se reemplazaron {cantidad:,} valor(es) en {len(columnas)} columna(s).",
    )


def eliminar_columnas(df: pd.DataFrame, columnas: list[str]) -> ResultadoEdicion:
    _validar_dataframe(df)
    if not columnas:
        raise ValueError("Selecciona al menos una columna para eliminar.")
    if len(set(columnas)) != len(columnas):
        raise ValueError("No repitas columnas en la selección.")
    if len(columnas) >= len(df.columns):
        raise ValueError("No se pueden eliminar todas las columnas del DataFrame.")
    for columna in columnas:
        _columna_unica(df, columna)
    nuevo = df.drop(columns=columnas).copy()
    return _resultado(
        nuevo, "Eliminar columnas", columnas, len(df),
        f"Se eliminaron {len(columnas)} columna(s).",
    )


def renombrar_columna(df: pd.DataFrame, columna: str, nuevo_nombre: str, sobrescribir: bool = False) -> ResultadoEdicion:
    _validar_dataframe(df)
    _columna_unica(df, columna)
    nuevo_nombre = str(nuevo_nombre).strip()
    if not nuevo_nombre:
        raise ValueError("El nombre nuevo no puede estar vacío.")
    if nuevo_nombre != columna and nuevo_nombre in df.columns and not sobrescribir:
        raise ValueError(f"Ya existe la columna «{nuevo_nombre}».")
    nuevo = df.copy(deep=True)
    if sobrescribir and nuevo_nombre != columna and nuevo_nombre in nuevo.columns:
        nuevo = nuevo.drop(columns=[nuevo_nombre])
    nuevo = nuevo.rename(columns={columna: nuevo_nombre})
    return _resultado(
        nuevo, "Renombrar columna", [columna, nuevo_nombre], len(df),
        f"Se renombró «{columna}» a «{nuevo_nombre}».",
    )


def gestionar_nulos(
    df: pd.DataFrame,
    columnas: list[str] | None = None,
    estrategia: str = "eliminar_filas",
    valor_relleno: Any = "",
) -> ResultadoEdicion:
    _validar_dataframe(df)
    elegidas = list(df.columns) if columnas is None else list(columnas)
    for columna in elegidas:
        _columna_unica(df, columna)
    if not elegidas:
        raise ValueError("Selecciona columnas para gestionar sus valores nulos.")
    vista = df.loc[:, elegidas]
    if estrategia == "eliminar_filas":
        mascara = vista.isna().any(axis=1)
        nuevo = df.loc[~mascara].copy()
        filas = int(mascara.sum())
    elif estrategia == "rellenar":
        nuevo = df.copy(deep=True)
        for columna in elegidas:
            valor = valor_relleno.get(columna) if isinstance(valor_relleno, dict) else valor_relleno
            serie = nuevo[columna]
            if isinstance(serie.dtype, pd.CategoricalDtype) and pd.notna(valor) and valor not in serie.cat.categories:
                serie = serie.cat.add_categories([valor])
            nuevo[columna] = serie.fillna(valor)
        filas = int(vista.isna().any(axis=1).sum())
    elif estrategia == "adelante":
        nuevo = df.copy(deep=True)
        nuevo.loc[:, elegidas] = vista.ffill()
        filas = int(vista.isna().any(axis=1).sum())
    elif estrategia == "atras":
        nuevo = df.copy(deep=True)
        nuevo.loc[:, elegidas] = vista.bfill()
        filas = int(vista.isna().any(axis=1).sum())
    else:
        raise ValueError("Estrategia de nulos no reconocida.")
    return _resultado(
        nuevo, "Gestionar valores nulos", elegidas, filas,
        f"Gestión de nulos ({estrategia}) en {len(elegidas)} columna(s); {filas:,} fila(s) afectadas.",
    )


def iniciar_edicion(estado: dict, fuente_key: str, nombre: str, df_original: pd.DataFrame) -> bool:
    """Inicializa una copia de trabajo solo si cambió la fuente o su instancia."""
    _validar_dataframe(df_original)
    propietario = (estado.get("_auth_usuario_id"), estado.get("_auth_empresa_id"))
    firma = (str(fuente_key), id(df_original), propietario)
    if estado.get("_edicion_firma_fuente") == firma and isinstance(estado.get("edicion_df_trabajo"), pd.DataFrame):
        estado["edicion_nombre_fuente"] = str(nombre)
        return False
    estado["edicion_fuente_actual"] = str(fuente_key)
    estado["_edicion_firma_fuente"] = firma
    estado["edicion_df_original"] = df_original
    estado["edicion_df_trabajo"] = df_original.copy(deep=True)
    estado["edicion_historial"] = []
    estado["_edicion_undo"] = []
    estado["edicion_cambios_pendientes"] = False
    estado["edicion_version"] = int(estado.get("edicion_version", 0)) + 1
    estado["edicion_nombre_fuente"] = str(nombre)
    estado["edicion_propietario"] = propietario
    estado.pop("edicion_df_publicado", None)
    return True


def aplicar_resultado(estado: dict, resultado: ResultadoEdicion) -> None:
    """Aplica una salida validada, reteniendo la versión anterior para deshacer."""
    if not isinstance(resultado, ResultadoEdicion):
        raise TypeError("El resultado de la operación no tiene el formato esperado.")
    trabajo = estado.get("edicion_df_trabajo")
    original = estado.get("edicion_df_original")
    if not isinstance(trabajo, pd.DataFrame) or not isinstance(original, pd.DataFrame):
        raise ValueError("Primero selecciona una fuente para editar.")
    if resultado.df is original:
        raise ValueError("La operación no puede reemplazar el original.")
    if resultado.df.columns.empty:
        raise ValueError("La operación no puede dejar el DataFrame sin columnas.")

    deshacer = estado.setdefault("_edicion_undo", [])
    deshacer.append(trabajo)
    if len(deshacer) > MAX_DESHACER:
        del deshacer[0]
    historial = estado.setdefault("edicion_historial", [])
    historial.append({
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "operacion": resultado.operacion,
        "columnas": list(resultado.columnas_afectadas),
        "filas_afectadas": resultado.filas_afectadas,
        "resultado": resultado.resumen,
    })
    if len(historial) > MAX_HISTORIAL:
        del historial[:-MAX_HISTORIAL]
    estado["edicion_df_trabajo"] = resultado.df
    estado["edicion_cambios_pendientes"] = True
    estado["edicion_version"] = int(estado.get("edicion_version", 0)) + 1


def deshacer_ultima(estado: dict) -> bool:
    historial = estado.get("edicion_historial")
    deshacer = estado.get("_edicion_undo")
    if not historial or not deshacer:
        return False
    estado["edicion_df_trabajo"] = deshacer.pop()
    historial.pop()
    estado["edicion_cambios_pendientes"] = bool(historial)
    estado["edicion_version"] = int(estado.get("edicion_version", 0)) + 1
    return True


def reiniciar_edicion(estado: dict) -> None:
    original = estado.get("edicion_df_original")
    if not isinstance(original, pd.DataFrame):
        raise ValueError("No hay una fuente activa para reiniciar.")
    estado["edicion_df_trabajo"] = original.copy(deep=True)
    estado["edicion_historial"] = []
    estado["_edicion_undo"] = []
    estado["edicion_cambios_pendientes"] = False
    estado["edicion_version"] = int(estado.get("edicion_version", 0)) + 1


def publicar_para_proyectado(estado: dict) -> dict:
    """Publica el trabajo en una fuente aislada, sin reemplazar los datos generales."""
    df = estado.get("edicion_df_trabajo")
    if not isinstance(df, pd.DataFrame) or df.empty or len(df.columns) == 0:
        raise ValueError("La versión trabajada debe tener al menos una fila y una columna.")
    nombre_origen = str(estado.get("edicion_nombre_fuente") or "Archivo editado")
    propietario = (
        estado.get("_auth_usuario_id"),
        estado.get("_auth_empresa_id"),
    )
    info = {
        "df": df,
        "nombre": f"Datos editados · {nombre_origen}",
        "origen": "edicion_datos",
        "procedencia": nombre_origen,
        "propietario": propietario,
        "version": int(estado.get("edicion_version", 0)),
    }
    fuentes = estado.setdefault("df_fuentes", {})
    if not isinstance(fuentes, dict):
        fuentes = {}
        estado["df_fuentes"] = fuentes
    fuentes[CLAVE_FUENTE_EDITADA] = info
    estado["edicion_df_publicado"] = info
    estado["proy_origen"] = CLAVE_FUENTE_EDITADA
    estado["proy_nombre"] = info["nombre"]
    estado["_proy_origen_inicializado"] = True
    estado["pestanas_principales"] = "📈 Proyectado"
    for clave in (
        "proy_mapeo", "proy_mapeo_firma", "proy_datos_fuente", "proy_resultado",
        "proy_resultado_base", "proy_resultado_firma", "proy_resultado_firma_df",
        "proy_resultado_mapeo", "proy_resultado_fuente", "proy_arex_resultado",
        "proy_arex_base_resultado", "proy_arex_fuente", "proy_arex_mapeo",
        "proy_arex_base_firma",
    ):
        estado.pop(clave, None)
    return info


def obtener_fuente_publicada(estado: dict, usuario_id: Any, empresa_id: Any) -> pd.DataFrame | None:
    """Resuelve la fuente publicada solo para el mismo usuario y empresa."""
    fuentes = estado.get("df_fuentes")
    if not isinstance(fuentes, dict):
        return None
    info = fuentes.get(CLAVE_FUENTE_EDITADA)
    if not isinstance(info, dict) or info.get("origen") != "edicion_datos":
        return None
    if info.get("propietario") != (usuario_id, empresa_id):
        return None
    df = info.get("df")
    return df if isinstance(df, pd.DataFrame) else None