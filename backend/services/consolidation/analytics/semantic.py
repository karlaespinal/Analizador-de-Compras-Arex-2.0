"""Conceptos de negocio y capacidades matemáticas para el motor semántico AREX."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

import numpy as np
import pandas as pd


CONCEPTS = {
    "product_id": ("identificador de producto", "sku", "itemcode", "codigo de articulo", "codigo de producto",
                   "referencia de articulo", "referencia de producto"),
    "customer_id": ("identificador de cliente", "customerid", "customer id", "clientid", "client id",
                    "codigo de cliente", "id cliente"),
    "seller_id": ("identificador de vendedor", "salesperson id", "seller id", "codigo de vendedor", "id vendedor"),
    "supplier_id": ("identificador de proveedor", "supplierid", "supplier id", "codigo de proveedor", "id proveedor"),
    "warehouse_id": ("identificador de almacen", "warehouseid", "warehouse id", "codigo de almacen", "id almacen"),
    "invoice_id": ("identificador de factura", "invoiceid", "invoice id", "numero de factura", "nro factura", "folio"),
    "sales_net": ("ventas netas", "venta neta", "net sales", "net amount", "importe neto", "monto neto"),
    "sales_gross": ("ventas brutas", "venta bruta", "gross sales", "gross amount", "importe bruto", "monto bruto"),
    "sales_amount_ambiguous": ("ventas", "revenue", "facturacion", "importe vendido", "ingresos por ventas"),
    "discount": ("descuento", "descuentos", "discount", "discount amount", "importe descuento"),
    "returns": ("devolucion", "devoluciones", "returns", "return amount", "importe devuelto"),
    "cost_of_sales": ("costo de ventas", "costo de venta", "costo venta", "costo venta rd",
                      "cost of sales", "cogs", "costo de mercancia vendida", "costo de productos vendidos"),
    "unit_cost": ("costo unitario", "unit cost", "cost per unit", "costo por unidad"),
    "total_cost": ("costo total", "total cost", "importe de costo", "cost amount"),
    "purchase_amount": ("importe de compra", "purchase amount", "compras totales", "purchase spend",
                        "valor de orden", "valor orden", "valor orden rd", "valor de orden de compra"),
    "purchase_quantity": ("cantidad comprada", "unidades compradas", "purchased quantity", "purchase qty"),
    "sales_quantity": ("cantidad vendida", "unidades vendidas", "sales quantity", "sales qty", "qty sold"),
    "inventory_quantity": ("existencia", "existencias", "stock", "on hand", "onhand", "cantidad disponible"),
    "inventory_value": ("valor de inventario", "valor del inventario", "valor stock fisico",
                         "valor de stock fisico", "inventory value", "stock value"),
    "inventory_date": ("fecha corte", "fecha de corte", "fecha inventario", "fecha de inventario",
                        "inventory date", "inventory snapshot date", "snapshot date", "stock date"),
    "unit_price": ("precio unitario", "unit price", "sales price", "precio de venta"),
    "family": ("familia", "product family", "familia de producto", "familia de articulos"),
    "brand": ("marca", "brand"),
    "category": ("categoria", "category"),
    "customer": ("customer", "cliente", "client"),
    "seller": ("salesperson", "sales rep", "vendedor", "representante"),
    "supplier": ("supplier", "proveedor"),
    "warehouse": ("warehouse", "almacen", "sucursal"),
    "region": ("region", "zona", "territory", "territorio"),
    "transaction_date": ("fecha de venta", "sales date"),
    "invoice_date": ("invoice date", "fecha factura"),
    "purchase_date": ("fecha de compra", "purchase date", "order date"),
    "receipt_date": ("fecha de recepcion", "receipt date", "received date"),
    "currency": ("moneda", "currency", "currency code"),
}

_IDENTIFIER_TOKENS = {
    "id", "identifier", "sku", "code", "codigo", "cod", "ref", "reference", "referencia",
    "nro", "numero", "number", "folio",
}

_CONCEPT_DOMAINS = {
    "sales_net": {"Ventas", "Finanzas", "Vendedores"},
    "sales_gross": {"Ventas", "Finanzas"},
    "sales_amount_ambiguous": {"Ventas", "Finanzas"},
    "discount": {"Ventas", "Finanzas"},
    "returns": {"Ventas", "Finanzas"},
    "cost_of_sales": {"Ventas", "Finanzas", "Inventario"},
    "unit_cost": {"Compras", "Inventario"},
    "total_cost": {"Compras", "Finanzas"},
    "purchase_amount": {"Compras"},
    "purchase_quantity": {"Compras", "Planificación"},
    "sales_quantity": {"Ventas", "Planificación"},
    "inventory_quantity": {"Inventario", "Planificación"},
    "inventory_value": {"Inventario", "Finanzas"},
    "inventory_date": {"Inventario"},
    "unit_price": {"Ventas", "Compras"},
    "customer_id": {"Ventas", "Clientes"},
    "seller_id": {"Vendedores", "Ventas"},
    "supplier_id": {"Compras"},
    "family": {"Ventas", "Inventario"},
    "brand": {"Ventas", "Inventario"},
    "category": {"Ventas", "Inventario"},
    "invoice_id": {"Ventas"},
    "customer": {"Ventas", "Clientes"},
    "seller": {"Vendedores", "Ventas"},
    "supplier": {"Compras"},
    "warehouse": {"Inventario"},
    "region": {"Ventas", "Vendedores"},
}

_BUSINESS_RULES = [
    {"concept": "Ventas netas", "rule": "Preferir una medida explícita aprobada. No asumir que ingresos, facturación o ventas son netos; si se construye desde componentes, confirmar política de impuestos, descuentos y devoluciones."},
    {"concept": "Costo de ventas", "rule": "Requiere costo histórico atribuible a las unidades vendidas y alcance compatible; el costo de compra o un precio actual no lo sustituye automáticamente."},
    {"concept": "Beneficio bruto", "rule": "Ventas netas menos costo de ventas, en misma moneda, período, fuente económica y granularidad; no combinar hechos sin relación validada."},
    {"concept": "Margen bruto porcentual", "rule": "Calcular (ventas netas agregadas - costo de ventas agregado) / ventas netas agregadas * 100; no sumar ni promediar porcentajes de filas o grupos."},
    {"concept": "Promedios ponderados", "rule": "Usar numerador y peso de las mismas observaciones, por ejemplo importe total / unidades totales; no promediar precios unitarios simples sin política explícita."},
    {"concept": "Inventario", "rule": "Separar existencia física, comprometida y disponible. Los saldos por fecha son semiaditivos; no sumar snapshots de fechas distintas ni valorar con precio de venta por defecto."},
    {"concept": "Compras y rentabilidad", "rule": "Compras, costo de adquisición y costo de ventas son conceptos distintos; no inferir EBITDA, ROI, ROA, ROE o beneficio neto sin sus componentes y definiciones empresariales explícitas."},
]

_PROFILE_ONLY_OPERATIONS = ["standard_deviation", "quartiles", "outlier_count"]
_PENDING_QUERY_OPERATIONS = [
    "variance", "arbitrary_percentiles", "correlation", "covariance", "regression", "coefficient_of_variation",
    "pareto", "abc_xyz", "rfm", "general_time_series_trend",
]


def normalize(value: Any) -> str:
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    ascii_text = "".join(character for character in decomposed if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def is_identifier_name(name: Any) -> bool:
    normalized = normalize(name)
    tokens = set(normalized.split())
    compact = normalized.replace(" ", "")
    return bool(tokens.intersection(_IDENTIFIER_TOKENS) or compact.startswith((
        "id", "sku", "code", "codigo", "reference", "referencia",
    )) or compact.endswith(("id", "sku", "code", "codigo", "reference", "referencia", "number", "numero")))


def matching_concepts(name: Any) -> list[str]:
    normalized = normalize(name)
    compact = normalized.replace(" ", "")
    matches = []
    for identifier, aliases in CONCEPTS.items():
        for alias in aliases:
            key = normalize(alias)
            key_compact = key.replace(" ", "")
            if normalized == key or compact == key_compact or (len(key_compact) >= 6 and key_compact in compact):
                matches.append(identifier)
                break
    return matches


def is_numeric_candidate(name: Any, series: pd.Series) -> bool:
    """Detecta columnas numéricas ingeridas como object, sin imputar ni ejecutar cálculos."""
    if is_identifier_name(name) or pd.api.types.is_bool_dtype(series.dtype):
        return False
    values = series.dropna()
    if values.empty or values.map(lambda value: isinstance(value, (bool, np.bool_))).any():
        return False
    try:
        numeric = pd.to_numeric(values, errors="coerce")
        if numeric.isna().any():
            return False
        finite = np.isfinite(numeric.to_numpy(dtype="float64", na_value=np.nan))
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(finite.all())


def numeric_columns(frame: pd.DataFrame) -> list[str]:
    return [str(column) for index, column in enumerate(frame.columns)
            if is_numeric_candidate(column, frame.iloc[:, index])]


def _domains(profiles: list[dict[str, Any]]) -> set[str]:
    domains: set[str] = set()
    for profile in profiles:
        for candidate in profile.get("candidates", []):
            for concept in candidate.get("concept_ids", []):
                domains.update(_CONCEPT_DOMAINS.get(concept, set()))
    return domains


def knowledge_payload(catalog: dict[str, Any], profiles: list[dict[str, Any]], *, max_chars: int) -> dict[str, Any]:
    """Prepara conocimiento conciso y basado en capacidades reales, sin valores de filas."""
    from backend.services.consolidation.analytics import expressions, indicators

    payload: dict[str, Any] = {
        "expression_operations": {
            "available": expressions.operation_capabilities(),
            "profile_only": _PROFILE_ONLY_OPERATIONS,
            "not_available_as_general_query_operations": _PENDING_QUERY_OPERATIONS,
        },
        "business_rules": _BUSINESS_RULES,
        "indicator_templates": [],
    }
    try:
        relevant_domains = _domains(profiles)
        for item in indicators.list_indicators(catalog):
            if item.get("category") not in relevant_domains:
                continue
            payload["indicator_templates"].append({
                "name": item["name"],
                "category": item["category"],
                "required_inputs": [
                    {"label": field["label"], "synonyms": field["synonyms"]}
                    for field in item["fields"] if field.get("required")
                ],
                "grain": item["grain"],
                "aggregation": item["aggregation"],
                "unit": item["unit"],
                "quality_requirements": item["quality_requirements"],
                "limitations": item["limitations"],
            })
    except (ImportError, KeyError, TypeError, ValueError):
        payload["indicator_templates"] = []

    while payload["indicator_templates"] and len(json.dumps(payload, ensure_ascii=False)) > max_chars:
        payload["indicator_templates"].pop()
    if len(json.dumps(payload, ensure_ascii=False)) > max_chars:
        payload["indicator_templates"] = []
    if max_chars <= 0 or len(json.dumps(payload, ensure_ascii=False)) > max_chars:
        return {}
    return payload