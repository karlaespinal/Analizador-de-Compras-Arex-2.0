"""Adaptador seguro entre versiones publicadas y el motor heredado de Proyectado."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

import pandas as pd

from backend.services import dashboard_intelligence, model_registry

MAX_PUBLISHED_SOURCE_ROWS = 250_000
MAX_PUBLISHED_SOURCE_COLUMNS = 500
MAX_PUBLISHED_SOURCE_MEMORY_BYTES = 128 * 1024 * 1024
MAX_PREVIEW_ROWS = 100


class ProcurementSourceError(ValueError):
    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


_ROLE_LABELS = {
    "codigo": "Código de artículo",
    "descripcion": "Descripción",
    "stock": "Existencias",
    "transito": "Mercancía en tránsito",
    "compra": "Compras abiertas",
    "pendiente_despacho": "Cantidad comprometida / pendiente",
    "min_pedido_proveedor": "Cantidad mínima de compra",
    "multiplo_proveedor": "Múltiplo de compra",
    "minimo": "Stock de seguridad / mínimo",
    "maximo": "Stock máximo",
    "leadtime": "Lead time",
    "venta_prom": "Demanda promedio",
    "prediccion": "Demanda prevista ya calculada",
    "costo": "Costo unitario",
    "precio_venta": "Precio de venta",
    "abc_sistema": "Clasificación ABC existente",
    "marca": "Marca",
    "numero_interno": "Referencia interna",
    "fecha_llegada": "Fecha estimada de llegada",
    "fecha_snapshot": "Fecha del snapshot de inventario",
    "almacen": "Almacén",
    "descripcion_en": "Descripción en inglés",
}
_ROLE_ALIASES = {
    "codigo": ("codigo", "codigo articulo", "codigo producto", "sku", "referencia", "part number", "product code"),
    "descripcion": ("descripcion", "descripcion articulo", "nombre producto", "product description"),
    "stock": ("stock", "existencias", "inventario disponible", "stock disponible", "available stock", "quantity on hand"),
    "transito": ("transito", "stock en transito", "mercancia en transito", "in transit", "on order"),
    "compra": ("compras abiertas", "ordenes abiertas", "purchase orders", "open po"),
    "pendiente_despacho": ("pendiente despacho", "cantidad comprometida", "reservado", "committed quantity", "reserved stock"),
    "min_pedido_proveedor": ("minimo de compra", "cantidad minima proveedor", "minimum order quantity", "moq"),
    "multiplo_proveedor": ("multiplo compra", "multiple de compra", "order multiple", "pack size"),
    "minimo": ("stock minimo", "stock seguridad", "safety stock", "minimum stock"),
    "maximo": ("stock maximo", "maximum stock"),
    "leadtime": ("lead time", "tiempo abastecimiento", "plazo entrega", "dias entrega", "lead time days"),
    "venta_prom": ("venta promedio", "demanda promedio", "average demand", "average sales"),
    "prediccion": ("prediccion", "demanda prevista", "forecast quantity"),
    "costo": ("costo", "costo unitario", "cost", "unit cost", "purchase cost"),
    "precio_venta": ("precio venta", "precio unitario", "sales price", "unit price"),
    "abc_sistema": ("clasificacion abc", "abc", "abc class"),
    "marca": ("marca", "fabricante", "brand", "manufacturer"),
    "numero_interno": ("numero interno", "referencia interna", "internal reference"),
    "fecha_llegada": ("fecha llegada", "fecha estimada llegada", "expected arrival", "eta"),
    "fecha_snapshot": ("fecha snapshot", "fecha inventario", "fecha corte inventario", "snapshot date", "inventory date"),
    "almacen": ("almacen", "warehouse", "ubicacion", "location"),
    "descripcion_en": ("descripcion ingles", "english description"),
}
_EXTRA = {
    "familia": ("familia", "family"), "proveedor": ("proveedor", "supplier", "supplier id"),
    "categoria": ("categoria", "category"), "unidad": ("unidad", "unit", "uom"),
    "moneda": ("moneda", "currency"), "fisico": ("stock fisico",),
    "reservado": ("stock reservado", "reservado"), "comprometido": ("cantidad comprometida",),
    "valor_inventario": ("valor inventario",), "identidad": ("estado identidad", "identity status"),
    "maestro": ("codigo maestro", "master id"),
}
_ROLE_LABELS.update({key: key.replace("_", " ").capitalize() for key in _EXTRA})
_ROLE_ALIASES.update(_EXTRA)
_ROLE_ALIASES["pendiente_despacho"] = ("pendiente despacho", "pendiente recepcion")
_TEXT_ROLES = set(_EXTRA) - {"fisico", "reservado", "comprometido", "valor_inventario"} | {"codigo", "descripcion", "marca", "numero_interno", "almacen", "descripcion_en"}
_NUMERIC_ROLES = {
    "fisico", "reservado", "comprometido", "valor_inventario", "stock", "transito", "compra", "pendiente_despacho", "min_pedido_proveedor", "multiplo_proveedor",
    "minimo", "maximo", "leadtime", "venta_prom", "prediccion", "costo", "precio_venta",
}


def _normalize(value: object) -> str:
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(character for character in text if not unicodedata.combining(character))
    return " ".join(re.sub(r"[^a-zA-Z0-9]+", " ", text).casefold().split())


def _consumable(model_id: str, version: int, owner_id: str, company_id: str | None,
                expected_snapshot_sha256: str | None = None) -> dict[str, Any]:
    try:
        resolved = dashboard_intelligence.consumable_model(
            model_id, version, owner_id, company_id, expected_snapshot_sha256,
        )
    except dashboard_intelligence.DashboardIntelligenceError as exc:
        raise ProcurementSourceError(exc.detail, exc.status_code) from exc
    model = resolved["model"]
    if model.get("status") == "archived" or model.get("status") not in {"published", "stale"}:
        raise ProcurementSourceError("El modelo no tiene una versión publicada disponible para Proyectado.", 404)
    return resolved


def list_published_models(owner_id: str, company_id: str | None, *, search: str | None,
                          offset: int, limit: int) -> dict[str, Any]:
    try:
        return dashboard_intelligence.list_published_models(
            owner_id, company_id, search=search, offset=offset, limit=limit,
        )
    except dashboard_intelligence.DashboardIntelligenceError as exc:
        raise ProcurementSourceError(exc.detail, exc.status_code) from exc


def list_model_versions(model_id: str, owner_id: str, company_id: str | None) -> list[dict[str, Any]]:
    try:
        model = model_registry.get_model(model_id, owner_id, company_id)
        if model.get("status") not in {"published", "stale"} or model.get("current_version") is None:
            raise ProcurementSourceError("El modelo no tiene publicaciones disponibles para Proyectado.", 404)
        return model_registry.list_versions(model_id, owner_id, company_id)
    except model_registry.ModelRegistryError as exc:
        raise ProcurementSourceError(exc.detail, exc.status_code) from exc


def _source_metadata(resolved: dict[str, Any], source_id: str) -> dict[str, Any]:
    source = next((item for item in resolved["sources"] if str(item.get("source_id")) == source_id), None)
    if source is None:
        raise ProcurementSourceError("La fuente no pertenece a la versión publicada seleccionada.", 404)
    rows = source.get("rows")
    columns = source.get("columns") or []
    if not isinstance(rows, int) or rows < 0 or rows > MAX_PUBLISHED_SOURCE_ROWS:
        raise ProcurementSourceError(
            f"La fuente supera el límite seguro de {MAX_PUBLISHED_SOURCE_ROWS:,} filas para Proyectado.", 413,
        )
    if len(columns) > MAX_PUBLISHED_SOURCE_COLUMNS:
        raise ProcurementSourceError(
            f"La fuente supera el límite seguro de {MAX_PUBLISHED_SOURCE_COLUMNS} columnas para Proyectado.", 413,
        )
    return source


def published_model_context(model_id: str, owner_id: str, company_id: str | None) -> dict[str, Any]:
    """Devuelve catálogo de modelos publicados sin transferir registros de las fuentes."""
    try:
        model = model_registry.get_model(model_id, owner_id, company_id)
        if model.get("status") not in {"published", "stale"} or model.get("current_version") is None:
            raise ProcurementSourceError("El modelo no tiene una versión publicada disponible.", 404)
        versions = model_registry.list_versions(model_id, owner_id, company_id)
        return {"model": model, "versions": versions}
    except model_registry.ModelRegistryError as exc:
        raise ProcurementSourceError(exc.detail, exc.status_code) from exc


def published_version_context(model_id: str, version: int, owner_id: str,
                              company_id: str | None) -> dict[str, Any]:
    from backend.services.procurement_context import FEEDS
    resolved = _consumable(model_id, version, owner_id, company_id)
    snapshot = resolved["snapshot"]
    model = resolved["model"]
    publication = resolved["published"]
    sources = []
    for source in resolved["sources"]:
        if not isinstance(source.get("rows"), int) or source["rows"] > MAX_PUBLISHED_SOURCE_ROWS:
            availability = "exceeds_limit"
        elif len(source.get("columns") or []) > MAX_PUBLISHED_SOURCE_COLUMNS:
            availability = "exceeds_limit"
        else:
            availability = "available"
        sources.append({
            "source_id": source.get("source_id"),
            "logical_name": source.get("logical_name"),
            "source_kind": source.get("source_kind"),
            "rows": source.get("rows"),
            "columns": source.get("columns", []),
            "dtype_manifest": source.get("dtype_manifest", []),
            "artifact_format": source.get("artifact_format"),
            "artifact_sha256": source.get("artifact_sha256"),
            "availability": availability,
        })
    return {
        "model": {
            "model_id": model_id,
            "name": model.get("name"),
            "category": model.get("category"),
            "status": model.get("status"),
            "version": version,
            "current_version": model.get("current_version"),
            "published_at": publication.get("published_at"),
            "source_revision": snapshot.get("project", {}).get("revision"),
            "snapshot_sha256": publication.get("snapshot_sha256"),
            "is_latest": int(model.get("current_version") or 0) == version,
        },
        "sources": sources,
        "dimensions": resolved["catalog"].get("dimensions", []),
        "hierarchies": resolved["catalog"].get("hierarchies", []),
        "measures": resolved["catalog"].get("measures", []),
        "relationships": resolved["relationships"],
        "quality": snapshot.get("validation") or resolved["published"].get("validation") or {},
        "procurement": {
            "required": ["codigo", "stock", "demanda histórica, venta promedio o predicción"],
            "optional": ["transito", "compra", "pendiente_despacho", "costo", "leadtime", "minimo", "maximo", "marca", "almacen"],
            "conditional": {key: {"required": sorted(required), "optional": sorted(optional | {"unidad"})}
                            for key, (required, optional) in FEEDS.items()},
            "mdm": (publication.get("validation") or {}).get("mdm_references", []),
            "source_mode": "inventory + optional published feeds",
        },
    }


def _load_published_source(model_id: str, version: int, source_id: str, owner_id: str,
                           company_id: str | None, expected_snapshot_sha256: str) -> tuple[pd.DataFrame, dict[str, Any], dict[str, Any]]:
    resolved = _consumable(model_id, version, owner_id, company_id, expected_snapshot_sha256)
    source = _source_metadata(resolved, source_id)
    try:
        frame, provenance = model_registry.get_published_source(model_id, version, source_id, owner_id, company_id)
    except model_registry.ModelRegistryError as exc:
        raise ProcurementSourceError(exc.detail, exc.status_code) from exc
    actual_memory = int(frame.memory_usage(index=True, deep=True).sum())
    if actual_memory > MAX_PUBLISHED_SOURCE_MEMORY_BYTES:
        raise ProcurementSourceError("La fuente publicada supera el límite temporal de 128 MiB para Proyectado.", 413)
    if len(frame) != source["rows"] or [str(column) for column in frame.columns] != source.get("columns", []):
        raise ProcurementSourceError("La fuente recuperada no coincide con el manifiesto publicado.", 409)
    provenance = {
        **provenance,
        "model_id": model_id,
        "model_name": resolved["model"].get("name"),
        "model_version": version,
        "snapshot_sha256": resolved["published"]["snapshot_sha256"],
        "source_id": source_id,
        "source_revision": resolved["snapshot"].get("project", {}).get("revision"),
        "source_kind": source.get("source_kind"),
        "artifact_sha256": source.get("artifact_sha256"),
        "mdm_reference": next((ref for ref in (resolved["published"].get("validation") or {}).get("mdm_references", [])
                               if str(ref.get("source_id")) == source_id and ref.get("is_current")), None),
        "read_only_origin": True,
    }
    if str(source.get("dataset_id", "")).startswith("mdm:") and not provenance["mdm_reference"]:
        raise ProcurementSourceError("Fuente maestra sin validación de publicación.", 409)
    return frame, source, provenance


def source_mapping_suggestions(model_id: str, version: int, source_id: str, owner_id: str,
                               company_id: str | None, expected_snapshot_sha256: str) -> dict[str, Any]:
    resolved = _consumable(model_id, version, owner_id, company_id, expected_snapshot_sha256)
    source = _source_metadata(resolved, source_id)
    columns = [str(column) for column in source.get("columns", [])]
    manifest = source.get("dtype_manifest") or []
    dtypes = {}
    if isinstance(manifest, list):
        for item in manifest:
            if isinstance(item, dict):
                name = item.get("column") or item.get("name")
                dtype = item.get("dtype") or item.get("type")
                if name is not None and dtype is not None:
                    dtypes[str(name)] = str(dtype).casefold()
    semantic_columns: dict[str, list[str]] = {}
    for dimension in resolved["catalog"].get("dimensions", []):
        if str(dimension.get("source_id")) == source_id and dimension.get("column"):
            semantic_columns.setdefault(str(dimension["column"]), []).append(
                f"Dimensión semántica: {dimension.get('label') or dimension.get('name') or dimension['column']}"
            )
    for measure in resolved["catalog"].get("measures", []):
        if str(measure.get("source_id")) == source_id and measure.get("column"):
            semantic_columns.setdefault(str(measure["column"]), []).append(
                f"Medida publicada: {measure.get('label') or measure.get('measure_id')}"
            )
    candidates: dict[str, list[dict[str, Any]]] = {}
    for role, aliases in _ROLE_ALIASES.items():
        role_candidates = []
        for column in columns:
            normalized = _normalize(column)
            alias_match = next((alias for alias in aliases if _normalize(alias) == normalized), None)
            name_evidence = bool(alias_match)
            semantic_evidence = column in semantic_columns
            dtype = dtypes.get(column, "")
            type_evidence = bool(
                (role in _TEXT_ROLES and any(token in dtype for token in ("str", "text", "object", "utf8", "string")))
                or (role in _NUMERIC_ROLES and any(token in dtype for token in (
                    "int", "float", "double", "decimal", "numeric", "number",
                )))
                or (role in {"fecha_llegada", "fecha_snapshot"} and any(token in dtype for token in ("date", "time")))
            )
            evidence = []
            if name_evidence:
                evidence.append(f"Nombre compatible con «{_ROLE_LABELS[role]}».")
            evidence.extend(semantic_columns.get(column, []))
            if type_evidence:
                evidence.append(f"Tipo de dato compatible ({dtype}).")
            score = (0.55 if name_evidence else 0) + (0.25 if semantic_evidence else 0) + (0.20 if type_evidence else 0)
            if evidence:
                role_candidates.append({
                    "column": column,
                    "score": round(score, 2),
                    "evidence": evidence,
                    "recommended": name_evidence and type_evidence,
                    "dtype": dtype or None,
                })
        role_candidates.sort(key=lambda item: (-item["score"], item["column"]))
        candidates[role] = role_candidates[:5]
    return {
        "source_id": source_id,
        "model_version": version,
        "snapshot_sha256": expected_snapshot_sha256,
        "requires_user_confirmation": True,
        "score_is_probability": False,
        "suggestions": candidates,
    }


def _apply_snapshot_policy(frame: pd.DataFrame, mapping: dict[str, str | None], config: dict[str, Any]) -> tuple[pd.DataFrame, list[str]]:
    policy = config.get("politica_snapshot", "as_published")
    date_column = mapping.get("fecha_snapshot")
    cutoff = config.get("fecha_corte")
    if not date_column:
        if policy != "as_published":
            raise ProcurementSourceError("Mapea una columna de fecha de snapshot para aplicar la política temporal seleccionada.")
        return frame, []
    if policy == "as_published":
        raise ProcurementSourceError("Selecciona una política de snapshot explícita; no se sumarán snapshots históricos como existencias actuales.")
    if not cutoff:
        raise ProcurementSourceError("Define una fecha de corte para consolidar los snapshots de inventario.")
    item_column = mapping.get("codigo")
    if not item_column:
        raise ProcurementSourceError("Mapea el código de artículo antes de consolidar snapshots.")
    entity_columns = [item_column]
    if policy == "latest_per_item" and mapping.get("almacen"):
        raise ProcurementSourceError("Usa la política por almacén para evitar descartar ubicaciones.")
    if policy == "latest_per_item_warehouse" or (policy == "exact_cutoff" and mapping.get("almacen")):
        warehouse_column = mapping.get("almacen")
        if not warehouse_column:
            raise ProcurementSourceError("La política por artículo y almacén requiere mapear el almacén.")
        entity_columns.append(warehouse_column)
    dates = pd.to_datetime(frame[date_column], errors="coerce", utc=True)
    invalid_date_rows = int(dates.isna().sum())
    if invalid_date_rows:
        raise ProcurementSourceError(
            f"{invalid_date_rows} filas tienen una fecha de snapshot vacía o inválida; corrígelas antes de consolidar existencias.",
            409,
        )
    cutoff_exclusive = pd.Timestamp(cutoff, tz="UTC") + pd.DateOffset(days=1)
    if "__arex_snapshot_date" in frame:
        raise ProcurementSourceError("El nombre __arex_snapshot_date está reservado.")
    valid = frame.loc[dates.notna()].copy()
    valid["__arex_snapshot_date"] = dates.loc[dates.notna()]
    valid = valid.loc[valid["__arex_snapshot_date"] < cutoff_exclusive]
    if valid.empty:
        raise ProcurementSourceError("No hay snapshots válidos hasta la fecha de corte seleccionada.")
    duplicate_keys = [*entity_columns, "__arex_snapshot_date"]
    if valid.duplicated(duplicate_keys, keep=False).any():
        raise ProcurementSourceError("Hay snapshots duplicados para la misma entidad y fecha; resuélvelos antes de planificar.", 409)
    if policy == "exact_cutoff":
        exact = valid.loc[valid["__arex_snapshot_date"].dt.date == pd.Timestamp(cutoff).date()]
        expected = frame[entity_columns].drop_duplicates()
        actual = exact[entity_columns].drop_duplicates()
        if len(expected.merge(actual, on=entity_columns, how="left", indicator=True).query("_merge == 'left_only'")):
            raise ProcurementSourceError("Faltan snapshots en la fecha exacta de corte para algunas entidades.", 409)
        if exact.duplicated(entity_columns).any():
            raise ProcurementSourceError("Varios snapshots por entidad el mismo día.", 409)
        selected = exact
    else:
        selected = (
            valid.sort_values("__arex_snapshot_date")
            .drop_duplicates(entity_columns, keep="last")
        )
    if len(selected) != len(frame[entity_columns].drop_duplicates()):
        raise ProcurementSourceError("Hay entidades sin existencias informadas hasta la fecha de corte.")
    selected = selected.drop(columns=["__arex_snapshot_date"])
    return selected, [
        f"Inventario consolidado con política {policy} hasta {pd.Timestamp(cutoff).date().isoformat()}; "
        "el motor heredado suma existencias por artículo y puede agrupar almacenes.",
    ]


def prepare_published_frame(request, owner_id: str):
    from backend.services.consolidation.analytics.engine import query_slot
    with query_slot():
        return _prepare_inventory(request, owner_id)


def _prepare_inventory(request, owner_id: str) -> tuple[pd.DataFrame, str, dict[str, str | None], dict[str, Any], list[str]]:
    """Carga una única fuente inmutable, revisa su grano y devuelve advertencias explícitas."""
    frame, source_meta, provenance = _load_published_source(
        str(request.model_id), request.model_version, str(request.source_id), owner_id,
        request.company_id, request.expected_snapshot_sha256,
    )
    from backend.services.projected import _explicit_mapping_for

    mapping = _explicit_mapping_for([str(column) for column in frame.columns], request.mapping)
    warnings: list[str] = []
    if request.config.almacenes:
        warehouse = mapping.get("almacen")
        if not warehouse or set(request.config.almacenes) - set(frame[warehouse]):
            raise ProcurementSourceError("Almacenes no disponibles en la publicación.")
        frame = frame.loc[frame[warehouse].isin(request.config.almacenes)]
    frame, snapshot_warnings = _apply_snapshot_policy(frame, mapping, request.config.model_dump())
    warnings.extend(snapshot_warnings)
    code_column = mapping.get("codigo")
    if code_column and pd.api.types.is_numeric_dtype(frame[code_column].dtype):
        raise ProcurementSourceError(
            "El código de artículo publicado es numérico; vuelve a publicar la fuente como texto para conservar ceros iniciales.",
            409,
        )
    if not frame.columns.is_unique:
        raise ProcurementSourceError("Columnas publicadas duplicadas.")
    if code_column and frame[code_column].isna().any():
        warnings.append(f"{int(frame[code_column].isna().sum())} filas no tienen código de artículo y no podrán identificarse con fiabilidad.")
    for role in _NUMERIC_ROLES:
        column = mapping.get(role)
        if not column:
            continue
        values = frame[column]
        nonempty = values.notna()
        invalid_numeric = nonempty & pd.to_numeric(values, errors="coerce").isna()
        if invalid_numeric.any():
            raise ProcurementSourceError(
                f"El campo «{_ROLE_LABELS[role]}» contiene {int(invalid_numeric.sum())} valores no numéricos; "
                "corrige o transforma la fuente antes de planificar.",
                422,
            )
    duplicates = int(frame[code_column].astype("string").duplicated(keep=False).sum()) if code_column else 0
    if duplicates:
        warnings.append(
            f"{duplicates} filas comparten código; el motor heredado agrega por artículo. "
            "Confirma que las filas repetidas representan cantidades aditivas (por ejemplo, almacenes distintos)."
        )
        if not request.config.confirmar_granularidad_aditiva:
            warnings.append("Se requiere confirmación explícita de la granularidad antes de calcular.")
    sales_columns = [
        column for column in frame.columns
        if re.fullmatch(r"m\.?\s*(?:0?[1-9]|1[0-2])", _normalize(column).replace(" ", ""))
    ]
    null_sales = sum(int(frame[column].isna().sum()) for column in sales_columns)
    for column in sales_columns:
        invalid_sales = frame[column].notna() & pd.to_numeric(frame[column], errors="coerce").isna()
        if invalid_sales.any():
            raise ProcurementSourceError(
                f"El período «{column}» contiene {int(invalid_sales.sum())} valores no numéricos; "
                "la estimación no continuará con esos valores convertidos implícitamente a cero.",
                422,
            )
    if null_sales:
        warnings.append(
            f"Hay {null_sales} valores históricos vacíos; el cálculo heredado los trata como cero. "
            "Confirma explícitamente esta interpretación solo si los datos faltantes significan ausencia de ventas."
        )
        if not request.config.aceptar_ventas_nulas_como_cero:
            warnings.append("Falta confirmar el tratamiento de los valores nulos de ventas.")
    stock_column = mapping.get("stock")
    null_stock = int(frame[stock_column].isna().sum()) if stock_column else 0
    if null_stock:
        warnings.append(
            f"Hay {null_stock} existencias desconocidas; no deben interpretarse como cero sin confirmación."
        )
        if not request.config.aceptar_stock_nulo_como_cero:
            warnings.append("Falta confirmar el tratamiento de las existencias nulas.")
    if mapping.get("compra") and (mapping.get("transito") or mapping.get("pendiente_despacho")):
        warnings.append(
            "Verifica que órdenes abiertas, tránsito y cantidades comprometidas no representen la misma línea de compra; "
            "Proyectado no deduplica órdenes entre columnas o fuentes."
        )
    if mapping.get("fecha_llegada") and frame[mapping["fecha_llegada"]].notna().any():
        invalid_dates = pd.to_datetime(frame[mapping["fecha_llegada"]], errors="coerce", dayfirst=True).isna() & frame[mapping["fecha_llegada"]].notna()
        if invalid_dates.any():
            warnings.append(f"{int(invalid_dates.sum())} fechas estimadas de llegada no se pudieron interpretar.")
    monthly_columns = [
        column for column in frame.columns
        if re.fullmatch(r"m\.?\s*(?:0?[1-9]|1[0-2])", _normalize(column).replace(" ", ""))
    ]
    supplier_columns = [
        column for column in frame.columns
        if any(token in _normalize(column).split() for token in ("proveedor", "supplier", "vendor"))
    ]
    order_columns = [
        column for column in frame.columns
        if any(token in _normalize(column).split() for token in ("orden", "order", "po"))
        and any(token in _normalize(column).split() for token in ("linea", "line", "id", "numero", "number"))
    ]
    duplicate_order_rows = int(frame.duplicated(order_columns, keep=False).sum()) if order_columns else None
    if duplicate_order_rows:
        warnings.append(
            f"{duplicate_order_rows} filas repiten la clave de orden/línea detectada ({', '.join(order_columns)}); "
            "revisa duplicación entre órdenes, recepciones parciales y tránsito."
        )
    diagnostics = {
        "items_in_source": int(len(frame)),
        "rows_without_item_code": int(frame[code_column].isna().sum()) if code_column else len(frame),
        "duplicate_item_code_rows": duplicates,
        "rows_without_stock": null_stock,
        "rows_without_cost": int(frame[mapping["costo"]].isna().sum()) if mapping.get("costo") else len(frame),
        "rows_without_supplier": int(frame[supplier_columns[0]].isna().sum()) if supplier_columns else None,
        "duplicate_order_line_rows": duplicate_order_rows,
        "rows_without_sales_history": (
            int(frame[monthly_columns].isna().all(axis=1).sum()) if monthly_columns else None
        ),
        "rows_with_zero_sales_history": (
            int(frame[monthly_columns].fillna(0).eq(0).all(axis=1).sum()) if monthly_columns else None
        ),
        "ambiguous_identity_rows": 0,
        "order_overlap_review_required": bool(mapping.get("compra") and (mapping.get("transito") or mapping.get("pendiente_despacho"))),
    }
    status_columns = [
        column for column in frame.columns
        if any(token in _normalize(column).split() for token in ("identidad", "identity", "coincidencia", "match"))
    ]
    if status_columns:
        ambiguous = frame[status_columns[0]].astype("string").str.casefold().isin({"ambiguous", "ambiguo", "pendiente", "review"})
        diagnostics["ambiguous_identity_rows"] = int(ambiguous.sum())
        if ambiguous.any():
            warnings.append(
                f"{int(ambiguous.sum())} filas tienen una identidad MDM ambigua o pendiente; requieren revisión humana y no se fusionarán."
            )
    provenance["planning_diagnostics"] = diagnostics
    from backend.services.procurement_context import integrate
    return integrate(request, owner_id, frame, source_meta, mapping, provenance, warnings)


def source_preview(model_id: str, version: int, source_id: str, owner_id: str,
                   company_id: str | None, expected_snapshot_sha256: str,
                   *, offset: int = 0, limit: int = MAX_PREVIEW_ROWS) -> dict[str, Any]:
    frame, source, provenance = _load_published_source(
        model_id, version, source_id, owner_id, company_id, expected_snapshot_sha256,
    )
    page = frame.iloc[offset:offset + min(limit, MAX_PREVIEW_ROWS)]
    records = json.loads(page.to_json(orient="records", date_format="iso", force_ascii=False))
    return {
        "source": {key: source.get(key) for key in ("source_id", "logical_name", "source_kind", "rows", "columns", "artifact_format")},
        "provenance": provenance,
        "offset": offset,
        "limit": min(limit, MAX_PREVIEW_ROWS),
        "records": records,
    }


def published_source_columns(model_id: str, version: int, source_id: str, owner_id: str,
                              company_id: str | None, expected_snapshot_sha256: str) -> list[str]:
    resolved = _consumable(model_id, version, owner_id, company_id, expected_snapshot_sha256)
    source = _source_metadata(resolved, source_id)
    return [str(column) for column in source.get("columns", [])]