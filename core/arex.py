"""Integración de Arex con Google Gemini y contexto analítico del proyecto."""
from __future__ import annotations

import os
from pathlib import Path
from io import StringIO

import pandas as pd
import streamlit as st

from core.arex_prompt import MODELO_DEFAULT, SYSTEM_INSTRUCTION

try:
    from dotenv import load_dotenv
    if not os.getenv("GEMINI_API_KEY", "").strip() and not os.getenv("GOOGLE_API_KEY", "").strip():
        load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=True)
except ImportError:
    pass

def obtener_api_key() -> str:
    """Busca la clave de sesión, Streamlit Secrets y finalmente variables de entorno."""
    key = str(st.session_state.get("gemini_api_key_session", "")).strip()
    if key:
        return key
    try:
        key = str(st.secrets.get("GEMINI_API_KEY", "") or st.secrets.get("GOOGLE_API_KEY", "")).strip()
        if key:
            return key
        gemini = st.secrets.get("gemini", {})
        if hasattr(gemini, "get"):
            key = str(gemini.get("api_key", "")).strip()
            if key:
                return key
    except Exception:
        pass
    return (os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")).strip()


def fuente_api_key() -> str:
    """Devuelve el origen de la clave sin revelar su contenido."""
    if str(st.session_state.get("gemini_api_key_session", "")).strip():
        return "sesión actual"
    try:
        if str(st.secrets.get("GEMINI_API_KEY", "") or st.secrets.get("GOOGLE_API_KEY", "")).strip():
            return "Streamlit Secrets"
        gemini = st.secrets.get("gemini", {})
        if hasattr(gemini, "get") and str(gemini.get("api_key", "")).strip():
            return "Streamlit Secrets"
    except Exception:
        pass
    if (os.getenv("GEMINI_API_KEY", "") or os.getenv("GOOGLE_API_KEY", "")).strip():
        return "variable de entorno / .env"
    return ""


def probar_api_key(api_key: str | None = None) -> str:
    """Valida la clave realizando una petición breve al modelo configurado."""
    key = (api_key or obtener_api_key()).strip()
    if not key:
        raise RuntimeError("No se ha configurado GEMINI_API_KEY.")
    try:
        from google import genai
        client = genai.Client(api_key=key)
        try:
            response = client.models.generate_content(
                model=MODELO_DEFAULT,
                contents="Responde únicamente: conexión correcta",
                config={"max_output_tokens": 20},
            )
            if not (response.text or "").strip():
                raise RuntimeError("Gemini respondió sin contenido.")
            return f"API Key válida. Modelo activo: {MODELO_DEFAULT}."
        finally:
            client.close()
    except Exception as exc:
        mensaje = str(exc)
        if "API_KEY_INVALID" in mensaje or "invalid api key" in mensaje.lower() or "401" in mensaje:
            raise RuntimeError("Google rechazó la API Key. Verifica que sea una clave de Google AI Studio y que esté activa.") from exc
        raise RuntimeError(f"No se pudo validar Gemini: {mensaje[:350]}") from exc


def _perfil_columnas(vista: pd.DataFrame) -> str:
    """Una línea por columna: tipo, vacíos, únicos y rango/promedio si es numérica."""
    filas = []
    for c in vista.columns:
        serie = vista[c]
        base = f"- {c} [{serie.dtype}] vacíos={int(serie.isna().sum())} únicos={int(serie.nunique(dropna=True))}"
        if pd.api.types.is_numeric_dtype(serie) and serie.notna().any():
            base += f" min={serie.min():,.4g} prom={serie.mean():,.4g} max={serie.max():,.4g} suma={serie.sum():,.6g}"
        filas.append(base)
    return "\n".join(filas)[:7000]


def _resumen_dashboard(vista: pd.DataFrame, mapeo: dict, moneda: str) -> list[str]:
    """KPIs, estado del stock, roturas y datos de cada gráfico, calculados con las mismas reglas del Dashboard."""
    partes: list[str] = []
    try:
        from core import metricas as mt
        estado = mt.estado_stock(vista, mapeo)
        k = mt.calcular_kpis(vista, mapeo, estado)
        partes.append("Indicadores del Dashboard: " + "; ".join(
            f"{n}={v:,.2f}" if isinstance(v, float) else f"{n}={v}" for n, v in k.items()) + f" (moneda {moneda})")
        rotura = mt.articulos_rotura(vista, mapeo, estado)
        if rotura is not None:
            partes.append(f"Artículos en rotura / sin stock: {len(rotura)}. Detalle (máx. 40):\n"
                          + rotura.head(40).to_csv(index=False))
        try:
            from ui import catalogo_graficos as cg
            bloques = []
            for gid in cg.ids():
                g = cg.construir(gid, vista, mapeo, estado)
                bloques.append(f"[{gid}] {g.titulo}:\n" + cg.resumen_texto(g, 15))
            partes.append("Datos de los gráficos del Dashboard (ids para resaltar_grafico):\n" + "\n".join(bloques))
        except Exception:
            pass
    except Exception as exc:  # el contexto nunca debe impedir responder
        partes.append(f"(No se pudieron calcular los indicadores: {exc})")
    return partes


def _resumen_aplicacion() -> list[str]:
    """Estado de Configuraciones, fuentes cargadas, conexiones y relaciones."""
    ss = st.session_state
    partes = []
    cfg = {"lead time": ss.get("cfg_leadtime"),
           "factor de seguridad %": ss.get("cfg_seg"), "nivel de servicio %": ss.get("cfg_servicio"),
           "meses de histórico": ss.get("cfg_hist")}
    partes.append("Parámetros de Proyectado: "
                  + ", ".join(f"{k}={v if v is not None else 'por defecto'}" for k, v in cfg.items()))
    planificacion = ss.get("proy_resultado")
    if isinstance(planificacion, pd.DataFrame) and not planificacion.empty:
        columnas = [c for c in (
            "Código", "Descripción", "Stock actual", "Stock considerado", "Stock mínimo", "Stock máximo",
            "Disponibilidad proyectada", "Sugerido de compra", "Estado de compra", "Tendencia",
            "Tendencia (%)", "Comentario de tendencia", "Comentario de Arex",
        ) if c in planificacion.columns]
        resumen_plan = [f"Resultado de planificación disponible: {len(planificacion):,} artículos."]
        if "Sugerido de compra" in planificacion.columns:
            cantidades = pd.to_numeric(planificacion["Sugerido de compra"], errors="coerce").fillna(0)
            resumen_plan.append(f"{int(cantidades.gt(0).sum()):,} requieren compra; total sugerido={cantidades.sum():,.0f} unidades.")
        if "Tendencia" in planificacion.columns:
            resumen_plan.append("Tendencias: " + str(planificacion["Tendencia"].value_counts().to_dict()))
        if columnas:
            resumen_plan.append("Muestra del resultado (máx. 12 filas):\n" + planificacion[columnas].head(12).to_csv(index=False))
        partes.append(" ".join(resumen_plan))
    fuentes = ss.get("df_fuentes") or {}
    if fuentes:
        lineas = []
        for nombre, info in fuentes.items():
            d = info.get("df") if isinstance(info, dict) else None
            if d is not None:
                lineas.append(f"- {nombre}: {len(d):,} filas × {d.shape[1]} columnas ({info.get('nombre', '')}); "
                              f"columnas: {', '.join(map(str, d.columns))[:600]}")
        if lineas:
            partes.append("Fuentes cargadas en «Datos lineal» (accesibles como fuentes['nombre'] en analizar_datos):\n"
                          + "\n".join(lineas))
    conexiones = ss.get("bd_conexiones_info") or {}
    activos = ss.get("bd_engines") or {}
    if conexiones:
        partes.append("Conexiones a bases de datos: " + "; ".join(
            f"{m} · {i.get('base', '')} ({'activa' if m in activos else 'inactiva'})" for m, i in conexiones.items()))
    try:
        from core import relaciones_estado as RE
        rel = {m: RE.manuales(m) for m in RE.MOTORES if RE.manuales(m)}
        if rel:
            partes.append("Relaciones manuales entre tablas (Tablas relacionadas): " + str(rel)[:2500])
    except Exception:
        pass
    return partes


def construir_contexto(df: pd.DataFrame | None, mapeo: dict, seccion: str,
                       moneda: str = "US$", empresa: str = "") -> str:
    """Contexto de toda la aplicación (resumen compacto). El detalle completo se consulta con herramientas."""
    if df is None:
        return (f"Sección actual: {seccion}. No hay un DataFrame cargado. "
                "La aplicación conserva sus opciones de carga de Excel/CSV.\n\n"
                + "\n".join(_resumen_aplicacion()))

    filtros = []
    filtros_aplicados = []
    if seccion == "Dashboard":
        for rol, key, label in (("procedencia", "f_proc", "Procedencia"),
                                ("grupo", "f_grupo", "Grupo"),
                                ("proveedor", "f_prov", "Proveedor")):
            columna = mapeo.get(rol)
            seleccion = st.session_state.get(key, []) or []
            if not isinstance(seleccion, (list, tuple, set, frozenset)):
                seleccion = [seleccion]
            seleccion_visible = tuple(str(valor) for valor in seleccion)
            seleccion_clave = tuple(sorted(seleccion_visible))
            filtros.append((rol, columna, seleccion_clave))
            if columna in df.columns and seleccion_visible:
                filtros_aplicados.append(f"{label}: {', '.join(seleccion_visible)}")

    clave_datos = (
        seccion, tuple(sorted((str(rol), repr(columna)) for rol, columna in mapeo.items())),
        tuple(filtros), moneda, empresa,
        bool(st.session_state.get("cfg_transito_stock", False)),
        st.session_state.get("_auth_usuario_id"), st.session_state.get("_auth_empresa_id"),
    )
    cache = st.session_state.get("_arex_contexto_datos_cache")
    if isinstance(cache, dict) and cache.get("fuente") is df and cache.get("clave") == clave_datos:
        filas_visibles = cache["filas"]
        perfil, resumen_dashboard, partes_adicionales = (
            cache["perfil"], cache["resumen"], cache["adicionales"],
        )
    else:
        mascara = None
        for _, columna, seleccion in filtros:
            if columna in df.columns and seleccion:
                actual = df[columna].astype(str).isin(seleccion)
                mascara = actual if mascara is None else mascara & actual
        vista = df.loc[mascara] if mascara is not None else df
        filas_visibles = len(vista)
        perfil = "Perfil de TODAS las columnas:\n" + _perfil_columnas(vista)
        resumen_dashboard = _resumen_dashboard(vista, mapeo, moneda)
        partes_adicionales = []

        numericas = vista.select_dtypes(include="number")
        if not numericas.empty:
            desc = numericas.describe().round(3).to_string(max_rows=25, max_cols=18)
            partes_adicionales.append("Estadística descriptiva de columnas numéricas:\n" + desc[:9000])

        alertas = []
        stock_col, min_col, max_col = mapeo.get("stock"), mapeo.get("minimo"), mapeo.get("maximo")
        if stock_col in vista.columns:
            stock = pd.to_numeric(vista[stock_col], errors="coerce")
            rotura = int((stock <= 0).sum())
            if rotura:
                alertas.append(f"Rotura: {rotura} registros con stock <= 0.")
            if min_col in vista.columns:
                minimo = pd.to_numeric(vista[min_col], errors="coerce")
                bajo = int(((stock > 0) & (stock < minimo)).sum())
                if bajo:
                    alertas.append(f"Bajo mínimo: {bajo} registros con stock positivo inferior al mínimo.")
            if max_col in vista.columns:
                maximo = pd.to_numeric(vista[max_col], errors="coerce")
                sobre = int((stock > maximo).sum())
                if sobre:
                    alertas.append(f"Sobrestock: {sobre} registros por encima del máximo.")
        if alertas:
            partes_adicionales.append("Alertas calculadas por reglas:\n- " + "\n- ".join(alertas))
        else:
            partes_adicionales.append("Alertas calculadas: no se identificaron alertas con las columnas disponibles.")

        muestra = vista.head(100)
        if not muestra.empty:
            buffer = StringIO()
            muestra.to_csv(buffer, index=False)
            partes_adicionales.append(
                f"Registros de referencia (muestra de {len(muestra)} filas, CSV):\n"
                + buffer.getvalue()[:16000]
            )
            if len(vista) > len(muestra):
                partes_adicionales.append(
                    "Nota: la muestra no contiene todas las filas. Para cifras sobre el conjunto completo "
                    "usa la herramienta analizar_datos en lugar de generalizar desde la muestra."
                )
        st.session_state["_arex_contexto_datos_cache"] = {
            "fuente": df, "clave": clave_datos,
            "filas": filas_visibles, "perfil": perfil,
            "resumen": resumen_dashboard, "adicionales": partes_adicionales,
        }

    categoria_dashboard = st.session_state.get("arex_categoria_dashboard")
    partes = [
        f"Sección que el usuario quiere analizar: {seccion}",
        f"Categoría activa del Dashboard: {categoria_dashboard or 'No especificada'}",
        f"Empresa/proyecto: {empresa or 'No especificado'}",
        f"Moneda configurada: {moneda}",
        f"Filas visibles para el análisis: {filas_visibles:,} de {len(df):,}",
        f"Mapeo de campos (rol -> columna): {mapeo}",
        f"Filtros activos: {'; '.join(filtros_aplicados) if filtros_aplicados else 'Ninguno'}",
    ]
    partes.append(perfil)
    partes += resumen_dashboard
    partes += _resumen_aplicacion()
    partes += partes_adicionales
    return "\n\n".join(partes)


def consultar_arex_stream(pregunta: str, contexto: str, historial: list[dict]):
    """Genera texto incremental con las herramientas automáticas de Gemini.

    Los fragmentos previos a una llamada de herramienta se conservan en la
    respuesta visible; no se descartan ni se sustituyen después de la llamada.
    """
    api_key = obtener_api_key()
    if not api_key:
        raise RuntimeError(
            "No encuentro GEMINI_API_KEY. Coloca tu clave en el archivo .env "
            "con el formato GEMINI_API_KEY=tu_clave."
        )
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError("Falta instalar google-genai. Ejecuta: pip install -r requirements.txt") from exc

    model = MODELO_DEFAULT
    client = genai.Client(api_key=api_key)
    bloques = ["CONTEXTO ACTUAL DE LA APLICACIÓN:\n" + contexto]
    for item in historial[-8:]:
        role = "Usuario" if item.get("role") == "user" else "Arex"
        bloques.append(f"{role}: {item.get('content', '')}")
    bloques.append("Usuario: " + pregunta)
    prompt = "\n\n".join(bloques)

    def _generar(con_herramientas: bool):
        config: dict = {"system_instruction": SYSTEM_INSTRUCTION, "max_output_tokens": 4096}
        if con_herramientas:
            from core.arex_herramientas import HERRAMIENTAS
            from google.genai import types
            config["tools"] = HERRAMIENTAS
            config["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(maximum_remote_calls=8)
        for fragmento in client.models.generate_content_stream(model=model, contents=prompt, config=config):
            texto = ""
            try:
                texto = fragmento.text or ""
            except (AttributeError, ValueError):
                pass
            if not texto:
                for candidato in getattr(fragmento, "candidates", None) or []:
                    contenido = getattr(candidato, "content", None)
                    for parte in getattr(contenido, "parts", None) or []:
                        texto += getattr(parte, "text", "") or ""
            if texto:
                yield texto

    try:
        emitio_texto = False
        try:
            for fragmento in _generar(True):
                emitio_texto = emitio_texto or bool(fragmento.strip())
                yield fragmento
        except Exception as exc:
            # Un reintento tras emitir texto duplicaría una respuesta parcial.
            if emitio_texto:
                raise RuntimeError(
                    "La respuesta se interrumpió después de comenzar; no se reintentó para evitar duplicados."
                ) from exc
            if st.session_state.get("arex_efectos_turno"):
                raise RuntimeError(
                    "Ocurrió un error al procesar una herramienta; no se reintentó porque ya pudo modificar la sesión."
                ) from exc
            try:
                for fragmento in _generar(False):
                    emitio_texto = emitio_texto or bool(fragmento.strip())
                    yield fragmento
            except Exception as exc:
                if emitio_texto:
                    raise RuntimeError(
                        "La respuesta se interrumpió después de comenzar; no se reintentó para evitar duplicados."
                    ) from exc
                raise RuntimeError("No se pudo completar la respuesta de Gemini.") from exc
        if not emitio_texto:
            raise RuntimeError("Gemini no devolvió texto. Intenta reformular la pregunta.")
    finally:
        try:
            client.close()
        except Exception:
            pass


def consultar_arex(pregunta: str, contexto: str, historial: list[dict]) -> str:
    """Envía la consulta y devuelve la respuesta completa por compatibilidad."""
    return "".join(consultar_arex_stream(pregunta, contexto, historial)).strip()


def transcribir_audio_arex(audio: bytes) -> str:
    """Transcribe un WAV en español con el modelo configurado, sin guardar el audio."""
    api_key = obtener_api_key()
    if not api_key:
        raise RuntimeError("No encuentro GEMINI_API_KEY. Coloca tu clave en el archivo .env con el formato GEMINI_API_KEY=tu_clave.")
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError("Falta instalar google-genai. Ejecuta: pip install -r requirements.txt") from exc

    cliente = genai.Client(api_key=api_key)
    try:
        parte_audio = types.Part.from_bytes(data=audio, mime_type="audio/wav")
        respuesta = cliente.models.generate_content(
            model=MODELO_DEFAULT,
            contents=[
                "Transcribe literalmente este audio en español. Devuelve solo la transcripción, sin comentarios ni explicaciones.",
                parte_audio,
            ],
            config={"max_output_tokens": 256, "temperature": 0},
        )
        return (respuesta.text or "").strip()
    finally:
        try:
            cliente.close()
        except Exception:
            pass


