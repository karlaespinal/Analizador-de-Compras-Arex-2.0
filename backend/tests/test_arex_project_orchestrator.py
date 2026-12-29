"""Matriz de enrutamiento conversacional F6.4 sin proveedor ni datos reales."""

import pytest

from backend.services.arex_agent import project_orchestrator


OPEN_ANALYTICS_REQUESTS = (
    "¿Cuánto vendimos?",
    "Dame el total de ventas.",
    "¿A cuánto ascienden nuestros ingresos por ventas?",
    "Calcula el importe total vendido.",
    "Muéstrame la facturación neta.",
    "¿Cuál fue el ingreso comercial total?",
    "Suma el valor vendido en el periodo.",
    "¿Qué importe generaron las operaciones de venta?",
    "Resume el monto vendido.",
    "Indica el total monetario comercial.",
    "¿Cuánto ingresó el negocio por ventas?",
    "Obtén el valor agregado de facturación.",
    "Resta los costos del total de ventas.",
    "¿Cuál es el beneficio bruto consolidado?",
    "Calcula el margen promedio ponderado.",
    "¿Qué proporción del ingreso corresponde a cada producto?",
    "Obtén las unidades comerciales acumuladas.",
    "¿Cuántas transacciones únicas se registraron?",
    "Cuenta compradores distintos.",
    "¿Cuál es el valor máximo de una factura?",
    "Encuentra el menor importe de operación.",
    "Calcula la mediana de los montos vendidos.",
    "¿Cuál es la dispersión de los importes?",
    "Calcula el percentil 90 del precio facturado.",
    "Compara ingresos actuales con el periodo anterior.",
    "¿Cuál fue el cambio absoluto de facturación intermensual?",
    "Mide el crecimiento interanual de los ingresos.",
    "Ordena los artículos por beneficio de mayor a menor.",
    "Lista los diez clientes con mayor contribución económica.",
    "Calcula el acumulado diario del importe comercial.",
    "¿Qué clientes compran con más frecuencia?",
    "Calcula ventas promedio por cliente.",
    "¿Qué vendedores alcanzan el mayor beneficio?",
    "Contrasta la rentabilidad de los representantes.",
    "Muestra ingresos por zona comercial.",
    "¿Qué marcas aportan más al ingreso neto?",
    "Determina qué familias generan menos beneficio.",
    "Compara los costos entre categorías de producto.",
    "¿Cuál es el valor de compras recibidas por proveedor?",
    "Analiza los movimientos de existencia por bodega.",
    "Valora el stock vigente con el costo actual.",
    "Calcula cobertura de inventario en meses.",
    "¿Qué productos presentan lentitud de movimiento?",
    "Calcula frecuencia de compra de cada cuenta.",
    "Compara ventas realizadas con metas comerciales.",
    "Obtén diferencia entre órdenes de compra y despacho.",
    "Analiza las variaciones de margen por sucursal.",
    "¿Cuál es la participación de cada marca sobre la ganancia?",
    "Calcula rendimiento de cada producto por día.",
    "Identifica productos con ingresos altos y existencias bajas.",
    "Muéstrame ingresos por cliente para los últimos tres meses.",
    "¿Quiénes son los clientes inactivos según fecha de compra?",
    "¿Cuáles vendedores aumentaron su facturación en el último trimestre?",
    "Mide retención de clientes por periodo.",
    "Agrupa unidades por categoría y periodo.",
    "Analiza beneficio por cliente y vendedor, comparando periodos.",
    "Calcula ventas, beneficio y margen por región.",
    "Filtra resultados a zona Norte y ordena por facturación.",
    "Muestra los cinco productos más rentables por costo.",
    "¿Qué parte del beneficio total representa cada familia?",
)


@pytest.mark.parametrize("message", OPEN_ANALYTICS_REQUESTS)
def test_open_analytics_paraphrases_select_semantic_tool(message):
    selected = project_orchestrator.select_tool(message)

    assert selected.name == "semantic_analytics_query"
    assert selected.requires_provider_authorization is True


def test_registered_local_tools_take_priority_and_pending_writes_are_not_enabled():
    local_requests = {
        "¿Qué archivos tengo cargados?": "inspect_sources",
        "¿Cuántas filas contiene cada hoja?": "profile_sources",
        "Identifica posibles medidas y dimensiones": "discover_semantics",
        "Propón posibles relaciones entre las fuentes": "inspect_relationships",
        "Evalúa la calidad de estos datos": "review_data_quality",
        "Ventas netas por familia": "sales_by_family",
        "Indicadores de ventas": "sales_indicators",
        "Prepara un modelo de datos": "prepare_model_draft",
        "Publica en Dashboard": "prepare_dashboard",
        "Publica los resultados": "publish_results",
        "Guarda la medida como margen comercial": "manage_saved_measures",
        "Exporta los resultados a Excel": "export_results",
        "Elimina los registros duplicados": "prepare_transformations",
    }

    for message, expected in local_requests.items():
        assert project_orchestrator.select_tool(message).name == expected

    registry = {tool["name"]: tool for tool in project_orchestrator.tool_registry()}
    assert registry["semantic_analytics_query"]["availability"] == "available"
    assert registry["semantic_analytics_query"]["requires_provider_authorization"] is True
    assert registry["prepare_dashboard"]["availability"] == "pending"
    assert registry["publish_results"]["availability"] == "pending"
    assert registry["export_results"]["availability"] == "pending"
    assert registry["manage_saved_measures"]["availability"] == "partial"
    assert registry["prepare_transformations"]["availability"] == "partial"