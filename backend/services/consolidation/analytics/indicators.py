"""Biblioteca empresarial de plantillas; no contiene datos ni mapeos implícitos."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any


def _f(identifier: str, label: str, *aliases: str) -> dict[str, Any]:
    return {"id": identifier, "label": label, "type": "measure", "required": True, "synonyms": [label, *aliases]}


def _r(identifier: str) -> dict[str, Any]:
    return {"field": identifier}


def _o(operator: str, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    return {"op": operator, "args": [left, right]}


_TEMPLATES: list[dict[str, Any]] = []


def _add(
    identifier: str, name: str, category: str, description: str, formula: str,
    fields: list[dict[str, Any]], tree: dict[str, Any], unit: str, aggregation: str,
    grain: str, temporal: str, quality: str, limitations: str = "",
) -> None:
    _TEMPLATES.append({
        "id": identifier, "version": 1, "name": name, "category": category,
        "description": description, "formula": formula, "expression_tree": deepcopy(tree),
        "fields": fields, "optional_fields": [],
        "measure_dependencies": [field["id"] for field in fields],
        "grain": grain, "aggregation": aggregation, "unit": unit,
        "currency": "from_mapped_measures" if unit in {"currency", "currency_per_unit"} else "not_applicable",
        "temporal_context": temporal,
        "null_policy": "No se imputan componentes ni períodos ausentes; se respeta la política de las medidas origen.",
        "division_by_zero": "DIVIDE devuelve nulo cuando el denominador es cero o nulo.",
        "quality_requirements": [quality], "limitations": [limitations] if limitations else [],
    })


def _single(identifier: str, label: str, aliases: tuple[str, ...], unit: str, category: str,
            description: str, grain: str, temporal: str, quality: str, aggregation: str = "Aditiva") -> None:
    _add(identifier, label, category, description, f"{label} configurado", [_f("value", label, *aliases)],
         _r("value"), unit, aggregation, grain, temporal, quality)


# Ventas: transacciones/clientes deben ser medidas COUNT DISTINCT ya verificadas.
_single("sales.gross", "Ventas brutas", ("importe bruto", "gross sales"), "currency", "Ventas", "Importe antes de descuentos/devoluciones.", "Granularidad de la medida origen.", "Período de consulta.", "Confirmar tratamiento de impuestos, descuentos y devoluciones.")
_add("sales.net", "Ventas netas", "Ventas", "Importe bruto menos descuentos y devoluciones configurados.", "Ventas brutas − descuentos − devoluciones", [_f("gross", "Ventas brutas", "gross sales"), _f("discount", "Descuentos", "discounts"), _f("returns", "Devoluciones", "returns")], _o("subtract", _o("subtract", _r("gross"), _r("discount")), _r("returns")), "currency", "Aditiva", "Componentes con granularidad compatible.", "Período de consulta.", "Confirmar si ventas incluyen impuestos.", "La definición depende de la política contable local.")
_single("sales.units", "Unidades vendidas", ("cantidad vendida", "sales units"), "units", "Ventas", "Unidades vendidas desde medida configurada.", "Producto/transacción según medida origen.", "Período de consulta.", "Verificar unidad y tratamiento de devoluciones.")
_add("sales.ticket", "Ticket promedio", "Ventas", "Ventas netas por transacción distinta.", "Ventas netas / facturas distintas", [_f("sales", "Ventas netas", "net sales"), _f("invoices", "Transacciones distintas", "facturas", "invoice count")], _o("divide", _r("sales"), _r("invoices")), "currency", "No aditiva", "Denominador COUNT DISTINCT de factura/transacción, no filas.", "Período de consulta.", "Verificar clave única de transacción.")
_single("sales.customers", "Clientes distintos", ("clientes únicos", "distinct customers"), "count", "Ventas", "Conteo distinto recalculado por contexto.", "Clave estable de cliente.", "Período de consulta.", "Usar COUNT DISTINCT; no sumar conteos parciales.", "No aditiva")
_add("sales.frequency", "Frecuencia de compra", "Ventas", "Transacciones distintas por cliente distinto.", "Transacciones distintas / clientes distintos", [_f("transactions", "Transacciones distintas", "facturas"), _f("customers", "Clientes distintos", "clientes")], _o("divide", _r("transactions"), _r("customers")), "ratio", "No aditiva", "Conteos distintos en contexto común.", "Período de consulta.", "Verificar IDs estables de factura y cliente.")
_add("sales.growth", "Crecimiento comercial", "Ventas", "Cambio relativo entre dos medidas comparables configuradas.", "(Actual − comparable) / comparable", [_f("current", "Ventas actuales"), _f("prior", "Ventas comparables", "ventas anteriores")], _o("divide", _o("subtract", _r("current"), _r("prior")), _r("prior")), "%", "No aditiva", "Misma granularidad y segmentación.", "Mapear períodos equivalentes explícitamente; la plantilla no desplaza fechas.", "Usar períodos comparables equivalentes.")
_add("sales.share", "Participación comercial", "Ventas", "Ventas del contexto sobre un total de referencia ya configurado.", "Ventas / ventas de referencia", [_f("sales", "Ventas del contexto"), _f("reference", "Ventas de referencia", "total ventas")], _o("divide", _r("sales"), _r("reference")), "%", "No aditiva", "El denominador debe ser la referencia válida para cada grupo.", "Período y filtros deben coincidir.", "Validar denominador y contexto.", "No elimina filtros automáticamente para generar un total global.")

# Finanzas: EBITDA no se aproxima desde ventas y costo; sus componentes son requeridos.
_add("finance.gross_margin", "Margen bruto", "Finanzas", "Ventas netas menos costo de ventas.", "Ventas netas − costo de ventas", [_f("sales", "Ventas netas", "revenue"), _f("cogs", "Costo de ventas", "COGS")], _o("subtract", _r("sales"), _r("cogs")), "currency", "Aditiva", "Mismo alcance comercial.", "Período de consulta.", "Validar valoración de costo y devoluciones.", "No equivale a margen de contribución.")
_add("finance.gross_margin_pct", "Margen porcentual", "Finanzas", "Cociente de margen bruto sobre ventas netas, recalculado en cada contexto.", "(Ventas − costo) / ventas", [_f("sales", "Ventas netas", "revenue"), _f("cogs", "Costo de ventas", "COGS")], _o("divide", _o("subtract", _r("sales"), _r("cogs")), _r("sales")), "%", "No aditiva", "Componentes en moneda/ámbito compatibles.", "Período de consulta.", "No promediar porcentajes de filas o grupos.")
_add("finance.contribution_margin", "Margen de contribución", "Finanzas", "Ingresos menos costos variables identificados.", "Ventas netas − costos variables", [_f("sales", "Ventas netas"), _f("variable_cost", "Costos variables", "variable costs")], _o("subtract", _r("sales"), _r("variable_cost")), "currency", "Aditiva", "Partidas del mismo período y alcance.", "Período de consulta.", "Clasificar costos variables según política.", "No confundir con margen bruto.")
_add("finance.operating_margin", "Margen operativo", "Finanzas", "Resultado operativo dividido por ingresos.", "Resultado operativo / ingresos", [_f("profit", "Resultado operativo"), _f("revenue", "Ingresos", "ventas netas")], _o("divide", _r("profit"), _r("revenue")), "%", "No aditiva", "Misma entidad, período y moneda.", "Período de consulta.", "Validar clasificación contable.")
_add("finance.ebitda", "EBITDA", "Finanzas", "Resultado operativo más depreciación y amortización explícitas.", "Resultado operativo + depreciación + amortización", [_f("operating", "Resultado operativo"), _f("depreciation", "Depreciación"), _f("amortization", "Amortización")], _o("add", _o("add", _r("operating"), _r("depreciation")), _r("amortization")), "currency", "Aditiva", "Partidas contables compatibles.", "Período contable.", "Conciliar las partidas y política contable.", "No infiere ajustes de EBITDA, intereses o impuestos.")
_add("finance.ebitda_pct", "EBITDA porcentual", "Finanzas", "EBITDA configurado sobre ingresos.", "EBITDA / ingresos", [_f("ebitda", "EBITDA"), _f("revenue", "Ingresos")], _o("divide", _r("ebitda"), _r("revenue")), "%", "No aditiva", "Mismo período y moneda.", "Período contable.", "Usar definición aprobada de EBITDA.")
_add("finance.roi", "ROI", "Finanzas", "Beneficio definido por la empresa sobre inversión explícita.", "Beneficio / inversión", [_f("benefit", "Beneficio definido"), _f("investment", "Inversión")], _o("divide", _r("benefit"), _r("investment")), "%", "No aditiva", "Alcance temporal y entidad compatibles.", "Definir horizonte.", "Documentar qué se considera beneficio e inversión.")
_add("finance.budget_variance", "Variación presupuestaria", "Finanzas", "Importe real menos presupuesto.", "Real − presupuesto", [_f("actual", "Importe real"), _f("budget", "Presupuesto")], _o("subtract", _r("actual"), _r("budget")), "currency", "Aditiva", "Real y presupuesto a granularidad conformada.", "Período presupuestario alineado.", "Confirmar objetivos no repetidos por transacción.")
_add("finance.budget_variance_pct", "Variación presupuestaria porcentual", "Finanzas", "Variación absoluta relativa al presupuesto.", "(Real − presupuesto) / presupuesto", [_f("actual", "Importe real"), _f("budget", "Presupuesto")], _o("divide", _o("subtract", _r("actual"), _r("budget")), _r("budget")), "%", "No aditiva", "Mismo período y granularidad.", "Período alineado.", "Presupuesto cero produce nulo.")
_add("finance.working_capital", "Capital de trabajo", "Finanzas", "Activos corrientes menos pasivos corrientes.", "Activos corrientes − pasivos corrientes", [_f("assets", "Activos corrientes"), _f("liabilities", "Pasivos corrientes")], _o("subtract", _r("assets"), _r("liabilities")), "currency", "Semia­ditiva", "Balances de la misma entidad y corte.", "Usar políticas semiaditivas declaradas.", "No sumar snapshots de fechas distintas.")
_add("finance.break_even", "Punto de equilibrio", "Finanzas", "Costos fijos sobre tasa de contribución compatible.", "Costos fijos / tasa de contribución", [_f("fixed_cost", "Costos fijos"), _f("contribution_rate", "Tasa de margen de contribución")], _o("divide", _r("fixed_cost"), _r("contribution_rate")), "currency", "No aditiva", "Costos y tasa en alcance compatible.", "Período definido.", "Validar componentes fijos/variables.", "No equivale a unidades de equilibrio sin contribución unitaria.")

# Inventario. Los saldos deben mapear medidas semiaditivas ya configuradas.
_single("inventory.valued", "Inventario valorizado", ("valor inventario", "inventory value"), "currency", "Inventario", "Saldo de inventario valorizado ya configurado.", "Producto/almacén/fecha según la medida.", "Fecha de corte con política semiaditiva.", "Separar físico, comprometido y disponible.", "Semia­ditiva")
_single("inventory.average", "Inventario promedio", ("average inventory", "inventario medio"), "currency", "Inventario", "Promedio de inventario definido por política de snapshots.", "Entidad y período de snapshot.", "Distinguir promedio aritmético y ponderado por tiempo.", "Validar cobertura y duplicados entidad-fecha.", "No aditiva")
_add("inventory.turnover", "Rotación de inventario", "Inventario", "Costo de ventas dividido por inventario promedio al costo.", "Costo de ventas / inventario promedio al costo", [_f("cogs", "Costo de ventas", "COGS"), _f("inventory_cost", "Inventario promedio al costo")], _o("divide", _r("cogs"), _r("inventory_cost")), "ratio", "No aditiva", "No mezclar ventas monetarias con inventario al costo.", "Alinear período de costo e inventario.", "Moneda y valoración de costos deben coincidir.")
_add("inventory.days", "Días de inventario", "Inventario", "Inventario promedio al costo por días configurados sobre costo de ventas.", "Inventario promedio × 365 / costo", [_f("inventory_cost", "Inventario promedio al costo"), _f("cogs", "Costo de ventas", "COGS")], _o("divide", _o("multiply", _r("inventory_cost"), {"constant": 365}), _r("cogs")), "days", "No aditiva", "Costo e inventario compatibles.", "El factor 365 es configurable al revisar la plantilla.", "Documentar convención de días.", "365 no es una regla universal.")
_add("inventory.coverage", "Cobertura de inventario", "Inventario", "Inventario disponible dividido por demanda diaria promedio.", "Disponible / demanda diaria", [_f("available", "Inventario disponible"), _f("daily_demand", "Demanda diaria promedio")], _o("divide", _r("available"), _r("daily_demand")), "days", "No aditiva", "Unidades y producto/almacén compatibles.", "Período de demanda explícito.", "Separar disponible, comprometido y físico.")
_add("inventory.gmroi", "GMROI", "Inventario", "Margen bruto dividido por inventario promedio al costo.", "Margen bruto / inventario al costo", [_f("margin", "Margen bruto"), _f("inventory_cost", "Inventario promedio al costo")], _o("divide", _r("margin"), _r("inventory_cost")), "ratio", "No aditiva", "Moneda y período compatibles.", "Alinear margen y snapshots.", "No calcular con monedas o métodos de valoración distintos.")
_single("inventory.capital", "Capital inmovilizado", ("inventory capital",), "currency", "Inventario", "Saldo semiaditivo de inventario/capital configurado.", "Entidad y fecha de corte.", "Política semiaditiva obligatoria.", "Revisar valoración.", "Semia­ditiva")
_single("inventory.excess", "Exceso de inventario", ("excess inventory",), "currency", "Inventario", "Indicador definido por criterio empresarial explícito.", "Producto/almacén.", "Corte explícito.", "Configurar umbrales empresariales; no asumir universalidad.", "Configurable por política")
_single("inventory.no_movement", "Inventario sin movimiento", ("no movement stock",), "currency", "Inventario", "Saldo de artículos clasificados sin movimiento.", "Producto/almacén.", "Definir corte y ventana sin movimiento.", "Validar fecha de última actividad.", "Semia­ditiva")
_add("inventory.stockout", "Tasa de agotamiento", "Inventario", "Eventos de agotamiento sobre observaciones válidas.", "Agotamientos / observaciones", [_f("events", "Agotamientos"), _f("observations", "Observaciones de disponibilidad")], _o("divide", _r("events"), _r("observations")), "%", "No aditiva", "Misma entidad y período.", "Período observado.", "Validar definición de agotamiento.")
_add("inventory.service", "Nivel de servicio", "Inventario", "Pedidos completos sobre pedidos elegibles.", "Pedidos completos / elegibles", [_f("complete", "Pedidos completos"), _f("eligible", "Pedidos elegibles")], _o("divide", _r("complete"), _r("eligible")), "%", "No aditiva", "Definición común de pedido.", "Período de servicio explícito.", "Validar cancelaciones y cumplimiento parcial.")
_add("inventory.accuracy", "Exactitud de inventario", "Inventario", "Conteos conformes sobre conteos verificados.", "Conteos conformes / verificados", [_f("accurate", "Conteos conformes"), _f("verified", "Conteos verificados")], _o("divide", _r("accurate"), _r("verified")), "%", "No aditiva", "Tolerancia y entidad definidas.", "Fecha de auditoría.", "Documentar tolerancias y conteos cíclicos.")

# Compras
_single("purchases.total", "Compras totales", ("purchase amount",), "currency", "Compras", "Importe según una medida configurada.", "Granularidad de compra.", "Período de compra.", "Distinguir FOB, adquisición y costo puesto en almacén.")
_add("purchases.weighted_cost", "Costo promedio ponderado", "Compras", "Costo monetario total dividido por cantidad compatible.", "Costo total / unidades compradas", [_f("cost", "Costo total"), _f("quantity", "Unidades compradas")], _o("divide", _r("cost"), _r("quantity")), "currency_per_unit", "No aditiva", "Costo y cantidad cubren las mismas compras/unidades.", "Período de compra.", "No usar promedio simple de precios.")
_add("purchases.variance", "Variación de costos", "Compras", "Cambio relativo del costo comparable.", "(Actual − comparable) / comparable", [_f("current", "Costo actual"), _f("prior", "Costo comparable", "costo anterior")], _o("divide", _o("subtract", _r("current"), _r("prior")), _r("prior")), "%", "No aditiva", "Producto/proveedor y períodos comparables.", "Definir períodos comparables.", "Distinguir costo FOB, adquisición y costo en almacén.")
_single("purchases.lead_time", "Lead time promedio", ("tiempo de entrega", "lead time"), "days", "Compras", "Duración desde fechas de inicio/fin configuradas.", "Una duración por orden o recepción.", "Acordar fecha de orden y recepción.", "Revisar fechas incompletas/cancelaciones.", "No aditiva")
_add("purchases.compliance", "Cumplimiento de proveedores", "Compras", "Entregas conformes sobre elegibles.", "Entregas conformes / elegibles", [_f("compliant", "Entregas conformes"), _f("eligible", "Entregas elegibles")], _o("divide", _r("compliant"), _r("eligible")), "%", "No aditiva", "Misma definición de entrega/proveedor.", "Período de entrega.", "Definir fecha prometida y criterio de conformidad.")
_add("purchases.otif", "OTIF", "Compras", "Entregas a tiempo y completas sobre entregas elegibles.", "OTIF / entregas elegibles", [_f("otif", "Entregas a tiempo y completas"), _f("eligible", "Entregas elegibles")], _o("divide", _r("otif"), _r("eligible")), "%", "No aditiva", "Requiere fechas y cantidades pedidas/recibidas.", "Fecha de entrega definida.", "La medida de OTIF debe validar ambas condiciones explícitamente.")
_add("purchases.rejection", "Tasa de rechazo", "Compras", "Unidades rechazadas sobre recibidas.", "Rechazadas / recibidas", [_f("rejected", "Unidades rechazadas"), _f("received", "Unidades recibidas")], _o("divide", _r("rejected"), _r("received")), "%", "No aditiva", "Unidades y recepción compatibles.", "Fecha de recepción.", "Recepciones sin inspección no equivalen a cero rechazos.")
_add("purchases.concentration", "Concentración de compras", "Compras", "Compras del proveedor sobre el total de referencia configurado.", "Compras del proveedor / compras de referencia", [_f("supplier_spend", "Compras del proveedor"), _f("total_spend", "Compras de referencia", "compras totales")], _o("divide", _r("supplier_spend"), _r("total_spend")), "%", "No aditiva", "Proveedor y total deben compartir moneda/período.", "Período de compras explícito.", "El denominador debe ser el total empresarial previsto.", "No elimina filtros del proveedor para calcular un total automáticamente.")
_add("purchases.savings", "Ahorro en compras", "Compras", "Costo de referencia menos costo real.", "Referencia − costo real", [_f("reference", "Costo de referencia"), _f("actual", "Costo real")], _o("subtract", _r("reference"), _r("actual")), "currency", "Aditiva", "Moneda, unidad, cantidad compatibles.", "Período de compra.", "Documentar vigencia del costo de referencia.")
_single("purchases.acquisition_cost", "Costo de adquisición", ("landed cost", "costo puesto en almacén"), "currency", "Compras", "Costo de adquisición definido por medida origen.", "Partidas de compra/recepción.", "Período de adquisición.", "Identificar flete, seguro e impuestos.")

# Vendedores y planificación
_single("seller.sales", "Ventas por vendedor", ("seller sales",), "currency", "Vendedores", "Ventas consultables por dimensión de vendedor conformada.", "Dimensión vendedor con ruta de filtro válida.", "Período de consulta.", "Validar asignaciones históricas.")
_add("seller.attainment", "Cumplimiento de objetivos", "Vendedores", "Ventas realizadas sobre objetivo alineado.", "Ventas / objetivo", [_f("actual", "Ventas realizadas"), _f("target", "Objetivo", "meta")], _o("divide", _r("actual"), _r("target")), "%", "No aditiva", "Alinear vendedor, período y unidad; no repetir objetivo por transacción.", "Período objetivo.", "Vendedor sin objetivo permanece no disponible.")
_single("seller.customers", "Clientes atendidos", ("customers served",), "count", "Vendedores", "Clientes distintos por vendedor.", "COUNT DISTINCT cliente con filtro vendedor.", "Período de consulta.", "No sumar conteos distintos entre vendedores.", "No aditiva")
_add("seller.share", "Participación comercial por vendedor", "Vendedores", "Ventas del vendedor sobre un total de referencia configurado.", "Ventas vendedor / ventas de referencia", [_f("seller_sales", "Ventas del vendedor"), _f("reference_sales", "Ventas de referencia")], _o("divide", _r("seller_sales"), _r("reference_sales")), "%", "No aditiva", "Dimensión vendedor y total en moneda/período compatible.", "Período explícito.", "Validar denominador y relación de vendedor.", "El total de referencia no se recalcula automáticamente sin quitar filtros.")
_add("seller.growth", "Crecimiento por vendedor", "Vendedores", "Cambio relativo de las ventas del vendedor entre períodos comparables.", "(Actual − comparable) / comparable", [_f("current_sales", "Ventas actuales del vendedor"), _f("prior_sales", "Ventas comparables del vendedor")], _o("divide", _o("subtract", _r("current_sales"), _r("prior_sales")), _r("prior_sales")), "%", "No aditiva", "Mismo vendedor, granularidad y segmentación.", "Mapear períodos equivalentes explícitamente.", "Período comparable ausente permanece nulo.")
_add("seller.productivity", "Productividad comercial", "Vendedores", "Ventas por hora de trabajo comercial configurada.", "Ventas / horas trabajadas", [_f("sales", "Ventas", "sales"), _f("hours", "Horas trabajadas", "horas comerciales")], _o("divide", _r("sales"), _r("hours")), "currency_per_hour", "No aditiva", "Horas y ventas de mismo vendedor/período.", "Período explícito.", "Validar horas productivas y ausencias.")
_add("seller.ticket", "Ticket promedio por vendedor", "Vendedores", "Ventas del vendedor por transacción distinta.", "Ventas / transacciones distintas", [_f("sales", "Ventas", "sales"), _f("invoices", "Transacciones distintas", "facturas")], _o("divide", _r("sales"), _r("invoices")), "currency", "No aditiva", "Denominador COUNT DISTINCT por vendedor.", "Período explícito.", "No contar líneas de factura como transacciones.")
_add("seller.margin", "Margen por vendedor", "Vendedores", "Ventas menos costo asociado al vendedor.", "Ventas − costo", [_f("sales", "Ventas"), _f("cost", "Costo asociado")], _o("subtract", _r("sales"), _r("cost")), "currency", "Aditiva", "Hechos filtrables por dimensión vendedor.", "Período explícito.", "Validar dimensión conformada entre hechos.")
_add("planning.demand", "Demanda promedio", "Planificación", "Demanda dividida por períodos observados configurados.", "Demanda / períodos observados", [_f("demand", "Demanda"), _f("periods", "Períodos observados")], _o("divide", _r("demand"), _r("periods")), "units_per_period", "No aditiva", "Producto/almacén y unidad homogéneos.", "Definir período y observaciones; no asumir continuidad.", "Diagnosticar cobertura y quiebres de stock.")
_single("planning.moving_demand", "Demanda móvil", ("rolling demand", "demanda rolling"), "units", "Planificación", "Medida de demanda para consultar con rolling_average/sum configurado.", "Producto/almacén y dimensión temporal.", "Requiere ventana móvil definida en la consulta.", "No convertir períodos ausentes en cero.", "No aditiva")
_single("planning.safety_stock", "Stock de seguridad", ("safety stock",), "units", "Planificación", "Parámetro de stock de seguridad empresarial.", "Producto/almacén.", "Supuestos de demanda, lead time y servicio explícitos.", "Documentar supuestos; no hay fórmula universal.", "Configurable por política")
_add("planning.reorder", "Punto de reorden", "Planificación", "Demanda durante lead time más stock de seguridad.", "Demanda lead time + stock seguridad", [_f("lead_demand", "Demanda durante lead time"), _f("safety", "Stock de seguridad")], _o("add", _r("lead_demand"), _r("safety")), "units", "No aditiva", "Producto/almacén y unidad homogéneos.", "Lead time y horizonte explícitos.", "Revisar supuestos de abastecimiento.")
_single("planning.mape", "MAPE", ("mean absolute percentage error",), "%", "Planificación", "MAPE validado sobre reales/pronósticos comparables.", "Producto y período comparables.", "Período de pronóstico explícito.", "MAPE no está definido con real cero.", "No aditiva")
_add("planning.wape", "WAPE", "Planificación", "Error absoluto agregado sobre demanda real absoluta.", "Error absoluto / demanda real absoluta", [_f("error", "Error absoluto total"), _f("actual", "Demanda real absoluta")], _o("divide", _r("error"), _r("actual")), "%", "No aditiva", "Error y real en misma entidad/período.", "Período explícito.", "Demanda real total cero produce nulo.")
_add("planning.bias", "Sesgo del pronóstico", "Planificación", "Diferencia entre pronóstico y demanda real.", "Pronóstico − real", [_f("forecast", "Pronóstico"), _f("actual", "Demanda real")], _o("subtract", _r("forecast"), _r("actual")), "units", "Aditiva", "Real y pronóstico alineados por entidad/período.", "Período explícito.", "Definir signo del sesgo.")
_add("planning.fulfillment", "Cumplimiento de demanda", "Planificación", "Unidades atendidas sobre unidades solicitadas.", "Unidades atendidas / demanda", [_f("fulfilled", "Unidades atendidas", "fulfilled demand"), _f("demand", "Demanda solicitada", "requested demand")], _o("divide", _r("fulfilled"), _r("demand")), "%", "No aditiva", "Producto, almacén, unidad y período compatibles.", "Período de atención explícito.", "Validar cancelaciones y solicitudes elegibles.")


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


def _unit_compatible(expected: str, measure: dict[str, Any]) -> bool:
    unit = str(measure.get("unit", "")).strip().casefold()
    currency = str(measure.get("currency", "")).strip().upper()
    if expected == "currency":
        return bool(currency or unit in {"currency", "moneda"} or re.fullmatch(r"[A-Z]{3}", str(measure.get("unit", "")).strip()))
    if expected == "currency_per_unit":
        return bool(currency and ("unit" in unit or "unidad" in unit or unit == "currency_per_unit"))
    if expected == "currency_per_hour":
        return bool(currency and ("hour" in unit or "hora" in unit or unit == "currency_per_hour"))
    if expected == "units":
        return "unit" in unit or "unidad" in unit or unit in {"pieces", "piece", "pcs"}
    if expected == "units_per_period":
        return "unit" in unit or "unidad" in unit
    if expected == "count":
        return ("count" in unit or unit in {"conteo", "registros", "records", "clientes", "facturas"}
                or "cliente" in unit or "customer" in unit or "client" in unit)
    if expected == "days":
        return unit in {"day", "days", "día", "días", "dias"}
    if expected in {"%", "ratio"}:
        return unit in {"%", "ratio", "percent", "percentage", "proportion", "proporción", "proporcion"}
    return bool(unit)


def list_indicators(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Sugerencias explicables; el usuario debe confirmar cada mapeo."""
    measures = [item for item in catalog.get("measures", []) if item.get("active") is True]
    result = []
    for template in _TEMPLATES:
        item = deepcopy(template)
        suggestions: dict[str, list[str]] = {}
        for field in item["fields"]:
            aliases = [_normalize(alias) for alias in field["synonyms"]]
            matches = []
            for measure in measures:
                description = " ".join(str(measure.get(key, "")) for key in ("name", "description", "category"))
                normalized = _normalize(description)
                if any(alias and alias in normalized for alias in aliases):
                    matches.append(measure["measure_id"])
            suggestions[field["id"]] = matches
        if all(suggestions[field["id"]] for field in item["fields"] if field["required"]):
            item["availability"] = "available"
        elif measures:
            item["availability"] = "configurable"
        else:
            item["availability"] = "not_available"
        item["suggested_measure_ids"] = suggestions
        item["configured"] = any(measure.get("system_template_id") == item["id"] for measure in catalog.get("measures", []))
        result.append(item)
    return result


def get_template(template_id: str) -> dict[str, Any]:
    template = next((item for item in _TEMPLATES if item["id"] == template_id), None)
    if template is None:
        raise ValueError("La plantilla de indicador no existe.")
    return deepcopy(template)


def compile_indicator(
    template_id: str, mappings: dict[str, str], catalog: dict[str, Any], *,
    measure_id: str, name: str | None = None, currency: str | None = None, unit: str | None = None,
) -> dict[str, Any]:
    """Compila solo referencias de medidas a la gramática segura ya existente."""
    template = get_template(template_id)
    fields = {item["id"]: item for item in template["fields"]}
    if set(mappings) - set(fields):
        raise ValueError("El mapeo contiene campos ajenos a la plantilla.")
    if any(field["required"] and not mappings.get(identifier) for identifier, field in fields.items()):
        raise ValueError("Completa todos los mapeos obligatorios antes de configurar el indicador.")
    measures = {item["measure_id"]: item for item in catalog.get("measures", []) if item.get("active") is True}
    if any(identifier not in measures for identifier in mappings.values()):
        raise ValueError("Los mapeos deben referenciar medidas activas de este catálogo.")

    def emit(node: dict[str, Any]) -> str:
        if "field" in node:
            return f"MEASURE({json.dumps(mappings[node['field']])})"
        if "constant" in node:
            return str(node["constant"])
        operator, args = node.get("op"), [emit(child) for child in node.get("args", [])]
        if operator == "divide" and len(args) == 2:
            return f"DIVIDE({args[0]}, {args[1]})"
        symbol = {"add": "+", "subtract": "-", "multiply": "*"}.get(operator)
        if symbol is None or len(args) != 2:
            raise ValueError("La fórmula estructurada de la plantilla no está permitida.")
        return f"({args[0]} {symbol} {args[1]})"

    mapped = [measures[identifier] for identifier in mappings.values()]
    currencies = {str(item.get("currency", "")).upper() for item in mapped if item.get("currency")}
    if len(currencies) > 1:
        raise ValueError("No se pueden combinar monedas distintas sin conversión explícita.")
    inferred_currency = next(iter(currencies), "")
    if currency and inferred_currency and currency.upper() != inferred_currency:
        raise ValueError("La moneda declarada no coincide con las medidas mapeadas.")

    def validate_additive_units(node: dict[str, Any]) -> tuple[str, str]:
        if "field" in node:
            item = measures[mappings[node["field"]]]
            return str(item.get("unit", "")).casefold(), str(item.get("currency", "")).upper()
        if "constant" in node:
            return "scalar", ""
        children = node.get("args", [])
        child_units = [validate_additive_units(child) for child in children]
        if node.get("op") in {"add", "subtract"} and len(child_units) == 2:
            left, right = child_units
            if left[0] != right[0] or left[1] != right[1]:
                raise ValueError("La suma/resta requiere medidas con unidades y monedas compatibles.")
            return left
        return ("derived", "")

    validate_additive_units(template["expression_tree"])
    direct_reference = "field" in template["expression_tree"] and len(mapped) == 1
    if direct_reference and not _unit_compatible(template["unit"], mapped[0]):
        raise ValueError(f"La medida mapeada no tiene una unidad compatible con «{template['name']}».")
    aggregation_label = template["aggregation"].replace("\u00ad", "")
    if any(item.get("aggregation_type") == "semi_additive" for item in mapped) and not direct_reference:
        raise ValueError("No se puede recombinar una medida semiaditiva sin volver a declarar su política de snapshots.")
    if aggregation_label.startswith("Semiaditiva") and not direct_reference:
        raise ValueError("Esta plantilla requiere medidas de balance y una política semiaditiva explícita; configura primero las medidas base.")
    result_unit = unit or (mapped[0].get("unit", "") if direct_reference else template["unit"])
    if not _unit_compatible(template["unit"], {"unit": result_unit, "currency": currency or inferred_currency}):
        raise ValueError("La unidad del resultado no coincide con los requisitos de la plantilla.")
    result_currency = (currency or inferred_currency).upper()
    if direct_reference:
        result_currency = (currency or mapped[0].get("currency", "")).upper()
    elif template["unit"] == "currency" and mapped:
        result_unit = unit or mapped[0].get("unit", "currency")
    elif template["unit"] not in {"currency", "currency_per_unit"}:
        result_currency = ""
    return {
        "measure_id": measure_id, "name": (name or template["name"]).strip(),
        "description": template["description"], "category": template["category"],
        "expression": emit(template["expression_tree"]), "source_id": mapped[0]["source_id"],
        "result_type": "number",
        "aggregation_type": mapped[0].get("aggregation_type", "additive") if direct_reference else (
            "non_additive" if aggregation_label.startswith("No aditiva") else "additive"
        ),
        "unit": result_unit, "currency": result_currency,
        "format": "percentage" if template["unit"] == "%" else "number", "decimals": 2,
        "null_policy": mapped[0].get("null_policy", "ignore") if direct_reference else "ignore",
        "active": True, "semi_additive": deepcopy(mapped[0].get("semi_additive")) if direct_reference else None,
        "system_template_id": template["id"], "system_template_version": template["version"],
        "template_inputs": dict(mappings), "formula_documentation": template["formula"],
        "template_limitations": list(template["limitations"]),
    }