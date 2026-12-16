"""Benchmark reproducible de lectura CSV/Excel con datos anchos sintéticos.

Ejecutar desde ``analizador_compra`` con ``py tests/benchmark_rendimiento.py``.
Cada tamaño se mide una vez para limitar memoria y duración del benchmark.
"""
from __future__ import annotations

import gc
import hashlib
import io
import subprocess
import sys
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.carga import leer_archivo, limpiar
from core.medicion_lectura import medir_dataframe


def _formatear_mib(valor) -> str:
    return "n/d" if valor is None else f"{valor:.2f}"


def crear_dataframe(filas: int) -> pd.DataFrame:
    indice = np.arange(filas, dtype=np.int64)
    datos = {
        "Código": pd.Series([f"SKU-{valor:07d}" for valor in range(filas)], dtype="string"),
        "Stock": indice % 500,
        "Descripción": pd.Series([f"Artículo {valor % 250}" for valor in indice], dtype="string"),
        "Código texto": pd.Series([f"{valor % 100000:05d}" for valor in indice], dtype="string"),
    }
    for columna in range(22):
        datos[f"Dato_{columna + 1:02d}"] = (indice + columna) % (columna + 11)
    return pd.DataFrame(datos)


def _ejecutar_generador_worker(tipo: str, filas: int, ruta: Path) -> None:
    origen = crear_dataframe(filas)
    if tipo == "CSV":
        origen.to_csv(ruta, index=False)
    else:
        origen.to_excel(ruta, index=False, engine="openpyxl")


def _medir_lector_aislado(ruta: Path, tipo: str, lector: str) -> str:
    resultado = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--lector-worker", tipo, lector, str(ruta)],
        check=True, capture_output=True, text=True, encoding="utf-8",
    )
    return resultado.stdout.strip().splitlines()[-1]


def _ejecutar_lector_worker(tipo: str, lector: str, ruta: Path) -> None:
    contenido = ruta.read_bytes()
    inicio = time.perf_counter()
    metricas: dict = {}
    if lector == "anterior" and tipo == "CSV":
        df = pd.read_csv(io.BytesIO(contenido), sep=",", engine="python", encoding="utf-8-sig")
        limpiar(df)
        motor = "pandas-python"
    elif lector == "anterior" and tipo == "Excel":
        df = pd.read_excel(io.BytesIO(contenido), engine="openpyxl")
        limpiar(df)
        motor = "openpyxl"
    else:
        df = leer_archivo(contenido, ruta.name, metricas=metricas)
        motor = metricas.get("motor_lectura", "desconocido")
    duracion = time.perf_counter() - inicio
    memoria = medir_dataframe(df)
    print(
        f"{tipo},{len(df)},{len(df.columns)},{duracion:.3f},{motor},"
        f"{_formatear_mib(memoria['memoria_df_mb'])},{_formatear_mib(memoria['memoria_proceso_mb'])}"
    )


def _datos_graficos_abc_anterior(df: pd.DataFrame, columnas_ventas: list[str]) -> dict | None:
    """Reproduce la ruta ABC anterior, que copiaba todas las columnas de la planificación."""
    from ui.dashboard import _slug

    if df is None or df.empty or "Categoría ABC" not in df.columns:
        return None

    def normalizar_clase(valor) -> str:
        texto = _slug(str(valor)) if pd.notna(valor) else ""
        for clase in ("a", "b", "c"):
            if texto == clase or texto.startswith(f"{clase}_") or texto.endswith(f"_{clase}"):
                return clase.upper()
        return "Sin clasificación"

    datos = df.copy()
    datos["Categoría ABC"] = datos["Categoría ABC"].map(normalizar_clase)
    articulos = (datos.groupby("Categoría ABC", as_index=False, sort=False)
                 .size().rename(columns={"size": "Artículos"}))
    stock_col = next((col for col in ("Stock considerado", "Stock actual", "Disponibilidad proyectada")
                      if col in datos.columns), None)
    valores = pd.DataFrame(columns=["Categoría ABC", "Valor"])
    if stock_col and "Costo unitario" in datos.columns:
        stock = pd.to_numeric(datos[stock_col], errors="coerce").fillna(0).clip(lower=0)
        costo = pd.to_numeric(datos["Costo unitario"], errors="coerce").fillna(0).clip(lower=0)
        inventario = pd.DataFrame({"Categoría ABC": datos["Categoría ABC"], "Valor": stock * costo})
        valores = (inventario.groupby("Categoría ABC", as_index=False, sort=False)["Valor"]
                   .sum().loc[lambda resumen: resumen["Valor"] > 0].reset_index(drop=True))
    columnas = [col for col in columnas_ventas if col in datos.columns]
    tendencia = pd.DataFrame(columns=["Mes", "Categoría ABC", "Ventas", "Participación"])
    if columnas:
        historico = datos[["Categoría ABC", *columnas]].copy()
        historico[columnas] = historico[columnas].apply(pd.to_numeric, errors="coerce").fillna(0).clip(lower=0)
        ventas_abc = historico.groupby("Categoría ABC", sort=False)[columnas].sum()
        tendencia = ventas_abc.reset_index().melt(
            id_vars="Categoría ABC", value_vars=columnas, var_name="Mes", value_name="Ventas",
        )
        totales = tendencia.groupby("Mes")["Ventas"].transform("sum")
        tendencia["Participación"] = tendencia["Ventas"].div(totales.where(totales > 0, 1))
    return {"articulos": articulos, "valores": valores, "tendencia": tendencia, "meses": columnas}


def medir_dashboard(pestanas_diferidas: bool = False) -> None:
    """Cuenta el trabajo de estado de stock con 500.000 filas en AppTest."""
    from streamlit.testing.v1 import AppTest
    from unittest.mock import patch

    from auth import session as auth_session
    from core import metricas
    from ui import alertas, arex, dashboard, estilos

    filas = 500_000
    indice = np.arange(filas, dtype=np.int64)
    meses = {f"M.{12 - mes}": (indice + mes) % 40 for mes in range(12)}
    df = pd.DataFrame({
        "Código": pd.Series([f"SKU-{valor % 100}" for valor in indice], dtype="string"),
        "Descripción": pd.Series([f"Artículo {valor % 100}" for valor in indice], dtype="string"),
        "Stock": indice % 100,
        "Stock mínimo": indice % 20,
        "Stock máximo": (indice % 80) + 20,
        "Costo unitario": (indice % 100) / 10 + 1,
        "Proveedor": pd.Series([f"Proveedor {valor % 5}" for valor in indice], dtype="string"),
        "Lead time (días)": indice % 30,
        "Procedencia": pd.Series(["Local", "Importado"] * (filas // 2), dtype=object),
        "Grupo / Familia": pd.Series([f"Familia {valor % 10}" for valor in indice], dtype="string"),
        "Marca": pd.Series([f"Marca {valor % 8}" for valor in indice], dtype="string"),
        "Número interno": pd.Series([f"INT-{valor % 1000}" for valor in indice], dtype="string"),
        "Unidades vendidas": indice % 15,
        "Fecha de venta": pd.to_datetime("2026-01-01") + pd.to_timedelta(indice % 365, unit="D"),
        **meses,
    })
    mapeo = {
        "codigo": "Código", "descripcion": "Descripción", "stock": "Stock",
        "minimo": "Stock mínimo", "maximo": "Stock máximo", "costo": "Costo unitario",
        "proveedor": "Proveedor", "leadtime": "Lead time (días)",
        "procedencia": "Procedencia", "grupo": "Grupo / Familia", "marca": "Marca",
        "unidades_venta": "Unidades vendidas", "fecha_venta": "Fecha de venta",
    }
    archivo = Path(__file__).resolve().parents[1] / "streamlit_app.py"

    for categoria in ("Resumen", "Presentación"):
        app = AppTest.from_file(str(archivo))
        app.session_state["_estado_inicializado"] = True
        app.session_state["df"] = df
        app.session_state["categorias_dashboard"] = categoria
        app.session_state["f_proc"] = ["Local"]
        for rol, columna in mapeo.items():
            app.session_state[f"map_{rol}"] = columna

        inicio = time.perf_counter()
        with (
            patch.object(
                estilos, "pestañas_con_carga_diferida",
                side_effect=lambda etiquetas, key: (
                    estilos.st.tabs(etiquetas, key=key, on_change="rerun"), True,
                ),
            ) if pestanas_diferidas else nullcontext(),
            patch.object(auth_session, "render_gate", return_value=True),
            patch.object(alertas, "render"),
            patch.object(arex, "render"),
            patch.object(
                dashboard, "_seleccion_manual",
                side_effect=lambda _categoria, _base, activo, m_activo: (activo, m_activo),
            ),
            patch.object(dashboard, "_encabezado_categoria"),
            patch.object(dashboard, "_kpis"),
            patch.object(dashboard, "_contenido_resumen"),
            patch.object(dashboard, "_contenido_ventas"),
            patch.object(dashboard, "_contenido_inventario"),
            patch.object(dashboard, "_contenido_compras"),
            patch.object(dashboard, "_contenido_proveedores"),
            patch.object(dashboard, "_contenido_finanzas"),
            patch.object(metricas, "estado_stock", wraps=metricas.estado_stock) as calculo_stock,
        ):
            app.run(timeout=180)
            duracion_inicial = time.perf_counter() - inicio
            llamadas_iniciales = calculo_stock.call_count
            inicio = time.perf_counter()
            app.run(timeout=180)
            duracion_rerun = time.perf_counter() - inicio
            llamadas_rerun = calculo_stock.call_count - llamadas_iniciales
        memoria = medir_dataframe(df)
        print(
            f"Dashboard_{'baseline' if pestanas_diferidas else 'actual'},500000,26,{categoria},"
            f"primera={llamadas_iniciales} llamada/{duracion_inicial:.3f}s,"
            f"rerun={llamadas_rerun} llamadas/{duracion_rerun:.3f}s,"
            f"DataFrame={_formatear_mib(memoria['memoria_df_mb'])} MiB,"
            f"RAM={_formatear_mib(memoria['memoria_proceso_mb'])} MiB"
        )
        if app.exception:
            raise RuntimeError(f"El benchmark del Dashboard tuvo una excepción: {app.exception[0].message}")


def medir_proyectado_y_arex() -> None:
    """Mide el cálculo de Proyectado y la preparación del contexto de Arex."""
    from unittest.mock import patch

    from core import arex as arex_core
    from core.arex import construir_contexto
    from core.proyectado import calcular_proyectado
    from ui.proyectado import _firma_calculo
    from ui import dashboard

    filas = 100_000
    indice = np.arange(filas, dtype=np.int64)
    df = crear_dataframe(filas)
    df["Stock mínimo"] = indice % 20
    df["Stock máximo"] = (indice % 80) + 20
    df["Costo unitario"] = (indice % 100) / 10 + 1
    df["Lead time (días)"] = indice % 30
    df["Proveedor"] = pd.Series([f"Proveedor {valor % 5}" for valor in indice], dtype="string")
    ventas = [f"M.{12 - mes}" for mes in range(12)]
    for mes, columna in enumerate(ventas):
        df[columna] = (indice + mes) % 40
    df["Categoría ABC"] = np.choose(indice % 3, ["A", "B", "C"])

    mapeo = {
        "codigo": "Código", "descripcion": "Descripción", "stock": "Stock",
        "minimo": "Stock mínimo", "maximo": "Stock máximo", "costo": "Costo unitario",
        "leadtime": "Lead time (días)", "proveedor": "Proveedor",
    }
    configuracion = {
        "agrupar": True, "hist": 12, "leadtime": 7, "seguridad": 20,
        "servicio": 95, "usar_abc": True, "abc_base": "Unidades vendidas",
        "abc_origen": "Calculada por Arex", "usar_efectividad": True,
        "efectividad_min": 50, "usar_pendiente": True, "transito_en_stock": False,
    }

    def medir(funcion, repeticiones: int = 3) -> float:
        tiempos = []
        for _ in range(repeticiones):
            inicio = time.perf_counter()
            funcion()
            tiempos.append(time.perf_counter() - inicio)
        return float(np.median(tiempos))

    def firma_completa_anterior() -> str:
        """Reproduce la firma previa basada en el hash de todas las celdas."""
        valores = pd.util.hash_pandas_object(df, index=True, categorize=True).values.tobytes()
        metadatos = repr((
            tuple(map(str, df.columns)), tuple(map(str, df.dtypes)),
            tuple(sorted((str(k), repr(v)) for k, v in mapeo.items())),
            tuple(sorted((str(k), repr(v)) for k, v in configuracion.items())),
        )).encode("utf-8")
        return hashlib.sha256(metadatos + valores).hexdigest()

    print("operacion,filas,columnas,mediana_s,memoria_df_mib,memoria_proceso_mib")
    firma_anterior_s = medir(firma_completa_anterior)
    firma_s = medir(lambda: _firma_calculo(df, mapeo, configuracion))
    memoria = medir_dataframe(df)
    memoria_df = memoria["memoria_df_mb"]
    ram = memoria["memoria_proceso_mb"]
    print(f"firma_proyectado_anterior,{len(df)},{len(df.columns)},{firma_anterior_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"firma_proyectado_actual,{len(df)},{len(df.columns)},{firma_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    proyectado_s = medir(lambda: calcular_proyectado(df, mapeo, configuracion))
    print(f"calculo_proyectado,{len(df)},{len(df.columns)},{proyectado_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    resultado = calcular_proyectado(df, mapeo, configuracion)
    if not resultado.equals(calcular_proyectado(df, mapeo, configuracion)):
        raise AssertionError("El cálculo de Proyectado no produjo resultados repetibles.")

    dashboard._datos_graficos_abc_cache.clear()
    inicio = time.perf_counter()
    resumen_actual = dashboard._datos_graficos_abc(df, ventas)
    abc_primera_s = time.perf_counter() - inicio
    abc_s = medir(lambda: dashboard._datos_graficos_abc(df, ventas))
    abc_anterior_s = medir(lambda: _datos_graficos_abc_anterior(df, ventas))
    resumen_anterior = _datos_graficos_abc_anterior(df, ventas)
    for clave in ("articulos", "valores", "tendencia"):
        pd.testing.assert_frame_equal(resumen_anterior[clave], resumen_actual[clave])
    if resumen_anterior["meses"] != resumen_actual["meses"]:
        raise AssertionError("El cálculo ABC cambió el orden de los períodos mensuales.")
    print(f"clasificacion_abc_anterior,{len(df)},{len(df.columns)},{abc_anterior_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"clasificacion_abc_actual,{len(df)},{len(df.columns)},{abc_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"clasificacion_abc_primera,{len(df)},{len(df.columns)},{abc_primera_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"clasificacion_abc_cacheada,{len(df)},{len(df.columns)},{abc_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")

    from database import relaciones as relaciones_ui
    from ui import graficos as graficos_ui

    categorias_grafico = [f"Grupo {indice}" for indice in range(10)]
    datos_categorias = pd.DataFrame({
        "Categoría": categorias_grafico,
        "Valor": np.arange(1, len(categorias_grafico) + 1, dtype=float),
    })
    colores_grafico = graficos_ui.asignar_colores(categorias_grafico)
    datos_tendencia = pd.DataFrame({
        "Mes": pd.date_range("2025-01-01", periods=12, freq="MS"),
        "Valor": np.arange(1, 13, dtype=float),
    })
    relaciones_grafico = [
        relaciones_ui.nueva_relacion(
            "public", f"origen_{indice}", ["id"],
            "public", f"destino_{indice}", ["id"],
        )
        for indice in range(30)
    ]
    perfiles_graficos = {
        "grafico_donut": medir(lambda: graficos_ui.donut(
            datos_categorias, "Categoría", "Valor", colores_grafico,
        )),
        "grafico_barras_h": medir(lambda: graficos_ui.barras_h(
            datos_categorias, "Categoría", "Valor",
        )),
        "grafico_barras_v": medir(lambda: graficos_ui.barras_v(
            datos_categorias, "Categoría", "Valor", colores_grafico,
        )),
        "grafico_area": medir(lambda: graficos_ui.area(datos_tendencia, "Mes", "Valor", temporal=True)),
        "mapa_relacional": medir(lambda: relaciones_ui.dot_relaciones(relaciones_grafico)),
    }
    for operacion, segundos in perfiles_graficos.items():
        print(f"{operacion},0,0,{segundos:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")

    from core import forecasting

    codigo = str(df["Código"].iloc[filas // 2])
    serie_producto = forecasting.construir_serie_producto(df, "Código", codigo, ventas)
    serie_proveedor = forecasting.construir_serie_agrupada(df, "Proveedor", "Proveedor 2", ventas)
    serie_producto_s = medir(
        lambda: forecasting.construir_serie_producto(df, "Código", codigo, ventas),
    )
    serie_grupo_s = medir(
        lambda: forecasting.construir_serie_agrupada(df, "Proveedor", "Proveedor 2", ventas),
    )
    forecast_s = medir(lambda: forecasting.comparar_metodos(serie_proveedor, ventana=3))
    print(f"forecast_serie_producto,{len(df)},{len(ventas)},{serie_producto_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"forecast_serie_grupo,{len(df)},{len(ventas)},{serie_grupo_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")
    print(f"forecast_validacion,{len(serie_proveedor)},{len(serie_proveedor)},{forecast_s:.6f},{_formatear_mib(memoria_df)},{_formatear_mib(ram)}")

    muestra = df.head(10_000)
    with patch.object(arex_core.st, "session_state", {}):
        inicio = time.perf_counter()
        construir_contexto(muestra, mapeo, "Proyectado")
        arex_primera = time.perf_counter() - inicio
        estado_contexto = arex_core.st.session_state
        tiempos_sin_cache = []
        for _ in range(2):
            estado_contexto.pop("_arex_contexto_datos_cache", None)
            inicio = time.perf_counter()
            construir_contexto(muestra, mapeo, "Proyectado")
            tiempos_sin_cache.append(time.perf_counter() - inicio)
        inicio = time.perf_counter()
        construir_contexto(muestra, mapeo, "Proyectado")
        arex_cacheada = time.perf_counter() - inicio
    memoria_contexto = medir_dataframe(muestra)
    memoria = memoria_contexto["memoria_df_mb"]
    ram_contexto = memoria_contexto["memoria_proceso_mb"]
    print(f"contexto_arex_primera,{len(muestra)},{len(muestra.columns)},{arex_primera:.6f},{_formatear_mib(memoria)},{_formatear_mib(ram_contexto)}")
    print(f"contexto_arex_sin_cache,{len(muestra)},{len(muestra.columns)},{float(np.median(tiempos_sin_cache)):.6f},{_formatear_mib(memoria)},{_formatear_mib(ram_contexto)}")
    print(f"contexto_arex_cacheada,{len(muestra)},{len(muestra.columns)},{arex_cacheada:.6f},{_formatear_mib(memoria)},{_formatear_mib(ram_contexto)}")


def main() -> None:
    if "--generate-worker" in sys.argv:
        _, _, tipo, filas, ruta = sys.argv
        _ejecutar_generador_worker(tipo, int(filas), Path(ruta))
        return
    if "--lector-worker" in sys.argv:
        _, _, tipo, lector, ruta = sys.argv
        _ejecutar_lector_worker(tipo, lector, Path(ruta))
        return
    if "--analysis-only" in sys.argv:
        medir_proyectado_y_arex()
        return
    if "--dashboard-only" in sys.argv:
        medir_dashboard()
        return
    if "--dashboard-baseline-only" in sys.argv:
        medir_dashboard(pestanas_diferidas=True)
        return
    print("tipo,filas,columnas,lector_previo_s,lector_actual_s,motor_actual,memoria_df_mib,ram_previa_mib,ram_actual_mib")
    for tipo, tamaños in (("CSV", (100_000, 500_000)), ("Excel", (20_000, 100_000))):
        extension = ".csv" if tipo == "CSV" else ".xlsx"
        for filas in tamaños:
            with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as temporal:
                ruta = Path(temporal) / f"datos{extension}"
                subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), "--generate-worker", tipo, str(filas), str(ruta)],
                    check=True, capture_output=True, text=True, encoding="utf-8",
                )
                anterior = _medir_lector_aislado(ruta, tipo, "anterior").split(",")
                actual = _medir_lector_aislado(ruta, tipo, "actual").split(",")
                print(
                    f"{tipo},{filas},{actual[2]},{anterior[3]},{actual[3]},"
                    f"{actual[4]},{actual[5]},{anterior[6]},{actual[6]}"
                )

    medir_dashboard()


if __name__ == "__main__":
    main()