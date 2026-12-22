"""Resumen analítico del Dashboard calculado sobre una fuente temporal."""

from __future__ import annotations

import json
import math
from collections import OrderedDict
from threading import RLock

import pandas as pd

from core import metricas
from core.carga import detectar_mapeo, resolver_columnas_venta

from backend.schemas.dashboard import DashboardAnalysisRequest
from backend.services.data_sessions import DataSessionError, access_data_session
from backend.services.data_preview import (
    MAX_COLUMNS,
    MAX_ROWS,
    DataPreviewError,
    cargar_dataframe_temporal,
)

MAX_ANALYSIS_CACHE_ENTRIES = 32
MAX_CHART_POINTS = 1_000
_analysis_cache: OrderedDict[tuple, dict] = OrderedDict()
_analysis_cache_lock = RLock()


def clear_dashboard_cache(owner_id: str) -> int:
    with _analysis_cache_lock:
        targets = [key for key in _analysis_cache if key[0] == owner_id]
        for key in targets:
            _analysis_cache.pop(key, None)
        return len(targets)


def crear_resumen_dashboard(
    filename: str,
    content: bytes,
    sheet: str | None = None,
    header_row: int = 1,
) -> dict:
    """Devuelve agregados reales; nunca persiste ni transfiere el DataFrame al navegador."""
    safe_filename, sheets, selected_sheet, dataframe = cargar_dataframe_temporal(
        filename, content, sheet, header_row
    )
    if dataframe.empty:
        raise DataPreviewError("El archivo no contiene filas de datos con esa hoja y encabezado.")
    if len(dataframe) > MAX_ROWS:
        raise DataPreviewError("El archivo supera el límite de 250.000 filas para el Dashboard.", 413)
    if len(dataframe.columns) > MAX_COLUMNS:
        raise DataPreviewError("El archivo supera el límite de 250 columnas.", 413)

    mapping = detectar_mapeo([str(column) for column in dataframe.columns])
    # El tránsito sigue desactivado por defecto en el Dashboard heredado; hacerlo
    # explícito evita que este servicio dependa del estado global de Streamlit.
    stock_state = metricas.estado_stock(dataframe, mapping, incluir_transito=False)
    summary = metricas.calcular_kpis(
        dataframe,
        mapping,
        stock_state,
        incluir_transito=False,
    )
    stock_distribution = {}
    if stock_state is not None:
        stock_distribution = {
            state: int(stock_state.eq(state).sum())
            for state in metricas.ESTADOS
        }

    return {
        "filename": safe_filename,
        "rows": len(dataframe),
        "columns": [str(column) for column in dataframe.columns],
        "mapping": mapping,
        "summary": summary,
        "stock_distribution": stock_distribution,
        "sheets": sheets,
        "selected_sheet": selected_sheet,
        "header_row": header_row,
    }


def _number(value) -> int | float | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, int):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def _records(dataframe: pd.DataFrame) -> list[dict]:
    if dataframe.empty:
        return []
    return json.loads(dataframe.to_json(orient="records", date_format="iso", force_ascii=False))


def _chart(title: str, chart_type: str, data: list[dict], **extra) -> dict:
    return {"available": True, "title": title, "type": chart_type, "data": data, **extra}


def _missing(reason: str) -> dict:
    return {"available": False, "reason": reason}


def _category(kpis: dict, charts: dict, tables: dict, unavailable: list[dict]) -> dict:
    return {
        "available": bool(kpis or any(chart.get("available") for chart in charts.values()) or any(tables.values())),
        "kpis": kpis,
        "charts": charts,
        "tables": tables,
        "unavailable": unavailable,
    }


def _monthly_history(dataframe: pd.DataFrame, columns: list[str]) -> list[dict]:
    if not columns:
        return []
    values = dataframe[columns].apply(pd.to_numeric, errors="coerce")
    if not values.notna().any().any():
        return []
    totals = metricas.ventas_mensuales(dataframe, columns)
    return [
        {"label": str(row["Mes"]), "value": _number(row["Unidades"]) or 0}
        for _, row in totals.iterrows()
    ]


def _records_chart(dataframe: pd.DataFrame, label: str, value: str) -> list[dict]:
    return [
        {"label": str(row[label]), "value": _number(row[value]) or 0}
        for _, row in dataframe.iterrows()
    ]


def _build_analysis(
    dataframe: pd.DataFrame,
    filename: str,
    dataset_id: str,
    version: int,
    mapping: dict[str, str | None],
    granularity: str,
    include_transit: bool,
    sales_months: int | None = None,
) -> dict:
    columns = [str(column) for column in dataframe.columns]
    detected = detectar_mapeo(columns)
    detected.update(mapping)
    mapping = detected
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")

    unavailable: dict[str, list[dict]] = {key: [] for key in (
        "resumen", "ventas", "inventario", "compras", "proveedores", "finanzas", "vendedores",
    )}
    stock = metricas.stock_efectivo(dataframe, mapping, incluir_transito=include_transit)
    raw_stock = metricas.num(dataframe, mapping.get("stock"))
    transit = metricas.num(dataframe, mapping.get("transito")) if include_transit else None
    stock_present = raw_stock.notna() if raw_stock is not None else pd.Series(False, index=dataframe.index)
    if transit is not None:
        stock_present |= transit.notna()
    state = metricas.estado_stock(dataframe, mapping, incluir_transito=include_transit)
    if state is not None:
        state = state.where(stock_present)
    base_kpis = metricas.calcular_kpis(dataframe, mapping, state, incluir_transito=include_transit)
    cost = metricas.num(dataframe, mapping.get("costo"))
    currency_column = mapping.get("moneda")
    currency_values = None
    if currency_column and currency_column in dataframe.columns:
        currency_values = dataframe[currency_column].astype("string").str.strip().replace("", pd.NA)
    currencies = currency_values.dropna().unique().tolist() if currency_values is not None else []
    currency_missing_for_cost = bool((currency_values.isna() & cost.notna()).any()) if currency_values is not None and cost is not None else False
    mixed_currencies = len(currencies) > 1 or currency_missing_for_cost
    currency = currencies[0] if len(currencies) == 1 and not currency_missing_for_cost else None
    valid_inventory_values = stock.notna() & cost.notna() if stock is not None and cost is not None else None
    monetary_available = bool(
        not mixed_currencies and valid_inventory_values is not None and valid_inventory_values.any()
    )
    if not monetary_available:
        reason = (
            "La fuente contiene varias monedas o filas sin moneda; no hay una conversión configurada."
            if mixed_currencies else "Asigna stock y costo unitario con valores numéricos para valorar el inventario."
        )
        unavailable["resumen"].append({"item": "valor_inventario", "reason": reason})
        unavailable["finanzas"].append({"item": "valor_inventario", "reason": reason})
    if mixed_currencies:
        for category in ("resumen", "compras", "finanzas"):
            unavailable[category].append({
                "item": "valores_monetarios",
                "reason": "La fuente contiene varias monedas o filas sin moneda; no hay una conversión configurada.",
            })

    monthly_columns = resolver_columnas_venta(
        columns,
        mapping.get("ventas_ultimo"),
        mapping.get("ventas_actual"),
    )
    monthly_columns = [
        column for column in monthly_columns
        if pd.to_numeric(dataframe[column], errors="coerce").notna().any()
    ]
    if sales_months:
        monthly_columns = monthly_columns[-sales_months:]
    historical = _monthly_history(dataframe, monthly_columns)
    transactions = metricas.ventas_por_fecha(
        dataframe,
        mapping.get("fecha_venta"),
        mapping.get("unidades_venta"),
        granularity,
    )
    monthly_transactions = (
        transactions if granularity == "Mensual" else metricas.ventas_por_fecha(
            dataframe,
            mapping.get("fecha_venta"),
            mapping.get("unidades_venta"),
            "Mensual",
        )
    )
    if sales_months:
        if monthly_transactions is not None and not monthly_transactions.empty:
            since = monthly_transactions["Fecha"].max() - pd.DateOffset(months=sales_months - 1)
            if granularity == "Anual":
                raise ValueError("Usa la granularidad mensual o diaria para filtrar por meses.")
            transactions = transactions.loc[transactions["Fecha"] >= since]
            monthly_transactions = monthly_transactions.loc[monthly_transactions["Fecha"] >= since]
        elif not historical:
            raise ValueError("Falta un histórico mensual o ventas fechadas para aplicar ese período.")
    transaction_points: list[dict] = []
    transaction_truncated = 0
    if transactions is not None and not transactions.empty:
        transaction_truncated = max(0, len(transactions) - MAX_CHART_POINTS)
        transaction_points = [
            {"label": row["Fecha"].strftime("%Y-%m-%d"), "value": _number(row["Unidades"]) or 0}
            for _, row in transactions.tail(MAX_CHART_POINTS).iterrows()
        ]

    sku_count = (
        int(dataframe[mapping["codigo"]].nunique(dropna=True))
        if mapping.get("codigo") and mapping["codigo"] in dataframe.columns else len(dataframe)
    )
    resumen_kpis = {**base_kpis, "skus": sku_count}
    if stock_present.any():
        resumen_kpis["stock_total"] = _number(stock.fillna(0).sum()) or 0
    else:
        for key in ("rotura", "bajo_minimo", "sobrestock"):
            resumen_kpis.pop(key, None)
        resumen_kpis.pop("stock_total", None)
    if not monetary_available:
        resumen_kpis.pop("valor_inventario", None)
        resumen_kpis.pop("sugerido_valor", None)

    stock_chart = _missing("Asigna una columna de stock para clasificar el inventario.")
    state_distribution: list[dict] = []
    if state is not None and state.notna().any():
        state_distribution = [
            {"label": label, "value": int(state.eq(label).sum())}
            for label in metricas.ESTADOS
        ]
        stock_chart = _chart("Estado del stock", "donut", state_distribution)
    else:
        reason = stock_chart["reason"] if state is None else "La columna de stock existe, pero no contiene valores numéricos válidos."
        stock_chart = _missing(reason)
        unavailable["resumen"].append({"item": "estado_stock", "reason": reason})
        unavailable["inventario"].append({"item": "estado_stock", "reason": reason})

    summary_sales = historical or [
        {"label": str(row["Fecha"].strftime("%Y-%m")), "value": _number(row["Unidades"]) or 0}
        for _, row in (monthly_transactions if monthly_transactions is not None else pd.DataFrame()).iterrows()
    ]
    if summary_sales:
        summary_sales_chart = _chart("Ventas mensuales", "line", summary_sales, source="historical" if historical else "transactions")
    else:
        reason = "No hay columnas históricas M.12–M.1 ni ventas transaccionales válidas con fecha y unidades."
        summary_sales_chart = _missing(reason)
        unavailable["resumen"].append({"item": "ventas_mensuales", "reason": reason})

    attention = metricas.atencion(dataframe, mapping, state, n=15, incluir_transito=include_transit)
    attention_records = _records(attention) if attention is not None else []
    suggestion_records: list[dict] = []
    purchase_kpis: dict = {}
    purchase_charts: dict = {}
    purchase_tables: dict = {"attention": attention_records, "suggestions": suggestion_records}
    suggested = metricas.num(dataframe, mapping.get("sugerido"))
    if suggested is not None and suggested.notna().any():
        quantities = suggested.fillna(0).clip(lower=0)
        purchase_kpis["suggested_units"] = _number(quantities.sum()) or 0
        purchase_kpis["items_to_buy"] = int(quantities.gt(0).sum())
        suggestion_values_available = bool(
            cost is not None
            and monetary_available
            and (not quantities.gt(0).any() or cost.loc[quantities.gt(0)].notna().all())
        )
        if suggestion_values_available:
            purchase_kpis["suggested_value"] = _number((quantities * cost.fillna(0)).sum()) or 0
        detail_columns = [column for role in (
            "codigo", "descripcion", "proveedor", "stock", "minimo", "sugerido", "costo",
        ) if (column := mapping.get(role)) and column in dataframe.columns]
        detail = dataframe.loc[quantities.gt(0), list(dict.fromkeys(detail_columns))].copy()
        detail.insert(0, "Unidades sugeridas", quantities.loc[detail.index])
        if suggestion_values_available:
            detail["Valor sugerido"] = (quantities.loc[detail.index] * cost.loc[detail.index]).fillna(0)
        suggestion_records = _records(detail.head(100))
        purchase_tables["suggestions"] = suggestion_records
        provider_column = mapping.get("proveedor")
        if quantities.gt(0).any() and provider_column and provider_column in dataframe.columns and suggestion_values_available:
            by_provider = pd.DataFrame({
                "Proveedor": dataframe[provider_column].fillna("Sin proveedor").astype(str),
                "Valor": quantities * cost.fillna(0),
            }).groupby("Proveedor", as_index=False)["Valor"].sum().nlargest(8, "Valor")
            purchase_charts["purchase_by_supplier"] = _chart(
                "Valor sugerido por proveedor", "bar", _records_chart(by_provider, "Proveedor", "Valor"),
                currency=currency,
            )
        else:
            reason = (
                "Asigna proveedor, sugerencias positivas y costo unitario completo para valorar las compras por proveedor."
                if monetary_available else "No se suman valores de proveedores porque faltan costos o la fuente mezcla monedas."
            )
            purchase_charts["purchase_by_supplier"] = _missing(reason)
            unavailable["compras"].append({"item": "purchase_by_supplier", "reason": reason})
    else:
        reason = "No hay sugerencias válidas en la fuente; ejecuta Proyectado y usa su resultado."
        purchase_charts["purchase_by_supplier"] = _missing(reason)
        unavailable["compras"].append({"item": "suggestions", "reason": reason})
        unavailable["resumen"].append({"item": "sugerencias_de_compra", "reason": reason})
    if "suggested_value" in purchase_kpis:
        resumen_kpis["sugerido_valor"] = purchase_kpis["suggested_value"]
    else:
        resumen_kpis.pop("sugerido_valor", None)
        if suggested is not None and suggested.notna().any() and not mixed_currencies:
            unavailable["resumen"].append({
                "item": "valor_sugerido",
                "reason": "Falta costo unitario válido en uno o más artículos sugeridos.",
            })

    inventory_charts: dict = {"stock_state": stock_chart}
    inventory_tables = {"attention": attention_records}
    inventory_kpis: dict = {}
    if stock_present.any():
        inventory_kpis["skus"] = sku_count
        inventory_kpis["stock_total"] = _number(stock.fillna(0).sum()) or 0
        inventory_kpis.update({key: base_kpis[key] for key in ("rotura", "bajo_minimo", "sobrestock") if key in base_kpis})
    else:
        inventory_kpis["skus"] = sku_count

    provenance_column = mapping.get("procedencia")
    if provenance_column and provenance_column in dataframe.columns:
        provenance = metricas.conteo(dataframe[provenance_column], "Procedencia")
        if not provenance.empty:
            inventory_charts["provenance"] = _chart(
                "Procedencia del inventario", "donut", _records_chart(provenance, "Procedencia", "SKUs"),
            )
        else:
            reason = "La columna de procedencia no contiene valores válidos."
            inventory_charts["provenance"] = _missing(reason)
            unavailable["inventario"].append({"item": "provenance", "reason": reason})
    else:
        reason = "Asigna una columna de procedencia para separar inventario local e internacional."
        inventory_charts["provenance"] = _missing(reason)
        unavailable["inventario"].append({"item": "provenance", "reason": reason})

    group_values = None
    if monetary_available:
        group_values = metricas.valor_por_grupo(
            dataframe, mapping, n=8, incluir_transito=include_transit,
        )
    if group_values is not None:
        group_chart = _chart("Valor de inventario por grupo", "bar", _records_chart(group_values, "Grupo", "Valor"), currency=currency)
        inventory_charts["inventory_by_group"] = group_chart
    else:
        reason = (
            "La fuente contiene varias monedas o filas sin moneda; configura conversión antes de sumar valores."
            if mixed_currencies else "Asigna grupo, stock y costo unitario con datos válidos para calcular el valor por familia."
        )
        inventory_charts["inventory_by_group"] = _missing(reason)
        unavailable["inventario"].append({"item": "inventory_by_group", "reason": reason})

    if historical:
        sales_matrix = dataframe[monthly_columns].apply(pd.to_numeric, errors="coerce").fillna(0).clip(lower=0)
        totals = sales_matrix.sum(axis=1)
        positions = totals.sort_values(kind="stable").head(12).index
        low_rotation = pd.DataFrame({"Unidades vendidas": totals.loc[positions]})
        code_column, description_column = mapping.get("codigo"), mapping.get("descripcion")
        if code_column and code_column in dataframe.columns:
            fallback_codes = pd.Series(positions.astype(str), index=positions, dtype="string")
            low_rotation.insert(0, "Código", dataframe.loc[positions, code_column].astype("string").fillna(fallback_codes))
        if description_column and description_column in dataframe.columns:
            low_rotation["Descripción"] = dataframe.loc[positions, description_column].astype("string").fillna("")
        rotation_chart_records = low_rotation.reset_index(drop=True)
        if "Código" in rotation_chart_records:
            rotation_chart_records["Artículo"] = rotation_chart_records["Código"].astype(str)
        elif "Descripción" in rotation_chart_records:
            rotation_chart_records["Artículo"] = rotation_chart_records["Descripción"].astype(str)
        else:
            rotation_chart_records["Artículo"] = [f"Fila {int(position) + 1}" for position in positions]
        inventory_charts["low_rotation"] = _chart(
            "12 artículos de menor venta acumulada", "bar", _records_chart(
                rotation_chart_records,
                "Artículo", "Unidades vendidas",
            ),
        )
        inventory_tables["low_rotation"] = _records(low_rotation.reset_index(drop=True))
    else:
        reason = "No se encontraron columnas históricas mensuales para estimar la rotación."
        inventory_charts["low_rotation"] = _missing(reason)
        unavailable["inventario"].append({"item": "low_rotation", "reason": reason})

    sales_charts: dict = {
        "historical_sales": _chart("Ventas mensuales", "line", historical, source="M.12–M.1")
        if historical else _missing("No se encontraron columnas históricas M.12–M.1."),
        "transactional_sales": _chart(
            "Evolución de ventas por fecha", "line", transaction_points,
            granularity=granularity, truncated_points=transaction_truncated,
        ) if transaction_points else _missing("Asigna fecha de venta y unidades vendidas con valores válidos."),
    }
    if not historical:
        unavailable["ventas"].append({"item": "historical_sales", "reason": sales_charts["historical_sales"]["reason"]})
    if not transaction_points:
        unavailable["ventas"].append({"item": "transactional_sales", "reason": sales_charts["transactional_sales"]["reason"]})

    trend_column = mapping.get("tendencia")
    if trend_column and trend_column in dataframe.columns:
        trends = dataframe[trend_column].dropna().astype("string").str.strip()
        normalized_trends = trends.map(lambda value: {
            "a_alza": "A Alza", "alza": "A Alza", "moderada": "Moderada",
            "ventas_bajas": "Ventas Bajas", "venta_baja": "Ventas Bajas",
        }.get(value.casefold().replace(" ", "_"), value))
        trend_counts = metricas.conteo(normalized_trends, "Tendencia")
        if not trend_counts.empty:
            sales_charts["item_trend"] = _chart(
                "Tendencia por artículo", "bar", _records_chart(trend_counts, "Tendencia", "SKUs"),
            )
        else:
            reason = "La columna de tendencia no contiene valores válidos."
            sales_charts["item_trend"] = _missing(reason)
            unavailable["ventas"].append({"item": "item_trend", "reason": reason})
    else:
        reason = "Asigna una columna con la tendencia calculada de cada artículo."
        sales_charts["item_trend"] = _missing(reason)
        unavailable["ventas"].append({"item": "item_trend", "reason": reason})

    abc_column = mapping.get("abc_sistema")
    if abc_column and abc_column in dataframe.columns and dataframe[abc_column].notna().any():
        abc_counts = metricas.conteo(dataframe[abc_column], "ABC")
        if not abc_counts.empty:
            sales_charts["abc_count"] = _chart("Artículos por clasificación ABC", "bar", _records_chart(abc_counts, "ABC", "SKUs"))
        else:
            sales_charts["abc_count"] = _missing("La clasificación ABC no contiene valores válidos.")
            unavailable["ventas"].append({"item": "abc_count", "reason": sales_charts["abc_count"]["reason"]})
        abc_values = None
        if monetary_available:
            abc_values = pd.DataFrame({
                "ABC": dataframe[abc_column].astype("string").fillna("Sin clasificación"),
                "Valor": stock.fillna(0) * cost.fillna(0),
            }).groupby("ABC", as_index=False)["Valor"].sum()
        if abc_values is not None:
            sales_charts["abc_inventory_value"] = _chart(
                "Valor de inventario por ABC", "bar", _records_chart(abc_values, "ABC", "Valor"), currency=currency,
            )
        else:
            sales_charts["abc_inventory_value"] = _missing("Asigna ABC, stock y costo unitario; no se mezclan monedas distintas.")
        if historical:
            abc_monthly = []
            classifications = dataframe[abc_column].astype("string").fillna("Sin clasificación")
            for index, column in enumerate(monthly_columns):
                month_values = pd.to_numeric(dataframe[column], errors="coerce").fillna(0).clip(lower=0)
                grouped = pd.DataFrame({"ABC": classifications, "Unidades": month_values}).groupby("ABC")["Unidades"].sum()
                for category, value in grouped.items():
                    abc_monthly.append({"label": str(category), "series": str(column), "value": _number(value) or 0})
            sales_charts["abc_monthly_sales"] = _chart("Ventas mensuales por ABC", "grouped-bar", abc_monthly)
        else:
            sales_charts["abc_monthly_sales"] = _missing("La clasificación ABC existe, pero no hay ventas mensuales M.12–M.1.")
    else:
        reason = "Asigna una clasificación ABC para distribuir los artículos y su valor."
        for chart_key in ("abc_count", "abc_inventory_value", "abc_monthly_sales"):
            sales_charts[chart_key] = _missing(reason)
        unavailable["ventas"].append({"item": "abc_classification", "reason": reason})

    lead = metricas.lead_por_proveedor(dataframe, mapping, n=8)
    provider_charts: dict = {}
    provider_kpis: dict = {}
    if lead is not None and not lead.empty:
        lead = lead.loc[lead["Proveedor"].notna() & lead["Días"].notna() & lead["Proveedor"].ne("nan")]
    if lead is not None and not lead.empty:
        lead = lead.sort_values("Días", ascending=False, kind="stable")
        provider_charts["lead_time"] = _chart("Lead time promedio por proveedor", "bar", _records_chart(lead, "Proveedor", "Días"), unit="días")
        provider_kpis["average_lead_time_days"] = _number(metricas.num(dataframe, mapping.get("leadtime")).mean())
    else:
        reason = "Asigna proveedor y lead time para calcular días promedio por proveedor."
        provider_charts["lead_time"] = _missing(reason)
        unavailable["proveedores"].append({"item": "lead_time", "reason": reason})
    supplier_column = mapping.get("proveedor")
    for role, key, title in (("pais", "country", "Proveedores por país"), ("tipo_proveedor", "supplier_type", "Proveedores por tipo")):
        column = mapping.get(role)
        if supplier_column and supplier_column in dataframe.columns and column and column in dataframe.columns:
            suppliers = dataframe[[supplier_column, column]].dropna().drop_duplicates(subset=[supplier_column])
            counts = suppliers.groupby(column, as_index=False)[supplier_column].nunique().rename(
                columns={column: "Categoría", supplier_column: "Proveedores"},
            )
            if not counts.empty:
                provider_charts[key] = _chart(title, "donut", _records_chart(counts, "Categoría", "Proveedores"))

    finance_kpis: dict = {}
    finance_charts: dict = {}
    if monetary_available:
        finance_kpis["inventory_value"] = _number((stock.fillna(0) * cost.fillna(0)).sum()) or 0
        if group_values is not None:
            finance_charts["inventory_by_group"] = _chart(
                "Valor disponible por grupo", "bar", _records_chart(group_values, "Grupo", "Valor"), currency=currency,
            )
    else:
        reason = "Asigna stock y costo unitario para valorar el inventario." if not mixed_currencies else "No se mezclan monedas sin una conversión configurada."
        unavailable["finanzas"].append({"item": "inventory_value", "reason": reason})
    if "suggested_value" in purchase_kpis:
        finance_kpis["suggested_purchase_value"] = purchase_kpis["suggested_value"]
    if abc_column and abc_column in dataframe.columns and monetary_available:
        finance_charts["value_by_abc"] = sales_charts.get("abc_inventory_value", _missing("Faltan datos ABC."))
    elif "value_by_abc" not in finance_charts:
        finance_charts["value_by_abc"] = _missing("Asigna ABC, stock y costo unitario para comparar el valor por clasificación.")
        unavailable["finanzas"].append({"item": "value_by_abc", "reason": finance_charts["value_by_abc"]["reason"]})
    if mixed_currencies:
        finance_kpis.clear()

    categories = {
        "resumen": _category(
            resumen_kpis,
            {"stock_state": stock_chart, "monthly_sales": summary_sales_chart},
            {"attention": attention_records, "suggestions": suggestion_records},
            unavailable["resumen"],
        ),
        "ventas": _category({"historical_months": len(monthly_columns)} if historical else {}, sales_charts, {}, unavailable["ventas"]),
        "inventario": _category(inventory_kpis, inventory_charts, inventory_tables, unavailable["inventario"]),
        "compras": _category(purchase_kpis, purchase_charts, purchase_tables, unavailable["compras"]),
        "proveedores": _category(provider_kpis, provider_charts, {}, unavailable["proveedores"]),
        "finanzas": _category(finance_kpis, finance_charts, {}, unavailable["finanzas"]),
        "vendedores": {
            "available": False,
            "kpis": {},
            "charts": {},
            "tables": {},
            "unavailable": [{
                "item": "independent_seller_analysis",
                "reason": "Vendedores conserva su fuente y mapeo independientes; abre el módulo Vendedores para analizar sus datos.",
            }],
        },
    }
    return {
        "status": "ok",
        "source_id": dataset_id,
        "source": filename,
        "version": version,
        "rows": len(dataframe),
        "mapping": mapping,
        "currency": currency,
        "categories": categories,
    }


def filter_dashboard(dataframe, filters):
    for column, value in filters.items():
        choices = value if isinstance(value, list) else [value]
        if column not in dataframe or not 1 <= len(choices) <= 10 or any(len(v) > 256 for v in choices):
            raise ValueError("Filtro inválido.")
        dataframe = dataframe.loc[dataframe[column].astype("string").isin(choices)]
    if filters and dataframe.empty:
        raise ValueError("Sin coincidencias para estos filtros.")
    return dataframe


def analizar_sesion_dashboard(request: DashboardAnalysisRequest, owner_id: str) -> dict:
    """Analiza una sesión propia de Datos lineal y devuelve solo agregados acotados."""
    with access_data_session(request.dataset_id, owner_id) as session:
        return _analizar_sesion_dashboard(request, owner_id, session)


def _analizar_sesion_dashboard(request: DashboardAnalysisRequest, owner_id: str, session) -> dict:
    dataframe = session.dataframe.copy(deep=False)
    filename = session.filename
    version = session.edit_version
    charts = list(session.charts)
    chart_version = session.chart_version
    columns = [str(column) for column in dataframe.columns]
    mapping = detectar_mapeo(columns)
    mapping.update(request.mapping)
    invalid = [column for column in mapping.values() if column is not None and column not in columns]
    if invalid:
        raise ValueError("Una o más columnas del mapeo no pertenecen a la fuente seleccionada.")
    cache_key = (
        owner_id,
        request.dataset_id,
        version,
        tuple(sorted(mapping.items())),
        request.granularity,
        request.include_transit, request.sales_months,
        tuple(sorted((k, tuple(v) if isinstance(v, list) else v) for k, v in request.filters.items())), chart_version,
    )
    with _analysis_cache_lock:
        cached = _analysis_cache.get(cache_key)
        if cached is not None:
            _analysis_cache.move_to_end(cache_key)
            return cached

    dataframe = filter_dashboard(dataframe, request.filters)
    result = _build_analysis(
        dataframe,
        filename,
        request.dataset_id,
        version,
        mapping,
        request.granularity,
        request.include_transit, request.sales_months,
    )
    if charts:
        from backend.services.series import grouped_points
        summary = result["categories"]["resumen"]
        for index, spec in enumerate(charts):
            try:
                points = grouped_points(dataframe, spec)
                points = [{"label": p["label"], "value": _number(p["value"])} for p in points]
            except (KeyError, TypeError, ValueError):
                summary["unavailable"].append({"item": spec["metric"], "reason": "Revisa el esquema del gráfico."})
                continue
            summary["charts"][f"arex_{index}"] = _chart(
                spec["metric"] + " · " + spec["group"], "line" if spec.get("monthly") else "bar", points)
            summary["available"] = True
    with _analysis_cache_lock:
        _analysis_cache[cache_key] = result
        while len(_analysis_cache) > MAX_ANALYSIS_CACHE_ENTRIES:
            _analysis_cache.popitem(last=False)
    return result