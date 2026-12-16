"""Precalienta imports y un cliente Supabase aislado por sesión."""
from __future__ import annotations

import importlib
import logging
import time
from concurrent.futures import Future
from dataclasses import dataclass
from queue import Queue
from threading import Lock, Thread
from uuid import uuid4

import streamlit as st


_LOGGER = logging.getLogger(__name__)
_CLAVE_SESION = "_arex_precarga_sesion_id"
_TTL_SOLICITUD_SEGUNDOS = 600
_MODULOS_PRECALENTAR = (
    "auth.logout",
    "pandas",
    "altair",
    "sqlalchemy",
    "supabase",
    "core.estado",
    "ui.alertas",
    "ui.arex",
    "ui.dashboard",
    "ui.datos_lineal",
    "ui.estilos",
    "ui.graficos",
    "ui.tablas_relacionadas",
    "ui.en_vivo",
    "ui.proyectado",
    "ui.configuraciones",
    "ui.panel_control",
)


@dataclass
class _SolicitudCliente:
    firma: tuple[str, str]
    creada_en: float
    futuro: Future


class _TrabajadorPrecalentamiento:
    def __init__(self, modulos=None, crear_cliente=None) -> None:
        self._modulos = tuple(_MODULOS_PRECALENTAR if modulos is None else modulos)
        self._crear_cliente = crear_cliente
        self._cola = Queue()
        self._solicitudes: dict[str, _SolicitudCliente] = {}
        self._lock = Lock()
        self._hilo = Thread(
            target=self._ejecutar,
            daemon=True,
            name="arex-precalentamiento",
        )

    def iniciar(self) -> None:
        self._hilo.start()

    def solicitar_cliente(
        self, session_id: str, firma: tuple[str, str], url: str, anon_key: str,
    ) -> Future:
        ahora = time.monotonic()
        with self._lock:
            self._limpiar_solicitudes_vencidas(ahora)
            solicitud = self._solicitudes.get(session_id)
            if solicitud is not None and solicitud.firma == firma:
                return solicitud.futuro
            if solicitud is not None:
                solicitud.futuro.cancel()
            futuro = Future()
            solicitud = _SolicitudCliente(firma, ahora, futuro)
            self._solicitudes[session_id] = solicitud
            self._cola.put((session_id, url, anon_key, solicitud))
            return futuro

    def tomar_cliente(self, session_id: str, firma: tuple[str, str]):
        with self._lock:
            solicitud = self._solicitudes.get(session_id)
            if solicitud is None or solicitud.firma != firma or not solicitud.futuro.done():
                return None
            self._solicitudes.pop(session_id, None)
        try:
            return solicitud.futuro.result()
        except Exception:
            return None

    def cancelar_cliente(self, session_id: str, firma: tuple[str, str]) -> None:
        with self._lock:
            solicitud = self._solicitudes.get(session_id)
            if solicitud is not None and solicitud.firma == firma:
                self._solicitudes.pop(session_id, None)
                solicitud.futuro.cancel()

    def _limpiar_solicitudes_vencidas(self, ahora: float) -> None:
        vencidas = [
            session_id
            for session_id, solicitud in self._solicitudes.items()
            if ahora - solicitud.creada_en > _TTL_SOLICITUD_SEGUNDOS
            and solicitud.futuro.done()
        ]
        for session_id in vencidas:
            self._solicitudes.pop(session_id, None)

    def _precargar_modulos(self) -> None:
        for nombre in self._modulos:
            try:
                importlib.import_module(nombre)
            except Exception:
                _LOGGER.warning("No se pudo precalentar el módulo %s", nombre)

    def _crear_cliente_supabase(self, url: str, anon_key: str):
        if self._crear_cliente is not None:
            return self._crear_cliente(url, anon_key)
        from supabase import create_client

        return create_client(url, anon_key)

    def _procesar_solicitud(self, url: str, anon_key: str, solicitud: _SolicitudCliente) -> None:
        if not solicitud.futuro.set_running_or_notify_cancel():
            return
        try:
            cliente = self._crear_cliente_supabase(url, anon_key)
        except Exception as exc:
            solicitud.futuro.set_exception(exc)
        else:
            solicitud.futuro.set_result(cliente)

    def _procesar_tarea(self, tarea) -> None:
        _, url, anon_key, solicitud = tarea
        self._procesar_solicitud(url, anon_key, solicitud)

    def _ejecutar(self) -> None:
        self._precargar_modulos()
        while True:
            tarea = self._cola.get()
            try:
                self._procesar_tarea(tarea)
            finally:
                self._cola.task_done()
                del tarea


@st.cache_resource
def _obtener_trabajador() -> _TrabajadorPrecalentamiento:
    trabajador = _TrabajadorPrecalentamiento()
    trabajador.iniciar()
    return trabajador


def precalentar(cliente=None) -> None:
    """Inicia imports sin bloquear el render y adopta el cliente listo en el hilo principal."""
    trabajador = _obtener_trabajador()
    url = getattr(cliente, "_url", None)
    anon_key = getattr(cliente, "_anon_key", None)
    firma = getattr(cliente, "_firma", None)
    if not isinstance(url, str) or not isinstance(anon_key, str) or not isinstance(firma, tuple):
        return

    session_id = st.session_state.get(_CLAVE_SESION)
    if not session_id:
        session_id = uuid4().hex
        st.session_state[_CLAVE_SESION] = session_id
    cliente_actual = st.session_state.get("_supabase_cliente")
    if cliente_actual is not None and st.session_state.get("_supabase_firma") == firma:
        trabajador.cancelar_cliente(session_id, firma)
        return
    trabajador.solicitar_cliente(session_id, firma, url, anon_key)
    cliente_precalentado = trabajador.tomar_cliente(session_id, firma)
    if cliente_precalentado is not None:
        st.session_state["_supabase_cliente"] = cliente_precalentado
        st.session_state["_supabase_firma"] = firma
        st.session_state.pop("_supabase_error", None)


def cancelar_cliente(cliente=None) -> None:
    """Cancela una creación pendiente cuando el login ya inicializó el cliente."""
    session_id = st.session_state.get(_CLAVE_SESION)
    firma = getattr(cliente, "_firma", None)
    if session_id and isinstance(firma, tuple):
        _obtener_trabajador().cancelar_cliente(session_id, firma)