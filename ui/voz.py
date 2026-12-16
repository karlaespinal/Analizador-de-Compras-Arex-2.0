"""Interfaz y componente de voz para el chat de Arex."""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path

import streamlit as st

from core.voz import limpiar_texto_tts, partir_en_frases, streamlit_acepta_audio

DIRECTORIO_COMPONENTE = Path(__file__).resolve().parent / "voz_componente"
IDIOMAS_VOZ = ("es-ES", "es-MX", "es-US", "es-419", "en-US")


@lru_cache(maxsize=1)
def _archivos_componente() -> tuple[str, str, str]:
    return tuple(
        (DIRECTORIO_COMPONENTE / nombre).read_text(encoding="utf-8")
        for nombre in ("index.html", "estilos.css", "app.js")
    )


@lru_cache(maxsize=1)
def _componente():
    import streamlit.components.v2 as components_v2

    html, css, js = _archivos_componente()
    return components_v2.component("arex_voz", html=html, css=css, js=js)


def _preferencias_navegador_cambiadas() -> None:
    resultado = st.session_state.get("arex_voz_browser")
    evento = resultado.get("event") if isinstance(resultado, dict) else None
    if not isinstance(evento, dict) or evento.get("type") != "voice":
        return
    st.session_state["cfg_voz_voz"] = str(evento.get("uri", ""))[:300]
    st.session_state["cfg_voz_nombre"] = str(evento.get("name", ""))[:200]
    from ui.configuraciones import _guardar_y_actualizar_global
    _guardar_y_actualizar_global()


def _numero_preferencia(clave: str, predeterminado: float, minimo: float, maximo: float) -> float:
    try:
        valor = float(st.session_state.get(clave, predeterminado))
    except (TypeError, ValueError, OverflowError):
        return predeterminado
    if not math.isfinite(valor):
        return predeterminado
    return min(max(valor, minimo), maximo)


def _datos_voz() -> dict:
    uri = st.session_state.get("cfg_voz_voz", "")
    nombre = st.session_state.get("cfg_voz_nombre", "")
    return {
        "idioma": st.session_state.get("cfg_voz_idioma", "es-419")
        if st.session_state.get("cfg_voz_idioma") in IDIOMAS_VOZ else "es-419",
        "uri": str(uri)[:300] if uri is not None else "",
        "nombre": str(nombre)[:200] if nombre is not None else "",
        "velocidad": _numero_preferencia("cfg_voz_velocidad", 1.0, 0.7, 1.5),
        "tono": _numero_preferencia("cfg_voz_tono", 1.0, 0.8, 1.2),
        "volumen": _numero_preferencia("cfg_voz_volumen", 1.0, 0.0, 1.0),
    }


def render_lector(mensaje_id: str, markdown: str, automatico: bool = False) -> None:
    if st.session_state.get("cfg_voz_tts") is False:
        return
    texto = limpiar_texto_tts(markdown)
    if not texto:
        return
    try:
        _componente()(
            data={
                "mode": "reader",
                "chunks": partir_en_frases(texto),
                "message_id": mensaje_id,
                "auto_play": bool(automatico),
                "cancel_epoch": int(st.session_state.get("arex_tts_cancel_epoch", 0)),
                **_datos_voz(),
            },
            default={"event": None},
            key=f"arex_voz_lectura_{mensaje_id}",
            height=42,
        )
    except Exception:
        return


def render_lector_stream(
    placeholder, mensaje_id: str, frases: list[str], terminado: bool,
    metricas: dict | None = None,
) -> None:
    """Actualiza el lector persistente con los nuevos fragmentos del turno."""
    if not (
        st.session_state.get("cfg_voz_tts") is True
        and st.session_state.get("cfg_voz_auto") is True
        and st.session_state.get("cfg_voz_stream") is True
    ):
        return
    try:
        with placeholder.container():
            _componente()(
                data={
                    "mode": "stream",
                    "chunks": list(frases),
                    "message_id": mensaje_id,
                    "done": bool(terminado),
                    "auto_play": True,
                    "cancel_epoch": int(st.session_state.get("arex_tts_cancel_epoch", 0)),
                    "metricas": dict(metricas or {}),
                    **_datos_voz(),
                },
                default={"event": None},
                key=f"arex_voz_lectura_{mensaje_id}",
                height=42,
            )
    except Exception:
        return


def _valor_numerico(clave: str, predeterminado: float, minimo: float, maximo: float) -> None:
    st.session_state[clave] = _numero_preferencia(clave, predeterminado, minimo, maximo)


def render_configuracion() -> None:
    from ui.configuraciones import _guardar_y_actualizar_global

    with st.expander("Voz de Arex", expanded=False):
        defaults = {
            "cfg_voz_mic": True,
            "cfg_voz_tts": True,
            "cfg_voz_auto": False,
            "cfg_voz_stream": True,
            "cfg_voz_idioma": "es-419",
            "cfg_voz_voz": "",
            "cfg_voz_nombre": "",
            "cfg_voz_velocidad": 1.0,
            "cfg_voz_tono": 1.0,
            "cfg_voz_volumen": 1.0,
        }
        for clave, valor in defaults.items():
            st.session_state.setdefault(clave, valor)
            if st.session_state.get(clave) is None or (
                clave in {"cfg_voz_mic", "cfg_voz_tts", "cfg_voz_auto", "cfg_voz_stream"}
                and not isinstance(st.session_state.get(clave), bool)
            ):
                st.session_state[clave] = valor
        if st.session_state.get("cfg_voz_idioma") not in IDIOMAS_VOZ:
            st.session_state["cfg_voz_idioma"] = "es-419"
        _valor_numerico("cfg_voz_velocidad", 1.0, 0.7, 1.5)
        _valor_numerico("cfg_voz_tono", 1.0, 0.8, 1.2)
        _valor_numerico("cfg_voz_volumen", 1.0, 0.0, 1.0)

        from ui.estilos import tarjeta

        with tarjeta("cfg_voz_arex"):
            st.caption("El micrófono graba en el navegador; el audio se envía a Google Gemini únicamente para transcribirlo.")
            st.checkbox(
                "Activar micrófono en el chat",
                key="cfg_voz_mic",
                disabled=not streamlit_acepta_audio(),
                on_change=_guardar_y_actualizar_global,
            )
            st.checkbox(
                "Activar lectura en voz alta",
                key="cfg_voz_tts",
                on_change=_guardar_y_actualizar_global,
            )
            st.checkbox(
                "Leer respuestas automáticamente",
                key="cfg_voz_auto",
                disabled=not st.session_state.get("cfg_voz_tts", True),
                on_change=_guardar_y_actualizar_global,
            )
            st.checkbox(
                "Leer mientras Arex responde (en tiempo real)",
                key="cfg_voz_stream",
                disabled=not (
                    st.session_state.get("cfg_voz_tts", True)
                    and st.session_state.get("cfg_voz_auto", False)
                ),
                on_change=_guardar_y_actualizar_global,
            )
            if not streamlit_acepta_audio():
                st.warning("Actualiza Streamlit a ≥ 1.52 para usar la voz en el chat. La entrada de texto seguirá disponible.")
            idioma, voz = st.columns(2)
            idioma.selectbox(
                "Idioma/acento", IDIOMAS_VOZ,
                key="cfg_voz_idioma", on_change=_guardar_y_actualizar_global,
            )
            voz.caption(f"Voz seleccionada: {st.session_state.get('cfg_voz_nombre') or 'recomendada por el navegador'}")
            velocidad, tono, volumen = st.columns(3)
            velocidad.slider(
                "Velocidad", 0.7, 1.5, step=0.1, key="cfg_voz_velocidad",
                on_change=_guardar_y_actualizar_global,
            )
            tono.slider(
                "Tono", 0.8, 1.2, step=0.05, key="cfg_voz_tono",
                on_change=_guardar_y_actualizar_global,
            )
            volumen.slider(
                "Volumen", 0.0, 1.0, step=0.05, key="cfg_voz_volumen",
                on_change=_guardar_y_actualizar_global,
            )
            st.caption("Las voces en línea pueden enviar el texto leído al proveedor del navegador. Usa una voz local si el contenido es sensible.")
            try:
                _componente()(
                    data={
                        "mode": "settings",
                        "streamlit_version": st.__version__,
                        "streamlit_audio_supported": streamlit_acepta_audio(),
                        **_datos_voz(),
                    },
                    default={"event": None},
                    key="arex_voz_browser",
                    height=360,
                    on_event_change=_preferencias_navegador_cambiadas,
                )
            except Exception:
                st.info("La selección de voces y el diagnóstico del navegador requieren Streamlit con componentes v2. La entrada de texto continúa disponible.")