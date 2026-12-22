"""Acceso a los proveedores de IA para el chat web."""

from collections.abc import Iterator
import json
import re

import numpy as np
import pandas as pd

from core.arex_prompt import FORECAST_INTERPRETATION_INSTRUCTION, WEB_CHAT_SYSTEM_INSTRUCTION


def summarize_dataset(dataframe: pd.DataFrame) -> dict[str, object]:
    """Calcula contexto verificable en backend sin enviar filas individuales a Gemini."""
    summary: dict[str, object] = {
        "rows": int(len(dataframe)),
        "columns": [str(column) for column in dataframe.columns[:40]],
        "omitted_columns": max(0, len(dataframe.columns) - 40),
        "numeric": {},
        "categorical": {},
    }
    for column in dataframe.columns[:40]:
        series = dataframe[column]
        numeric = pd.to_numeric(series, errors="coerce")
        numeric = numeric.where(np.isfinite(numeric))
        numeric_count = int(numeric.notna().sum())
        if numeric_count and numeric_count >= max(1, int(len(series) * 0.5)):
            values = numeric.dropna()
            q1, q3 = values.quantile([0.25, 0.75]).tolist()
            iqr = q3 - q1
            summary["numeric"][str(column)] = {
                "count": numeric_count,
                "missing": int(len(series) - numeric_count),
                "mean": float(values.mean()),
                "median": float(values.median()),
                "std": float(values.std()) if numeric_count > 1 else 0.0,
                "min": float(values.min()),
                "q1": float(q1),
                "q3": float(q3),
                "max": float(values.max()),
                "iqr_outliers": int(((values < q1 - 1.5 * iqr) | (values > q3 + 1.5 * iqr)).sum()),
            }
        elif series.nunique(dropna=True) <= 100:
            top = series.dropna().astype("string").value_counts().head(8)
            if not top.empty:
                summary["categorical"][str(column)] = [
                    {"value": str(value)[:100], "count": int(count)} for value, count in top.items()
                ]
    return summary


def transcribe_audio(audio: bytes, mime_type: str, api_key: str, model: str) -> str:
    """Transcribe una grabación temporal con Gemini sin persistirla en disco."""
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError("Falta instalar google-genai en el entorno del backend.") from exc

    client = genai.Client(api_key=api_key, http_options=genai.types.HttpOptions(
        timeout=45000, retry_options=genai.types.HttpRetryOptions(attempts=1)))
    try:
        part = genai.types.Part.from_bytes(data=audio, mime_type=mime_type)
        response = client.models.generate_content(
            model=model,
            contents=["Transcribe literalmente el audio, conserva el idioma original y devuelve solo la transcripción.", part],
        )
        transcript = (response.text or "").strip()
        if not transcript:
            raise ValueError("Gemini no detectó voz inteligible en la grabación.")
        return transcript[:4000]
    finally:
        try:
            client.close()
        except Exception:
            pass


def stream_arex_response(
    message: str,
    history: list[dict[str, str]],
    api_key: str,
    model: str,
    system_instruction: str | None = None,
) -> Iterator[str]:
    """Genera texto incremental sin importar el estado ni las herramientas de Streamlit."""
    try:
        from google import genai
    except ImportError as exc:
        raise RuntimeError("Falta instalar google-genai en el entorno del backend.") from exc

    client = genai.Client(api_key=api_key)
    contents = [
        {
            "role": "user" if item["role"] == "user" else "model",
            "parts": [{"text": item["content"]}],
        }
        for item in history[-8:]
    ]
    contents.append({"role": "user", "parts": [{"text": message}]})

    try:
        for chunk in client.models.generate_content_stream(
            model=model,
            contents=contents,
            config={
                "system_instruction": system_instruction or WEB_CHAT_SYSTEM_INSTRUCTION,
                "max_output_tokens": 512 if system_instruction else 2048,
            },
        ):
            text = ""
            try:
                text = chunk.text or ""
            except (AttributeError, ValueError):
                pass
            if not text:
                for candidate in getattr(chunk, "candidates", None) or []:
                    content = getattr(candidate, "content", None)
                    for part in getattr(content, "parts", None) or []:
                        text += getattr(part, "text", "") or ""
            if text:
                yield text
    finally:
        try:
            client.close()
        except Exception:
            pass


def stream_arex_response_with_tools(
    message: str,
    history: list[dict[str, str]],
    api_key: str,
    model: str,
    *,
    owner_id: str,
    dataset_id: str | None,
    company_id: str | None,
    section: str = "",
    context=None,
    provider='gemini',
) -> Iterator[dict[str, object]]:
    """Llama funciones backend con despacho manual y devuelve vistas previas de edición para confirmar."""
    from backend.services.arex_agent.transport import Chat
    from backend.services.arex_tools import AREX_TOOL_DECLARATIONS
    from time import monotonic
    from backend.services.arex_agent.context import Context
    from backend.services.arex_agent.orchestrator import Plan, redact
    from backend.services.arex_agent.registry import TOOLS, decode_maps
    from backend.services.arex_agent import gemini

    plan = Plan(context or Context(owner_id, dataset_id, company_id, section))

    ctx = plan.context

    def enabled(item):
        name = item["name"]
        tool = TOOLS[name]
        if not ctx.data_enabled:
            return name == "navegar"
        if ctx.section == "proyectado" and name in {"editar_datos", "transformar_datos"}:
            return False
        if tool.confirmation and not ctx.writable:
            return False
        if tool.module == "business":
            return bool(ctx.publication)
        if ctx.publication:
            return name == "navegar"
        if tool.module == "integration":
            return bool(ctx.integration_id)
        if tool.module == "related":
            return bool(ctx.connection_id)
        if name in {"ranking_ventas", "buscar_articulos", "preparar_reporte"}:
            return bool(ctx.dataset_id or ctx.result_id or not ctx.conversation_id)
        if tool.module == "projected" or name == "proponer_compra_pronosticada":
            return bool(ctx.result_id or not ctx.conversation_id)
        return bool(ctx.dataset_id or name == "navegar")

    allowed = {item["name"]: item for item in AREX_TOOL_DECLARATIONS if enabled(item)}
    compatible = False
    completed = []
    provider_seconds = 0.0
    consumed = 0
    message = redact(message)
    history = [{**item, "content": redact(item["content"])} for item in history]
    contents = [
        {"role": "user" if item["role"] == "user" else "model", "parts": [{"text": item["content"]}]}
        for item in history[-8:]
    ]
    contents.append({"role": "user", "parts": [{"text": message}]})

    if provider == "gemini":
        from google import genai
        from google.genai import types
        config = gemini.native_config(types, allowed)
        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=45000, retry_options=types.HttpRetryOptions(attempts=1)))
    else:
        client = Chat(provider, api_key, model, history, message)

    try:
        for _ in range(13):
            if monotonic() > plan.deadline:
                yield {"type": "text", "text": "Se agotó el tiempo del plan. Solicita un análisis más acotado."}
                return
            started = monotonic()
            if provider == "gemini" and not compatible:
                try:
                    response = client.models.generate_content(model=model, contents=contents, config=config)
                except Exception as exc:
                    if not gemini.can_recover(exc):
                        raise
                    gemini.log_recovery(completed)
                    compatible = True
            if provider != "gemini":
                text, calls = client.turn(allowed)
            elif compatible:
                text, calls = gemini.compatible_turn(client, model, types, allowed, message, history, completed)
            else:
                candidate = (getattr(response, "candidates", None) or [None])[0]
                model_content = getattr(candidate, "content", None)
                calls = [part.function_call for part in (getattr(model_content, "parts", None) or [])
                         if getattr(part, "function_call", None) is not None]
                if calls:
                    contents.append(model_content)
                else:
                    text = (getattr(response, "text", None) or "").strip()
            provider_seconds += monotonic() - started
            if monotonic() > plan.deadline:
                raise TimeoutError()
            if len(calls) > 12 - len(plan.steps):
                raise ValueError("Demasiadas herramientas por solicitud.")
            if provider != "gemini":
                usage = client.usage
            elif not compatible:
                meta = getattr(response, "usage_metadata", None)
                usage = {"total_tokens": getattr(meta, "total_token_count", None)}
            else:
                usage = {}
            counts = {k: v for k, v in usage.items() if type(v) is int and k in {
                "input_tokens", "output_tokens", "prompt_tokens", "completion_tokens", "total_tokens"}}
            if counts:
                consumed += counts.get("total_tokens", sum(counts.values()))
                yield {"type": "usage", "usage": counts}
                if consumed > 64000 and calls:
                    yield {"type": "text", "text": "Se alcanzó el presupuesto de la consulta. Reduce el alcance."}
                    return
            if not calls:
                if text:
                    yield {"type": "text", "text": redact(text.replace(api_key, "[reservado]") if len(api_key) >= 20 else text)[:12000]}
                elif not plan.events:
                    yield {"type": "text", "text": "AREX no recibió texto ni una consulta válida. Intenta una pregunta más concreta."}
                yield from plan.events
                return
            parts = []
            for call in calls:
                name = str(call.name or "")
                try:
                    if call.args is not None and not isinstance(call.args, dict):
                        raise ValueError("Argumentos inválidos.")
                    args = dict(call.args or {})
                    if name not in allowed:
                        raise ValueError("La herramienta requiere otra fuente o permisos.")
                    args = decode_maps(allowed[name]["parameters_json_schema"], args)
                    if ctx.conversation_id:
                        yield {"type": "tool", "tool": {"name": name, "state": "running"}}
                    response_data = {"result": plan.run(name, args)}
                    if ctx.conversation_id:
                        yield {"type": "tool", "tool": {"name": name, "state": "pending" if plan.pending else "completed"}}
                except Exception as exc:
                    if ctx.conversation_id:
                        yield {"type": "tool", "tool": {"name": name if name in allowed else "desconocida", "state": "failed"}}
                    detail = "Revisa permisos, columnas, filtros, selección y versión."
                    if type(exc) is ValueError and name in TOOLS and TOOLS[name].module in {"data", "projected", "dashboard"}:
                        detail = redact(str(exc))[:250]
                    yield {"type": "text", "text": f"No pude completar el paso. {detail} No apliqué cambios."}
                    return
                if plan.pending:
                    break
                completed.append({"tool": name, "args": args, **response_data})
                if provider != "gemini":
                    parts.append((call, response_data))
                elif not compatible:
                    part = types.Part.from_function_response(name=name, response=response_data)
                    if getattr(call, "id", None):
                        part.function_response.id = call.id
                    parts.append(part)
            if parts and provider != "gemini":
                client.results(parts)
            elif parts:
                contents.append(types.Content(role="tool", parts=parts))
            if plan.pending:
                action = plan.events[-1]["action"]
                if action.get("module") == "projected":
                    text = f"Propuesta de Proyectado para {action['affected_rows']} artículos."
                    if action.get("units") is not None:
                        text += f" Variación de compra de {action['units']:g} unidades."
                    text += " Revisa la propuesta pendiente antes de confirmar."
                else:
                    text = "Revisa la propuesta pendiente antes de confirmar."
                yield {"type": "text", "text": text}
                yield from plan.events
                return
        yield {"type": "text", "text": "Se alcanzó el límite del plan. Divide la solicitud."}
    except Exception as exc:
        if plan.steps:
            # Una caída tras ejecutar herramientas no debe repetir el plan en otro proveedor.
            raise RuntimeError("Se interrumpió el plan de AREX.") from exc
        raise
    finally:
        ctx.provider_ms += round(provider_seconds * 1000, 2)
        ctx.reported_usage += consumed
        try:
            client.close()
        except Exception:
            pass


def interpretar_pronostico_arex(contexto: dict, api_key: str, model: str, provider="gemini") -> str | None:
    """Interpreta solo métricas calculadas y rechaza respuestas con cifras o dirección contradictoria."""
    campos_permitidos = (
        "nivel", "comportamiento", "direccion", "metodo_utilizado", "metodo_automatico",
        "criterio_automatico", "comparacion_disponible", "pronostico_disponible",
        "precision_disponible", "variacion_reciente", "variacion_historica", "coeficiente_variacion",
        "promedio_historico", "ventas_historicas", "pronostico_proximo_periodo",
        "mae_validacion", "wape_validacion", "forecast_bias",
    )
    contexto_seguro = {campo: contexto.get(campo) for campo in campos_permitidos}
    mensaje = (
        "Interpreta cualitativamente este resumen JSON de un pronóstico ya calculado. "
        "Limítate al comportamiento, a la comparación de métodos y a sus limitaciones; no repitas ningún valor numérico.\n"
        + json.dumps(contexto_seguro, ensure_ascii=False, allow_nan=False)
    )
    if provider == "gemini":
        respuesta = "".join(stream_arex_response(
            mensaje, [], api_key, model, system_instruction=FORECAST_INTERPRETATION_INSTRUCTION,
        )).strip()
    else:
        from backend.services.arex_agent.transport import complete
        respuesta = complete(provider, api_key, model, mensaje, FORECAST_INTERPRETATION_INSTRUCTION)
    if not respuesta or len(respuesta) > 600:
        return None
    numeros = re.compile(
        r"(?:\d|[%$€]|\b(?:cero|uno|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|"
        r"trece|catorce|quince|veinte|treinta|cien|ciento|mil|docena)\b)",
        re.IGNORECASE,
    )
    if numeros.search(respuesta):
        return None
    comportamiento = str(contexto_seguro.get("comportamiento") or "").casefold()
    texto = respuesta.casefold()
    if "creciente" in comportamiento and re.search(r"disminu|decrec|caíd|cae|reducc|baj", texto):
        return None
    if "decreciente" in comportamiento and re.search(r"crec|aument|increment", texto):
        return None
    if "estable" in comportamiento and re.search(r"crec|disminu|decrec|aument", texto):
        return None
    return respuesta
