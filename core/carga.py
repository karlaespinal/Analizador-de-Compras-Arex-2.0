"""Importación de hojas de cálculo / CSV y detección de columnas.

Funciones puras (sin Streamlit) para poder probarlas y reutilizarlas cuando se
agregue la conexión a bases de datos: cualquier fuente debe terminar en un DataFrame
que pase por ``limpiar`` y ``detectar_mapeo``.
"""
from __future__ import annotations

import csv
import datetime
import numbers
import re
import time
import unicodedata
from io import BytesIO

import pandas as pd

EXTENSIONES = ["xlsx", "xlsm", "csv"]


def normalizar(texto: object) -> str:
    """'Lead time (días)' -> 'lead_time_dias'."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", t.lower()).strip("_")


# rol lógico -> (etiqueta visible, sinónimos aceptados al detectar columnas)
ROLES: dict[str, tuple[str, list[str]]] = {
    "codigo": ("Código", ["codigo", "cod", "sku", "item", "articulo", "referencia"]),
    "descripcion": ("Descripción", ["descripcion", "desc", "nombre", "producto", "detalle"]),
    "grupo": ("Grupo / Familia", ["grupo", "familia", "categoria", "linea", "clase"]),
    "similar": ("Código similar", ["codigo similar", "similar", "codigo agrupador", "agrupador", "equivalente"]),
    "procedencia": ("Procedencia", ["procedencia", "origen", "tipo compra", "tipo de compra"]),
    "tipo_proveedor": ("Tipo de proveedor", ["tipo proveedor", "tipo de proveedor", "supplier type", "vendor type"]),
    "pais": ("País", ["pais", "pais origen", "pais de origen"]),
    "proveedor": ("Proveedor", ["proveedor", "suplidor", "supplier", "vendor"]),
    "moneda": ("Moneda", ["moneda", "currency", "divisa"]),
    "leadtime": ("Lead time (días)", ["lead time", "lead time dias", "leadtime", "dias entrega", "tiempo de entrega"]),
    "costo": ("Costo unitario", ["costo unitario", "costo", "costo promedio"]),
    "precio_venta": ("Precio de venta", ["precio venta", "precio de venta", "precio publico", "pvp"]),
    "abc_sistema": ("Categoría ABC del sistema", ["categoria abc", "clasificacion abc", "abc sistema", "abc"]),
    "stock": ("Stock actual", ["stock", "stock actual", "existencia", "existencias", "inventario", "disponible"]),
    "transito": ("Tránsito", ["stock en transito", "transito", "en transito", "por llegar", "ordenado"]),
    "compra": ("Compras abiertas / ordenadas", ["compras abiertas", "compra abierta", "orden de compra", "ordenado", "compras"]),
    "pendiente_despacho": ("Pendiente de despacho", ["pendiente despacho", "pendiente de despacho", "pendiente envio", "pendiente de envio", "por despachar"]),
    "min_pedido_proveedor": ("Mínimo por proveedor", ["minimo proveedor", "minimo de compra proveedor", "minimo pedido", "pedido minimo"]),
    "multiplo_proveedor": ("Múltiplo del proveedor", ["multiplo proveedor", "multiplo de compra", "multiplo caja", "unidades por caja"]),
    "minimo": ("Stock mínimo", ["minimo", "stock minimo", "min", "stock min"]),
    "maximo": ("Stock máximo", ["maximo", "stock maximo", "max", "stock max"]),
    "venta_prom": ("Venta promedio", ["venta prom mensual", "venta promedio", "promedio venta",
                                      "consumo promedio", "venta mensual", "demanda promedio"]),
    "fecha_venta": ("Fecha de venta", ["fecha venta", "fecha de venta", "sales date", "transaction date", "created at"]),
    "unidades_venta": ("Unidades vendidas", ["unidades vendidas", "cantidad vendida", "units sold", "sales quantity", "qty"]),
    "unidad_medida": ("Unidad de medida", ["UND./MED."]),
    "prediccion": ("Predicción de demanda", ["prediccion", "prediccion prox mes", "prediccion demanda",
                                             "forecast", "pronostico"]),
    "tendencia": ("Tendencia", ["tendencia", "trend"]),
    "sugerido": ("Sugerido de compra", ["sugerido compra", "sugerido", "cantidad sugerida",
                                        "compra sugerida", "a comprar"]),
    "marca": ("Marca", ["marca", "brand", "fabricante"]),
    "numero_interno": ("Número interno", ["numero interno", "num interno", "no interno", "nro interno", "codigo interno"]),
    "fecha_llegada": ("Fecha prev. de llegada", ["fecha prev de llegada", "fecha prevista de llegada", "fecha prevista llegada",
                                                  "fecha estimada de llegada", "fecha de llegada", "fecha llegada", "eta"]),
    "descripcion_en": ("Descripción en inglés", ["descripcion en ingles", "descripcion ingles", "description", "english description",
                                                  "descripcion en"]),
}

_SINONIMOS = {rol: [normalizar(s) for s in sins] for rol, (_, sins) in ROLES.items()}


def detectar_mapeo(columnas: list[str]) -> dict[str, str | None]:
    """Asigna a cada rol la columna que mejor coincide por nombre (o None)."""
    norm = {c: normalizar(c) for c in columnas}
    mapeo: dict[str, str | None] = {rol: None for rol in ROLES}
    usadas: set[str] = set()
    for exacto in (True, False):  # primero coincidencias exactas, luego parciales
        for rol, sinonimos in _SINONIMOS.items():
            if mapeo[rol] is not None:
                continue
            for col, n in norm.items():
                if col in usadas:
                    continue
                if exacto:
                    ok = n in sinonimos or (
                        (rol == "fecha_venta" and n in {"fecha", "date", "timestamp"})
                        or (rol == "unidades_venta" and n in {"cantidad", "unidades"})
                    )
                else:
                    tokens = set(n.split("_"))
                    ok = any(set(s.split("_")) <= tokens for s in sinonimos)
                if ok:
                    mapeo[rol] = col
                    usadas.add(col)
                    break
    return mapeo


def _ventas_por_mes(columnas: list[str]) -> dict[int, str]:
    meses = {}
    for c in columnas:
        m = re.match(r"^(?:(?:ventas|venta)_)?m_?(\d+)$", normalizar(c))
        if m:
            mes = int(m.group(1))
            if 1 <= mes <= 24:
                meses.setdefault(mes, c)
    return meses


def columnas_venta(columnas: list[str]) -> list[str]:
    """Columnas de ventas mensuales, desde el mes más antiguo hasta el mes actual."""
    return [columna for _, columna in sorted(_ventas_por_mes(columnas).items(), reverse=True)]


def columnas_pronostico(columnas: list[str], ultimo: str | None = None,
                        actual: str | None = None) -> list[str]:
    """Ordena por número de mes y reserva el rango físico para encabezados personalizados."""
    meses = _ventas_por_mes(columnas)
    if ultimo in columnas and actual in columnas and (
        ultimo not in meses.values() or actual not in meses.values()
    ):
        return resolver_columnas_venta(columnas, ultimo, actual)[-12:]
    if not meses:
        return []
    rango = range(min(12, max(meses)), 0, -1)
    faltantes = [f"M.{mes}" for mes in rango if mes not in meses]
    if faltantes:
        raise ValueError("Faltan columnas de ventas en el histórico: " + ", ".join(faltantes))
    return [meses[mes] for mes in rango]


def resolver_columnas_venta(columnas: list[str], ultimo: str | None = None,
                            actual: str | None = None) -> list[str]:
    """Resuelve el histórico M.12…M.1 por nombres o por sus columnas límite manuales."""
    if ultimo in columnas and actual in columnas:
        inicio, fin = columnas.index(ultimo), columnas.index(actual)
        paso = 1 if inicio <= fin else -1
        return [columnas[i] for i in range(inicio, fin + paso, paso)]
    return columnas_venta(columnas)


def listar_hojas(contenido: bytes, nombre: str) -> list[str]:
    """Nombres de hojas de un Excel (lista vacía para CSV)."""
    if nombre.lower().endswith(".csv"):
        return []
    for motor in ("calamine", "openpyxl"):
        try:
            with pd.ExcelFile(BytesIO(contenido), engine=motor) as libro:
                return list(libro.sheet_names)
        except Exception:
            if motor == "openpyxl":
                raise
    return []


def _leer_excel(contenido: bytes, hoja: str | None, header: int) -> tuple[pd.DataFrame, str]:
    """Intenta Calamine y conserva openpyxl como fallback compatible."""
    for motor in ("calamine", "openpyxl"):
        try:
            df = pd.read_excel(
                BytesIO(contenido), sheet_name=hoja or 0, header=header,
                dtype=object, engine=motor,
            )
            return _normalizar_tipos_excel(df), motor
        except Exception:
            if motor == "openpyxl":
                raise
    raise ValueError("No se pudo leer el archivo Excel.")


def _normalizar_tipos_excel(df: pd.DataFrame) -> pd.DataFrame:
    """Unifica inferencia sin convertir identificadores textuales con ceros iniciales."""
    normalizado = df.copy(deep=False)
    for columna in df.columns:
        valores = df[columna].dropna()
        if valores.empty:
            continue
        primero = valores.iloc[0]
        if isinstance(primero, str):
            normalizado[columna] = df[columna].astype("string")
        elif isinstance(primero, bool):
            normalizado[columna] = df[columna].astype("boolean")
        elif isinstance(primero, numbers.Number):
            normalizado[columna] = df[columna].convert_dtypes()
        elif isinstance(primero, (datetime.date, datetime.datetime, pd.Timestamp)):
            normalizado[columna] = pd.to_datetime(df[columna], errors="coerce")
    return normalizado


def _detectar_separador_csv(contenido: bytes) -> str | None:
    """Detecta el delimitador con una muestra para permitir la lectura rápida del motor C."""
    muestra = contenido[:65536].decode("utf-8-sig", errors="replace")
    lineas = muestra.splitlines()[:30]
    if not lineas:
        return None
    try:
        return csv.Sniffer().sniff("\n".join(lineas), delimiters=",;\t|").delimiter
    except csv.Error:
        return None


def limpiar(df: pd.DataFrame) -> pd.DataFrame:
    """Quita filas/columnas vacías, normaliza encabezados y garantiza nombres únicos."""
    df = df.dropna(how="all").dropna(axis=1, how="all")
    vistos: dict[str, int] = {}
    nuevos = []
    for i, c in enumerate(df.columns):
        c = str(c).strip()
        if not c or c.lower().startswith("unnamed"):
            c = f"Columna {i + 1}"
        if c in vistos:
            vistos[c] += 1
            c = f"{c} ({vistos[c]})"
        else:
            vistos[c] = 0
        nuevos.append(c)
    df.columns = nuevos
    return df.reset_index(drop=True)


def leer_archivo(contenido: bytes, nombre: str, hoja: str | None = None, fila_encabezado: int = 1,
                 *, metricas: dict | None = None) -> pd.DataFrame:
    """Lee un Excel (.xlsx/.xlsm) o CSV. ``fila_encabezado`` es 1-based."""
    if not contenido:
        raise ValueError("El archivo está vacío.")
    extension = nombre.lower().rsplit(".", 1)[-1] if "." in nombre else ""
    if extension not in EXTENSIONES:
        raise ValueError("Formato no compatible. Usa Excel (.xlsx, .xlsm) o CSV.")
    header = max(int(fila_encabezado), 1) - 1
    inicio_lectura = time.perf_counter()
    motor_lectura = None
    if nombre.lower().endswith(".csv"):
        separador = _detectar_separador_csv(contenido)
        motor_lectura = "pandas-c" if separador else "pandas-python"
        df = None
        for enc in ("utf-8-sig", "latin-1"):
            try:
                if separador:
                    df = pd.read_csv(BytesIO(contenido), sep=separador, engine="c", encoding=enc, header=header)
                else:
                    # Conserva la detección de pandas como alternativa para CSV poco convencionales.
                    df = pd.read_csv(BytesIO(contenido), sep=None, engine="python", encoding=enc, header=header)
                break
            except UnicodeDecodeError:
                continue
        if df is None:
            raise ValueError("No se pudo decodificar el CSV")
    else:
        df, motor_lectura = _leer_excel(contenido, hoja, header)
    tiempo_lectura = time.perf_counter() - inicio_lectura
    inicio_transformacion = time.perf_counter()
    df = limpiar(df)
    if metricas is not None:
        from core.medicion_lectura import medir_dataframe

        metricas.update(medir_dataframe(df))
        metricas["lectura_s"] = tiempo_lectura
        metricas["transformacion_s"] = time.perf_counter() - inicio_transformacion
        metricas["total_s"] = metricas["lectura_s"] + metricas["transformacion_s"]
        metricas["motor_lectura"] = motor_lectura
    return df


def perfil_columnas(df: pd.DataFrame) -> pd.DataFrame:
    """Resumen por columna: tipo, con datos, vacíos y valores únicos."""
    return pd.DataFrame({
        "Columna": list(df.columns),
        "Tipo": [str(t) for t in df.dtypes],
        "Con datos": df.notna().sum().to_numpy(),
        "Vacíos": df.isna().sum().to_numpy(),
        "Únicos": [int(df[c].nunique(dropna=True)) for c in df.columns],
    })


def exportar_excel(df: pd.DataFrame, hoja: str = "Datos") -> bytes:
    """DataFrame -> bytes de un .xlsx (para botones de descarga)."""
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as xw:
        df.to_excel(xw, index=False, sheet_name=hoja)
    return buffer.getvalue()
