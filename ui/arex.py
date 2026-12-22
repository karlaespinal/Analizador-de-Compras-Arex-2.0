"""Chatbot flotante de Arex (esquina inferior derecha).

* Botón flotante con pulso suave que invita a abrir la conversación.
* Saludo al iniciar: globo de bienvenida + primer mensaje dentro del chat.
* Panel de conversación con burbujas, sugerencias rápidas e indicador de "escribiendo".
"""
from __future__ import annotations

import html
from datetime import datetime
import time

import streamlit as st

from core.arex import construir_contexto, consultar_arex, consultar_arex_stream, obtener_api_key, transcribir_audio_arex
from core.arex_herramientas import deshacer_ultimo_cambio, hay_respaldos, limpiar_turno
from core.estado import obtener_mapeo
from core.voz import MAX_AUDIO_BYTES, SegmentadorTTS, normalizar_entrada_chat, streamlit_acepta_audio, validar_audio_wav
from ui import catalogo_graficos as cg
from ui import graficos as gf
from ui.estilos import mostrar_df
from ui.voz import render_lector, render_lector_stream

SECCIONES = ["Todo (visión general)", "Dashboard", "Datos lineal", "Tablas relacionadas", "Configuraciones"]

# id de gráfico -> clave de su tarjeta en el Dashboard (para el resalte visual)
_TARJETA = {"estado": "estado", "procedencia": "proc", "ventas": "ventas", "grupos": "grupos",
            "tendencia": "tend", "lead": "lead", "rotacion": "rotacion"}

SUGERENCIAS = [
    ("📊", "Hazme un resumen del inventario"),
    ("🚨", "¿Qué productos están en rotura o bajo mínimo?"),
    ("🛒", "¿Qué debería comprar primero y por qué?"),
]

STREAMLIT_VOZ_DISPONIBLE = streamlit_acepta_audio()

CSS = """
<style>
/* ======================= Botón flotante (FAB) ======================= */
.st-key-arex_fab {
    position: fixed; right: 24px; bottom: 24px; z-index: 1000010;
    width: fit-content !important; isolation: isolate;
}
.st-key-arex_fab [data-testid="stElementContainer"],
.st-key-arex_fab [data-testid="element-container"] { width: fit-content !important; }
.st-key-arex_fab button {
    height: 56px; padding: 0 24px 0 18px; border: 0 !important; border-radius: 999px;
    background: linear-gradient(135deg, #4F46E5 0%, #6366F1 50%, #0EA5E9 120%) !important;
    box-shadow: 0 12px 28px -8px rgba(79, 70, 229, .65), 0 2px 6px rgba(15, 23, 42, .12);
    transition: transform .16s ease, box-shadow .16s ease;
    position: relative; overflow: visible;
}
.stApp .st-key-arex_fab [data-testid^="stBaseButton-"]:hover {
    background: linear-gradient(135deg, #4338CA 0%, #4F46E5 48%, #0284C7 120%) !important;
    transform: translateY(-3px) scale(1.05);
    box-shadow: 0 18px 34px -8px rgba(37, 99, 235, .78);
}
.st-key-arex_fab button:active { transform: scale(.97); }
.st-key-arex_fab button, .st-key-arex_fab button * { color: #fff !important; }
.st-key-arex_fab button p { font-size: 1rem; font-weight: 700; letter-spacing: .01em; margin: 0; }
/* punto verde "en línea" */
.st-key-arex_fab button::after {
    content: ""; position: absolute; top: 4px; right: 4px; width: 13px; height: 13px; border-radius: 50%;
    background: #22C55E; border: 2.5px solid #fff; box-shadow: 0 0 0 0 rgba(34, 197, 94, .6);
    animation: arexOnline 2.6s ease-in-out infinite;
}
/* ondas pulsantes suaves detrás del botón */
.st-key-arex_fab::before, .st-key-arex_fab::after {
    content: ""; position: absolute; inset: 0; z-index: -1; border-radius: 999px;
    background: radial-gradient(closest-side, rgba(99, 102, 241, .55), rgba(14, 165, 233, .25));
    animation: arexPulso 3.2s cubic-bezier(.3, .0, .4, 1) infinite; pointer-events: none;
}
.st-key-arex_fab::after { animation-delay: 1.6s; }
/* con el panel abierto el pulso se calma */
.stApp:has(.st-key-arex_panel) .st-key-arex_fab::before,
.stApp:has(.st-key-arex_panel) .st-key-arex_fab::after { animation: none; opacity: 0; }
.stApp:has(.st-key-arex_panel) .st-key-arex_fab { display: none !important; }

@keyframes arexPulso {
    0%   { transform: scale(1, 1);       opacity: .55; }
    70%  { transform: scale(1.32, 1.7);  opacity: 0; }
    100% { transform: scale(1.32, 1.7);  opacity: 0; }
}
@keyframes arexOnline {
    0%, 100% { box-shadow: 0 0 0 0 rgba(34, 197, 94, .55); }
    50%      { box-shadow: 0 0 0 6px rgba(34, 197, 94, 0); }
}

/* ======================= Globo de saludo ======================= */
.st-key-arex_teaser {
    position: fixed; right: 24px; bottom: 94px; z-index: 1000005; width: min(300px, calc(100vw - 48px)) !important;
    opacity: 0; visibility: hidden; transform-origin: bottom right;
    animation: arexTeaser 14s ease .8s both; pointer-events: none;
}
.arex-teaser {
    position: relative; background: #fff; border: 1px solid #E3E6F0; border-radius: 18px 18px 4px 18px;
    padding: 13px 16px; box-shadow: 0 18px 40px -14px rgba(49, 46, 129, .45);
    font-size: .9rem; line-height: 1.45; color: #334155;
}
.arex-teaser b { display: block; color: #1E1B4B; font-size: .98rem; margin-bottom: 2px; }
@keyframes arexTeaser {
    0%   { opacity: 0; visibility: visible; transform: translateY(14px) scale(.92); }
    4%   { opacity: 1; visibility: visible; transform: translateY(0) scale(1.02); }
    6%   { transform: scale(1); }
    90%  { opacity: 1; visibility: visible; transform: translateY(0) scale(1); }
    100% { opacity: 0; visibility: hidden; transform: translateY(8px) scale(.96); }
}

/* ======================= Panel de conversación ======================= */
.st-key-arex_panel {
    position: fixed; right: 24px; bottom: 94px; z-index: 1000000;
    width: min(370px, calc(100vw - 24px)) !important; max-height: calc(100dvh - 108px);
    background: #fff; border: 1px solid #E3E6F0; border-radius: 22px; overflow: hidden;
    box-shadow: 0 30px 70px -18px rgba(30, 27, 75, .45), 0 4px 16px rgba(15, 23, 42, .08);
    padding: 0 !important; gap: 0 !important; overflow: hidden;
    transform-origin: bottom right; will-change: transform, opacity;
    animation: arexAbrir .2s cubic-bezier(.2, .8, .2, 1) both;
}
@keyframes arexAbrir {
    from { opacity: 0; transform: translateY(18px) scale(.9); }
    to   { opacity: 1; transform: translateY(0) scale(1); }
}
.st-key-arex_panel [data-testid="stMarkdownContainer"] p { margin: 0; }

.arex-head {
    display: flex; align-items: center; gap: 12px; padding: 16px 18px;
    padding-right: 60px;
    background: linear-gradient(120deg, #312E81 0%, #4F46E5 60%, #0EA5E9 140%); color: #fff;
    cursor: grab; touch-action: none; user-select: none; -webkit-user-select: none;
}
html.arex-dragging, html.arex-dragging * { user-select: none !important; cursor: grabbing !important; }
.st-key-arex_panel .st-key-arex_head_close {
    position: absolute !important; top: 13px; right: 13px; z-index: 3;
    width: 36px !important; height: 36px !important;
}
.st-key-arex_head_close [data-testid="stElementContainer"] { width: 36px !important; }
.st-key-arex_head_close button {
    width: 36px; min-height: 36px; height: 36px; padding: 0;
    border: 1px solid rgba(255, 255, 255, .4) !important; border-radius: 11px;
    background: rgba(255, 255, 255, .14) !important; color: #fff !important;
}
.st-key-arex_head_close button:hover { background: rgba(255, 255, 255, .26) !important; }
.arex-avatar {
    width: 44px; height: 44px; border-radius: 14px; background: rgba(255, 255, 255, .18);
    border: 1px solid rgba(255, 255, 255, .35); display: flex; align-items: center; justify-content: center;
    font-size: 1.5rem; animation: arexFlota 4s ease-in-out infinite;
}
@keyframes arexFlota { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-3px); } }
.arex-nombre { font-size: 1.08rem; font-weight: 800; letter-spacing: -.01em; color: #fff !important; line-height: 1.1; }
.arex-estado { font-size: .78rem; color: rgba(255, 255, 255, .85) !important; margin-top: 3px; display: flex; align-items: center; gap: 6px; }
.arex-estado i { width: 8px; height: 8px; border-radius: 50%; background: #4ADE80; display: inline-block; animation: arexOnline 2.6s ease-in-out infinite; }
.arex-estado i.off { background: #FBBF24; animation: none; }

.st-key-arex_bar { padding: 10px 14px 6px; gap: .5rem; background: #F8FAFC; border-bottom: 1px solid #EEF0F5; }
.st-key-arex_bar [data-baseweb="select"] > div { min-height: 36px; font-size: .85rem; }
.st-key-arex_bar button { height: 36px; min-height: 36px; padding: 0 10px; }

.st-key-arex_msgs { padding: 14px 14px 6px !important; background: #fff; min-height: 150px; max-height: min(260px, calc(100dvh - 300px)) !important; }
.st-key-arex_msgs [data-testid="stChatMessage"] {
    background: #F1F5F9; border-radius: 16px 16px 16px 4px; padding: .55rem 1rem .8rem .85rem; gap: .6rem;
    width: fit-content !important; max-width: 90% !important; min-width: 0; margin: 0 0 .65rem;
    box-sizing: border-box; font-size: .82rem; line-height: 1.45;
    animation: arexMsg .35s ease both; align-items: flex-start;
}
.st-key-arex_msgs [data-testid="stChatMessage"] > div:last-child { min-width: 0; max-width: 100%; overflow-wrap: anywhere; }
.st-key-arex_msgs [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] {
    position: relative; top: -2px; min-width: 0; max-width: 100%; overflow-wrap: anywhere; word-break: break-word;
}
.st-key-arex_msgs [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"] * {
    max-width: 100%; overflow-wrap: anywhere; word-break: break-word; box-sizing: border-box;
}
.st-key-arex_msgs [data-testid="stChatMessage"] p { margin-bottom: .3rem; font-size: .82rem; line-height: 1.4; }
.st-key-arex_msgs [data-testid="stChatMessage"] p:last-child { margin-bottom: 0; }
.st-key-arex_msgs [data-testid="stChatMessage"] li { font-size: .82rem; line-height: 1.4; }
.st-key-arex_msgs [data-testid="stChatMessage"] pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.st-key-arex_msgs [data-testid="stChatMessage"] h1, .st-key-arex_msgs [data-testid="stChatMessage"] h2, .st-key-arex_msgs [data-testid="stChatMessage"] h3 { font-size: .9rem; }
.st-key-arex_msgs [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
    background: linear-gradient(135deg, #4F46E5, #6366F1); border-radius: 16px 16px 4px 16px;
    margin-left: auto; margin-right: 0; flex-direction: row-reverse;
}
.st-key-arex_msgs [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]),
.st-key-arex_msgs [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) * { color: #fff !important; }
.st-key-arex_msgs [data-testid="stChatMessageAvatarUser"] { display: none; }
.st-key-arex_msgs [data-testid="stChatMessageAvatarAssistant"] { background: #EEF2FF; }
@keyframes arexMsg { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: translateY(0); } }

.arex-typing { display: inline-flex; gap: 5px; padding: 8px 2px; }
.arex-typing span { width: 8px; height: 8px; border-radius: 50%; background: #6366F1; opacity: .35; animation: arexPunto 1.2s infinite ease-in-out; }
.arex-typing span:nth-child(2) { animation-delay: .18s; }
.arex-typing span:nth-child(3) { animation-delay: .36s; }
@keyframes arexPunto { 0%, 80%, 100% { transform: translateY(0); opacity: .3; } 40% { transform: translateY(-5px); opacity: 1; } }

.arex-sug-t { font-size: .74rem; font-weight: 700; color: #64748B; text-transform: uppercase; letter-spacing: .05em; margin: 6px 2px 2px; }
.st-key-arex_sugs { gap: .45rem; }
.st-key-arex_sugs button {
    width: 100%; justify-content: flex-start; text-align: left; border-radius: 12px; border: 1px solid #C7D2FE;
    background: #F5F7FF; padding: 8px 12px; min-height: 38px; transition: all .2s ease;
}
.st-key-arex_sugs button:hover { background: #EEF2FF; border-color: #6366F1; transform: translateX(3px); }
.st-key-arex_sugs button p { font-size: .85rem; font-weight: 600; color: #3730A3; }

.st-key-arex_foot { padding: 8px 14px 4px; gap: .3rem; background: #fff; border-top: 1px solid #EEF0F5; }
.st-key-arex_foot [data-testid="stChatInput"] { border-radius: 14px; overflow: visible; min-width: 0; }
.st-key-arex_foot [data-testid="stChatInput"] button { flex: 0 0 36px; min-width: 36px; width: 36px; padding: 0; }
.stApp .st-key-arex_foot [data-testid="stChatInputSubmitButton"] { position: relative; }
.stApp .st-key-arex_foot [data-testid="stChatInputSubmitButton"] svg { opacity: 0 !important; }
.stApp .st-key-arex_foot [data-testid="stChatInputSubmitButton"]::after {
    content: ""; position: absolute; left: 50%; top: 50%; width: 15px; height: 15px;
    background: currentColor; clip-path: polygon(50% 0, 100% 100%, 50% 76%, 0 100%);
    transform: translate(-50%, -50%); pointer-events: none;
}
.arex-nota { font-size: .68rem; color: #94A3B8; text-align: center; padding: 0 6px 8px; line-height: 1.3; }

@media (max-width: 640px) {
    .st-key-arex_fab, .st-key-arex_teaser, .st-key-arex_panel { right: 12px; }
    .st-key-arex_fab { bottom: 12px; }
    .st-key-arex_panel, .st-key-arex_teaser {
        bottom: 78px;
        width: min(350px, calc(100vw - 24px)) !important;
        max-height: calc(100dvh - 92px);
    }
    .st-key-arex_msgs {
        min-height: 90px;
        max-height: calc(100dvh - 280px) !important;
    }
    .arex-head { padding: 11px 60px 11px 13px; }
    .arex-avatar { width: 38px; height: 38px; }
    .st-key-arex_bar { padding: 7px 10px 4px; }
    .st-key-arex_foot { padding: 6px 10px 3px; }
}
@media (max-height: 650px) {
    .st-key-arex_panel { bottom: 72px; max-height: calc(100dvh - 84px); }
    .st-key-arex_msgs { min-height: 70px; max-height: calc(100dvh - 270px) !important; }
}
/* Mientras hay una ventana (alerta de rotura o gráfico ampliado) abierta, Arex se oculta para no taparla */
.stApp:has([data-testid="stDialog"]) .st-key-arex_fab,
.stApp:has([data-testid="stDialog"]) .st-key-arex_panel,
.stApp:has([data-testid="stDialog"]) .st-key-arex_teaser,
.stApp:has(div[role="dialog"]) .st-key-arex_fab,
.stApp:has(div[role="dialog"]) .st-key-arex_panel,
.stApp:has(div[role="dialog"]) .st-key-arex_teaser { visibility: hidden; }
@media (prefers-reduced-motion: reduce) {
    .st-key-arex_fab::before, .st-key-arex_fab::after, .arex-avatar { animation: none !important; }
}
</style>
"""

_SCROLL_JS = """
<script>
(function () {
  var win;
  var doc;
  try {
    win = window.parent;
    doc = win.document;
  } catch (e) {
    return;
  }

  var storageKey = 'arex-panel-position-v1';
  var margin = 12;

  function panelActual() {
    return doc.querySelector('.st-key-arex_panel');
  }

  function readPosition() {
    try {
      var value = JSON.parse(win.sessionStorage.getItem(storageKey));
      if (value && Number.isFinite(value.left) && Number.isFinite(value.top)) return value;
    } catch (e) {}
    return null;
  }

  function viewportBounds() {
    var viewport = win.visualViewport;
    return {
      left: viewport ? viewport.offsetLeft : 0,
      top: viewport ? viewport.offsetTop : 0,
      width: (viewport && viewport.width) || doc.documentElement.clientWidth || win.innerWidth,
      height: (viewport && viewport.height) || doc.documentElement.clientHeight || win.innerHeight
    };
  }

  function clampPosition(panel, left, top) {
    var viewport = viewportBounds();
    var width = panel.offsetWidth || panel.getBoundingClientRect().width;
    var height = panel.offsetHeight || panel.getBoundingClientRect().height;
    return {
      left: Math.max(viewport.left + margin, Math.min(left, Math.max(viewport.left + margin, viewport.left + viewport.width - width - margin))),
      top: Math.max(viewport.top + margin, Math.min(top, Math.max(viewport.top + margin, viewport.top + viewport.height - height - margin)))
    };
  }

  function applyPosition(panel, left, top, persist) {
    var position = clampPosition(panel, left, top);
    panel.style.left = position.left + 'px';
    panel.style.top = position.top + 'px';
    panel.style.right = 'auto';
    panel.style.bottom = 'auto';
    if (persist) {
      try { win.sessionStorage.setItem(storageKey, JSON.stringify(position)); } catch (e) {}
    }
    return position;
  }

  var panel = panelActual();
  var savedPosition = readPosition();
  if (panel && savedPosition) applyPosition(panel, savedPosition.left, savedPosition.top, true);

  if (!doc.__arexDragHandlersRegistered) {
    doc.__arexDragHandlersRegistered = true;
    var drag = null;

    doc.addEventListener('pointerdown', function (event) {
      if (event.button !== 0 || !event.target || !event.target.closest) return;
      var header = event.target.closest('.arex-head');
      var activePanel = header && header.closest('.st-key-arex_panel');
      if (!activePanel || !activePanel.contains(header)) return;
      if (event.target.closest('button, a, input, textarea, select, [role="button"], [contenteditable="true"], [tabindex]:not([tabindex="-1"])')) return;

      var rect = activePanel.getBoundingClientRect();
      drag = {
        header: header,
        panel: activePanel,
        pointerId: event.pointerId,
        offsetX: event.clientX - rect.left,
        offsetY: event.clientY - rect.top,
        left: rect.left,
        top: rect.top,
        moved: false
      };
      try { header.setPointerCapture(event.pointerId); } catch (e) {}
      event.preventDefault();
    }, true);

    doc.addEventListener('pointermove', function (event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      var position = applyPosition(drag.panel, event.clientX - drag.offsetX, event.clientY - drag.offsetY, false);
      if (Math.abs(position.left - drag.left) < 1 && Math.abs(position.top - drag.top) < 1) return;
      drag.moved = true;
      drag.left = position.left;
      drag.top = position.top;
      try { win.sessionStorage.setItem(storageKey, JSON.stringify(position)); } catch (e) {}
      doc.documentElement.classList.add('arex-dragging');
      event.preventDefault();
    }, { capture: true, passive: false });

    function finishDrag(event) {
      if (!drag || event.pointerId !== drag.pointerId) return;
      var completedDrag = drag;
      drag = null;
      doc.documentElement.classList.remove('arex-dragging');
      if (completedDrag.moved) {
        applyPosition(completedDrag.panel, completedDrag.left, completedDrag.top, true);
      }
      try { completedDrag.header.releasePointerCapture(completedDrag.pointerId); } catch (e) {}
    }

    doc.addEventListener('pointerup', finishDrag, true);
    doc.addEventListener('pointercancel', finishDrag, true);
    function reajustarPosicion() {
      var activePanel = panelActual();
      if (!activePanel) return;
      var position = readPosition();
      if (position) {
        applyPosition(activePanel, position.left, position.top, true);
      } else if (activePanel.style.left || activePanel.style.top) {
        var rect = activePanel.getBoundingClientRect();
        applyPosition(activePanel, rect.left, rect.top, true);
      }
    }
    win.addEventListener('resize', reajustarPosicion);
    if (win.visualViewport) {
      win.visualViewport.addEventListener('resize', reajustarPosicion);
      win.visualViewport.addEventListener('scroll', reajustarPosicion);
    }
  }

  function bajar() {
    try {
      var raiz = doc.querySelector('.st-key-arex_msgs');
      if (!raiz) return;
      var nodos = [raiz].concat(Array.prototype.slice.call(raiz.querySelectorAll('*')));
      nodos.forEach(function (n) {
        var o = win.getComputedStyle(n).overflowY;
        if ((o === 'auto' || o === 'scroll') && n.scrollHeight > n.clientHeight) {
          n.scrollTo({ top: n.scrollHeight, behavior: 'smooth' });
        }
      });
    } catch (e) {}
  }
  setTimeout(bajar, 120);
  setTimeout(bajar, 600);
})();
</script>
"""


# ---------------------------------------------------------------------------- utilidades
def _momento() -> str:
    """Saludo según la hora del navegador del usuario (si Streamlit la conoce)."""
    hora = datetime.now().hour
    try:
        from zoneinfo import ZoneInfo

        tz = st.context.timezone
        if tz:
            hora = datetime.now(ZoneInfo(tz)).hour
    except Exception:
        pass
    if hora < 12:
        return "¡Buenos días!"
    if hora < 19:
        return "¡Buenas tardes!"
    return "¡Buenas noches!"


def _mensaje_bienvenida() -> str:
    df = st.session_state.get("df")
    if df is None:
        detalle = ("Aún no hay datos cargados: importa un Excel o CSV en **Datos lineal** "
                   "y los analizamos juntos.")
    else:
        detalle = f"Ya tengo a la vista **{len(df):,} SKUs** para analizar."
    return (f"{_momento()} Soy **Arex**, tu asistente de compras e inventario. "
            f"Puedo ayudarte con stock, proveedores, lead time, mínimos/máximos y tendencias. "
            f"{detalle}\n\n¿Por dónde empezamos?")


def _iniciar() -> None:
    st.session_state.setdefault("arex_abierto", False)
    st.session_state.setdefault("arex_saludo_visto", False)
    if not st.session_state.get("arex_historial"):
        st.session_state["arex_historial"] = [{"role": "assistant", "content": _mensaje_bienvenida()}]
    # Los widgets no dibujados pierden su estado: se reasigna para conservar la sección elegida.
    st.session_state["arex_seccion"] = st.session_state.get("arex_seccion", SECCIONES[0])


def _alternar() -> None:
    if st.session_state["arex_abierto"]:
        _cancelar_lectura()
    st.session_state["arex_abierto"] = not st.session_state["arex_abierto"]
    st.session_state["arex_saludo_visto"] = True


def _cancelar_lectura() -> None:
    st.session_state["arex_tts_cancel_epoch"] = int(st.session_state.get("arex_tts_cancel_epoch", 0)) + 1


def _cerrar() -> None:
    _cancelar_lectura()
    st.session_state["arex_abierto"] = False


def _nueva_conversacion() -> None:
    _cancelar_lectura()
    st.session_state["arex_conversacion_id"] = int(st.session_state.get("arex_conversacion_id", 0)) + 1
    st.session_state.pop("arex_tts_auto_pendiente", None)
    st.session_state["arex_historial"] = [{"role": "assistant", "content": _mensaje_bienvenida()}]
    st.session_state.pop("arex_resaltado_card", None)


def _deshacer() -> None:
    mensaje = deshacer_ultimo_cambio()
    st.session_state["arex_historial"].append({"role": "assistant", "content": f"↩️ {mensaje}"})


def _enviar_sugerencia(texto: str) -> None:
    st.session_state["arex_cola"] = texto


# ---------------------------------------------------------------------------- piezas visuales
def _globo_saludo() -> None:
    with st.container(key="arex_teaser"):
        st.markdown(
            f'<div class="arex-teaser"><b>👋 {html.escape(_momento())}</b>'
            "Soy Arex, tu asistente de compras. ¿Te ayudo a revisar el inventario?</div>",
            unsafe_allow_html=True,
        )


def _entrada_chat():
    microfono_activo = st.session_state.get("cfg_voz_mic") is not False
    if STREAMLIT_VOZ_DISPONIBLE and microfono_activo:
        return st.chat_input(
            "Pregúntale a Arex…",
            key="arex_pregunta",
            accept_audio=True,
            audio_sample_rate=16000,
            max_upload_size=MAX_AUDIO_BYTES // (1024 * 1024),
        )
    return st.chat_input("Pregúntale a Arex…", key="arex_pregunta")


def _tomar_lectura_automatica(indice: int) -> bool:
    pendiente = st.session_state.get("arex_tts_auto_pendiente")
    if pendiente != indice:
        return False
    st.session_state.pop("arex_tts_auto_pendiente", None)
    return st.session_state.get("cfg_voz_auto") is True


def _panel() -> None:
    conectado = bool(obtener_api_key())
    historial = st.session_state["arex_historial"]

    with st.container(key="arex_panel"):
        estado = "Clave detectada · Gemini" if conectado else "API Key pendiente"
        st.markdown(
            '<div class="arex-head"><div class="arex-avatar">🤖</div><div>'
            '<div class="arex-nombre">Arex</div>'
            f'<div class="arex-estado"><i class="{"" if conectado else "off"}"></i>{estado}</div>'
            "</div></div>",
            unsafe_allow_html=True,
        )
        with st.container(key="arex_head_close"):
            st.button("", icon=":material/close:", key="arex_cerrar_panel", on_click=_cerrar,
                      help="Minimizar el chat")

        with st.container(key="arex_bar"):
            c1, c3, c2 = st.columns([5, 1, 1], gap="small", vertical_alignment="bottom")
            c3.button("", icon=":material/undo:", key="arex_deshacer", disabled=not hay_respaldos(),
                      help="Deshacer el último cambio que hizo Arex en los datos",
                      on_click=_deshacer, use_container_width=True)
            c1.selectbox(
                "Contexto que deseas analizar", SECCIONES, key="arex_seccion",
                help="Selecciona la pestaña cuyo contexto quieres que Arex priorice.",
                label_visibility="collapsed", format_func=lambda s: f"Analizar: {s}",
            )
            c2.button("", icon=":material/restart_alt:", key="arex_limpiar", help="Nueva conversación",
                      on_click=_nueva_conversacion, use_container_width=True)

        mensajes = st.container(height=260, border=False, key="arex_msgs")

        with st.container(key="arex_foot"):
            entrada = _entrada_chat()
            st.markdown(
                '<div class="arex-nota">Arex analiza los datos de esta sesión. '
                "El audio se envía a Google para transcribirlo; no se almacena. Verifica sus recomendaciones antes de decidir una compra.</div>",
                unsafe_allow_html=True,
            )

    en_cola = st.session_state.pop("arex_cola", None)
    if en_cola is not None or entrada is not None:
        _cancelar_lectura()
    pregunta = en_cola
    pregunta_por_voz = False
    error_audio = None
    if en_cola is None:
        texto, audio = normalizar_entrada_chat(entrada)
        pregunta = texto or None
        if audio is not None and not texto and st.session_state.get("cfg_voz_mic") is not False:
            try:
                tamano_audio = int(getattr(audio, "size", 0) or 0)
            except (TypeError, ValueError, OverflowError):
                tamano_audio = 0
            if tamano_audio > MAX_AUDIO_BYTES:
                error_audio = "El audio supera el tamaño máximo de 10 MB. Graba un mensaje más corto."
            elif not obtener_api_key():
                error_audio = "API Key pendiente. Configura GEMINI_API_KEY en Configuraciones → Agente Arex · Gemini."
            else:
                try:
                    audio_bytes = audio.getvalue() if hasattr(audio, "getvalue") else bytes(audio)
                    validar_audio_wav(audio_bytes)
                    with st.spinner("Transcribiendo audio…"):
                        transcripcion = transcribir_audio_arex(audio_bytes)
                    if not transcripcion:
                        error_audio = "No te escuché bien, ¿puedes repetirlo?"
                    else:
                        pregunta = transcripcion
                        pregunta_por_voz = True
                except ValueError as exc:
                    error_audio = str(exc)
                except Exception:
                    error_audio = "No pude transcribir el audio. Revisa tu conexión e inténtalo de nuevo o escribe tu pregunta."
    if error_audio:
        st.session_state["arex_historial"].append({"role": "assistant", "content": error_audio})
        st.rerun()

    with mensajes:
        inicio = max(0, len(historial) - 12)
        for indice_historial, item in enumerate(historial[inicio:], start=inicio):
            avatar = "🤖" if item["role"] == "assistant" else None
            with st.chat_message(item["role"], avatar=avatar):
                st.markdown(item["content"])
                if item["role"] == "assistant":
                    mensaje_id = f"{st.session_state.get('arex_conversacion_id', 0)}_{indice_historial}"
                    leer_automaticamente = _tomar_lectura_automatica(indice_historial)
                    render_lector(mensaje_id, item["content"], automatico=leer_automaticamente)

        if not pregunta and len(historial) <= 1:
            st.markdown('<div class="arex-sug-t">Prueba preguntando</div>', unsafe_allow_html=True)
            with st.container(key="arex_sugs"):
                for i, (emoji, texto) in enumerate(SUGERENCIAS):
                    st.button(f"{emoji}  {texto}", key=f"arex_sug_{i}",
                              on_click=_enviar_sugerencia, args=(texto,))

        if pregunta:
            previo = list(historial)
            mensaje_usuario = f"🎤 {pregunta}" if pregunta_por_voz else pregunta
            historial.append({"role": "user", "content": mensaje_usuario})
            with st.chat_message("user"):
                st.markdown(mensaje_usuario)
            limpiar_turno()
            st.session_state.pop("arex_resaltado_card", None)  # el resalte anterior se retira con cada pregunta
            with st.chat_message("assistant", avatar="🤖"):
                escribiendo = st.empty()
                escribiendo.markdown('<div class="arex-typing"><span></span><span></span><span></span></div>',
                                     unsafe_allow_html=True)
                usar_stream_tts = all(
                    st.session_state.get(clave) is True
                    for clave in ("cfg_voz_tts", "cfg_voz_auto", "cfg_voz_stream")
                )
                respuesta_id = f"{st.session_state.get('arex_conversacion_id', 0)}_{len(historial)}"
                respuesta_parcial = ""
                frases_tts: list[str] = []
                segmentador = SegmentadorTTS() if usar_stream_tts else None
                lector_stream = st.empty() if usar_stream_tts else None
                inicio_stream = 0.0
                metricas_tts: dict[str, float] = {}

                def marcar_primer_segmento() -> None:
                    if "primer_segmento_ms" not in metricas_tts:
                        metricas_tts["primer_segmento_ms"] = round(
                            (time.perf_counter() - inicio_stream) * 1000, 2,
                        )

                try:
                    contexto = construir_contexto(
                        st.session_state.get("df"),
                        obtener_mapeo(),
                        st.session_state.get("arex_seccion", "Dashboard"),
                        st.session_state.get("cfg_moneda", "US$"),
                        st.session_state.get("cfg_empresa", ""),
                    )
                    if usar_stream_tts:
                        render_lector_stream(
                            lector_stream, respuesta_id, frases_tts, terminado=False, metricas=metricas_tts,
                        )
                        inicio_stream = time.perf_counter()
                        for fragmento in consultar_arex_stream(pregunta, contexto, previo):
                            if "primer_texto_ms" not in metricas_tts:
                                metricas_tts["primer_texto_ms"] = round((time.perf_counter() - inicio_stream) * 1000, 2)
                            respuesta_parcial += fragmento
                            escribiendo.markdown(respuesta_parcial)
                            nuevas_frases = segmentador.alimentar(fragmento)
                            if nuevas_frases:
                                marcar_primer_segmento()
                                frases_tts.extend(nuevas_frases)
                                render_lector_stream(
                                    lector_stream, respuesta_id, frases_tts, terminado=False,
                                    metricas=metricas_tts,
                                )
                                _bajar_al_final()
                        nuevas_frases = segmentador.finalizar()
                        if nuevas_frases:
                            marcar_primer_segmento()
                        frases_tts.extend(nuevas_frases)
                        respuesta = respuesta_parcial
                        render_lector_stream(
                            lector_stream, respuesta_id, frases_tts, terminado=True, metricas=metricas_tts,
                        )
                    else:
                        respuesta = consultar_arex(pregunta, contexto, previo)
                except Exception as exc:  # se conserva en el historial para que no desaparezca
                    detalle = str(exc) if isinstance(exc, RuntimeError) else "No pude conectar con Gemini. Revisa la conexión e inténtalo de nuevo."
                    respuesta = f"{respuesta_parcial}\n\n⚠️ {detalle}".strip() if respuesta_parcial else f"⚠️ No pude completar el análisis: {detalle}"
                    if segmentador is not None:
                        nuevas_frases = segmentador.finalizar()
                        if nuevas_frases:
                            marcar_primer_segmento()
                        frases_tts.extend(nuevas_frases)
                        render_lector_stream(
                            lector_stream, respuesta_id, frases_tts, terminado=True, metricas=metricas_tts,
                        )
                escribiendo.markdown(respuesta)
            cambios = st.session_state.pop("arex_cambios_turno", [])
            if cambios:
                respuesta += "\n\n🛠️ **Cambios aplicados:** " + "; ".join(cambios) + ". Puedes revertir los datos con ↩️."
            escribiendo.markdown(respuesta)
            historial.append({"role": "assistant", "content": respuesta})
            if st.session_state.get("cfg_voz_auto") is True and not usar_stream_tts:
                st.session_state["arex_tts_auto_pendiente"] = len(historial) - 1
            st.rerun()

        _bajar_al_final()


def _bajar_al_final() -> None:
    try:
        import streamlit.components.v1 as components

        components.html(_SCROLL_JS, height=0)
    except Exception:
        pass


def _boton_flotante() -> None:
    abierto = st.session_state.setdefault("arex_abierto", False)
    if not abierto and not st.session_state.get("arex_saludo_visto"):
        _globo_saludo()
    with st.container(key="arex_fab"):
        st.button(
            "Cerrar" if abierto else "Arex",
            icon=":material/close:" if abierto else ":material/smart_toy:",
            key="arex_toggle",
            on_click=_alternar,
            help="Cerrar el asistente" if abierto else "Abrir el asistente Arex",
        )


# ---------------------------------------------------------------------------- gráfico ampliado
def _ver_grafico(gid: str, nota: str = "") -> None:
    """Ventana grande con el gráfico que Arex pidió resaltar (mismos datos y filtros que el Dashboard)."""
    df, m, estado = cg.datos_actuales()
    if df is None:
        return
    g = cg.construir(gid, df, m, estado, alto=cg.ALTO_AMPLIADO)
    if g.chart is None:
        return

    @st.dialog(f"🔍 {g.titulo}", width="large")
    def _dlg() -> None:
        st.caption(f"{g.subtitulo} · resaltado por Arex")
        if nota:
            st.info(nota, icon="🤖")
        gf.mostrar(g.chart)
        if g.datos is not None:
            with st.expander("Ver los datos del gráfico"):
                mostrar_df(g.datos, hide_index=True)

    _dlg()


def _resalte_en_dashboard() -> None:
    """Deja la tarjeta resaltada en el Dashboard hasta la siguiente pregunta."""
    gid = st.session_state.get("arex_resaltado_card")
    tarjeta = _TARJETA.get(gid or "")
    if tarjeta:
        color, sombra = "#4F46E5", "79,70,229"
        st.markdown(
            f"<style>.st-key-card_{tarjeta} {{ border-color: {color} !important; "
            f"box-shadow: 0 0 0 3px rgba({sombra},.25), 0 14px 30px -14px rgba({sombra},.55) !important; }}"
            "</style>", unsafe_allow_html=True)


# ---------------------------------------------------------------------------- punto de entrada
_CSS_FAB = CSS


def render() -> None:
    if not any(st.session_state.get(key) for key in ("arex_abierto", "arex_resaltar", "arex_resaltado_card")):
        st.markdown(_CSS_FAB, unsafe_allow_html=True)
        _boton_flotante()
        return
    _iniciar()
    st.markdown(CSS, unsafe_allow_html=True)
    _resalte_en_dashboard()

    pedido = st.session_state.pop("arex_resaltar", None)
    if pedido:
        _ver_grafico(pedido.get("id", ""), pedido.get("nota", ""))

    abierto = st.session_state["arex_abierto"]
    if abierto:
        _panel()
    _boton_flotante()
