from __future__ import annotations

import unittest
from unittest.mock import Mock

from core.precalentamiento import _TrabajadorPrecalentamiento


class PruebasPrecalentamiento(unittest.TestCase):
    def test_hilo_daemon_entrega_cliente_aislado_por_sesion(self):
        crear_cliente = Mock(side_effect=lambda url, clave: object())
        trabajador = _TrabajadorPrecalentamiento(modulos=(), crear_cliente=crear_cliente)
        trabajador.iniciar()

        firma = ("https://proyecto.example", "clave-publica")
        futuro_a = trabajador.solicitar_cliente("sesion-a", firma, *firma)
        cliente_a = futuro_a.result(timeout=5)
        futuro_b = trabajador.solicitar_cliente("sesion-b", firma, *firma)
        cliente_b = futuro_b.result(timeout=5)

        self.assertTrue(trabajador._hilo.daemon)
        self.assertIs(trabajador.tomar_cliente("sesion-a", firma), cliente_a)
        self.assertIs(trabajador.tomar_cliente("sesion-b", firma), cliente_b)
        self.assertIsNot(cliente_a, cliente_b)
        self.assertEqual(crear_cliente.call_count, 2)

    def test_solicitud_pendiente_se_cancela_sin_crear_cliente(self):
        crear_cliente = Mock()
        trabajador = _TrabajadorPrecalentamiento(modulos=(), crear_cliente=crear_cliente)
        firma = ("https://proyecto.example", "clave-publica")
        futuro = trabajador.solicitar_cliente("sesion", firma, *firma)

        trabajador.cancelar_cliente("sesion", firma)

        self.assertTrue(futuro.cancelled())
        self.assertIsNone(trabajador.tomar_cliente("sesion", firma))
        crear_cliente.assert_not_called()


if __name__ == "__main__":
    unittest.main()