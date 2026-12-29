"""Local, evidence-based semantic candidates; never treats header matches as approvals."""

from __future__ import annotations

import hashlib

import pandas as pd

from backend.services.consolidation.analytics import semantic as business_semantics


MAX_PROFILE_ROWS = 250_000
MAX_PROFILE_COLUMNS = 300
MAX_CANDIDATES = 60
MAX_TEMPORARY_DIMENSIONS = 500
_ISO_4217_CURRENCY_CODES = set("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BOV BRL BSD BTN BWP BYN BZD
CAD CDF CHE CHF CHW CLF CLP CNY COP COU CRC CUC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP
GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW
KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN
NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL
SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD USN UYI UYU UYW UZS VED VES
VND VUV WST XAF XAG XAU XBA XBB XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XTS XUA XXX YER ZAR ZMW ZWG
""".split())

_CONCEPTS = business_semantics.CONCEPTS
_IDENTIFIER_CONCEPTS = {concept for concept in _CONCEPTS if concept.endswith("_id")}
_DATE_CONCEPTS = {"transaction_date", "invoice_date", "purchase_date", "receipt_date", "inventory_date"}
_NUMERIC_CONCEPTS = {
    "sales_net", "sales_gross", "sales_amount_ambiguous", "discount", "returns", "cost_of_sales",
    "unit_cost", "total_cost", "purchase_amount", "purchase_quantity", "sales_quantity",
    "inventory_quantity", "inventory_value", "unit_price",
}
_CONCEPT_LABELS = {
    "product_id": "identificador de producto", "customer_id": "identificador de cliente",
    "seller_id": "identificador de vendedor", "supplier_id": "identificador de proveedor",
    "warehouse_id": "identificador de almacén", "invoice_id": "identificador de factura",
    "sales_net": "ventas netas", "sales_gross": "ventas brutas",
    "sales_amount_ambiguous": "importe de ventas (definición por confirmar)",
    "discount": "descuentos", "returns": "devoluciones", "cost_of_sales": "costo de ventas",
    "unit_cost": "costo unitario", "total_cost": "costo total", "purchase_amount": "importe de compra",
    "purchase_quantity": "cantidad comprada", "sales_quantity": "cantidad vendida",
    "inventory_quantity": "existencias", "inventory_value": "valor de inventario",
    "inventory_date": "fecha de corte de inventario",
    "unit_price": "precio unitario", "currency": "moneda",
    "transaction_date": "fecha de venta", "invoice_date": "fecha de factura", "purchase_date": "fecha de compra",
    "receipt_date": "fecha de recepción", "customer": "cliente", "seller": "vendedor",
    "supplier": "proveedor", "warehouse": "almacén", "brand": "marca", "family": "familia",
    "category": "categoría", "region": "zona o región",
}


def discover_source(frame: pd.DataFrame, source_ref: str) -> dict:
    """Return bounded profiles and semantic hypotheses without serializing source values."""
    if not isinstance(frame, pd.DataFrame):
        raise ValueError("El descubrimiento requiere una fuente tabular.")
    if len(frame) > MAX_PROFILE_ROWS or len(frame.columns) > MAX_PROFILE_COLUMNS:
        return {"source_ref": source_ref, "status": "profile_limit_exceeded", "candidates": []}

    candidates = []
    for column_index, column in enumerate(frame.columns):
        column_name = str(column)[:200]
        matched = business_semantics.matching_concepts(column_name)
        for identifier, label in (("customer_id", "customer"), ("seller_id", "seller"),
                                  ("supplier_id", "supplier"), ("warehouse_id", "warehouse")):
            if identifier in matched and label in matched:
                matched.remove(label)
        series = frame.iloc[:, column_index]
        is_boolean = pd.api.types.is_bool_dtype(series.dtype)
        is_numeric = business_semantics.is_numeric_candidate(column_name, series)
        if not matched and (not is_numeric or is_boolean):
            continue
        missing = int(series.isna().sum())
        non_null = len(series) - missing
        distinct = int(series.nunique(dropna=True))
        unique_ratio = distinct / non_null if non_null else 0.0
        dtype = str(series.dtype)[:40]
        is_temporal = pd.api.types.is_datetime64_any_dtype(series.dtype)
        date_parse_ratio = 0.0
        if not is_temporal and any(concept in _DATE_CONCEPTS for concept in matched) and non_null:
            sample = series.dropna().head(1_000)
            try:
                parsed = pd.to_datetime(sample, errors="coerce", format="mixed", utc=True)
                date_parse_ratio = float(parsed.notna().mean()) if len(parsed) else 0.0
            except (TypeError, ValueError, OverflowError):
                date_parse_ratio = 0.0
            is_temporal = date_parse_ratio >= 0.9
        name_suggests_identifier = any(concept in _IDENTIFIER_CONCEPTS for concept in matched)
        supported = []
        for concept in matched:
            if concept in _IDENTIFIER_CONCEPTS and (unique_ratio >= 0.5 or non_null < 2):
                supported.append(concept)
            elif concept in _DATE_CONCEPTS and is_temporal:
                supported.append(concept)
            elif concept in _NUMERIC_CONCEPTS and is_numeric:
                supported.append(concept)
            elif concept not in _IDENTIFIER_CONCEPTS | _DATE_CONCEPTS | _NUMERIC_CONCEPTS and not is_boolean:
                supported.append(concept)

        role = "identifier" if name_suggests_identifier else (
            "measure" if any(concept in _NUMERIC_CONCEPTS for concept in supported)
            else "temporal" if any(concept in _DATE_CONCEPTS for concept in supported)
            else "dimension"
        )
        evidence = ["header_alias_match", f"dtype:{dtype}", f"distinct_ratio:{unique_ratio:.4f}",
                    f"missing_ratio:{missing / len(series):.4f}" if len(series) else "missing_ratio:0"]
        if date_parse_ratio:
            evidence.append(f"date_parse_ratio_sample:{date_parse_ratio:.4f}")
        if is_numeric and not pd.api.types.is_numeric_dtype(series.dtype):
            evidence.append("numeric_values_parseable_from_object_dtype")
        conflict = len(matched) > 1 or not supported
        confidence = (0.55 + (0.25 if supported else 0) + (0.10 if len(matched) == 1 else 0)
                      if matched else 0.5)
        if name_suggests_identifier and is_numeric:
            evidence.append("numeric_identifier_not_measure")
        if any(concept in {"unit_cost", "unit_price"} for concept in matched) and any(
            concept in {"total_cost", "cost_of_sales", "sales_net", "sales_gross"} for concept in matched
        ):
            conflict = True
            evidence.append("unit_vs_total_ambiguous")
        candidates.append({
            "column": column_name,
            "concept_ids": matched,
            "concept_candidates": ([_CONCEPT_LABELS[concept] for concept in (supported or matched)]
                                    if matched else ["candidato numérico sin significado empresarial confirmado"]),
            "role_candidate": role if matched else "measure_candidate",
            "status": "ambiguous" if conflict or not matched else "candidate",
            "confidence": round(min(confidence, 0.9), 2),
            "profile": {"rows": len(series), "non_null": non_null, "distinct": distinct,
                        "missing_ratio": round(missing / len(series), 4) if len(series) else 0.0,
                        "distinct_ratio": round(unique_ratio, 4)},
            "evidence": evidence,
        })
        if len(candidates) >= MAX_CANDIDATES:
            break
    return {"source_ref": source_ref, "status": "profiled", "candidates": candidates}


def temporary_dimensions(
    frame: pd.DataFrame,
    source_id: str,
    source_name: str,
    revision: int,
    existing_dimensions: list[dict] | None = None,
    *,
    remaining: int = MAX_TEMPORARY_DIMENSIONS,
) -> list[dict]:
    """Build request-scoped dimensions only from scalar, profiled source columns."""
    if (not isinstance(frame, pd.DataFrame) or not frame.columns.is_unique or remaining <= 0
            or len(frame) > MAX_PROFILE_ROWS or len(frame.columns) > MAX_PROFILE_COLUMNS):
        return []
    existing = {(item.get("source_id"), item.get("column")) for item in existing_dimensions or []}
    used_names = {str(item.get("name", "")).casefold() for item in existing_dimensions or []}
    dimensions = []
    for column in frame.columns[:MAX_PROFILE_COLUMNS]:
        column_name = str(column)[:200]
        if not column_name or (source_id, column_name) in existing:
            continue
        series = frame[column]
        non_null = series.dropna()
        if non_null.empty:
            continue
        is_identifier = business_semantics.is_identifier_name(column_name)
        is_boolean = pd.api.types.is_bool_dtype(series.dtype)
        is_temporal = pd.api.types.is_datetime64_any_dtype(series.dtype)
        concepts = business_semantics.matching_concepts(column_name)
        date_like = any(concept in _DATE_CONCEPTS for concept in concepts)
        if not is_identifier and any(concept in _NUMERIC_CONCEPTS for concept in concepts):
            continue
        if (not is_identifier and not is_boolean and not is_temporal
                and pd.api.types.is_numeric_dtype(series.dtype)):
            continue
        if (not is_identifier and not is_boolean and not is_temporal
                and not pd.api.types.is_numeric_dtype(series.dtype)):
            numeric_sample = pd.to_numeric(non_null.head(1_000), errors="coerce")
            if len(numeric_sample) and float(numeric_sample.notna().mean()) >= 0.9:
                continue
        date_parse_ratio = 0.0
        if date_like and not is_temporal:
            try:
                parsed = pd.to_datetime(non_null.head(1_000), errors="coerce", format="mixed", utc=True)
                date_parse_ratio = float(parsed.notna().mean()) if len(parsed) else 0.0
            except (TypeError, ValueError, OverflowError):
                date_parse_ratio = 0.0
        try:
            distinct = int(non_null.nunique(dropna=True))
        except (TypeError, ValueError):
            continue
        if not 1 <= distinct <= 10_000:
            continue
        if not all(pd.api.types.is_scalar(value) for value in non_null.head(1_000)):
            continue

        if is_boolean:
            data_type = "boolean"
        elif is_temporal:
            data_type = "datetime"
        elif date_like:
            data_type = "date" if date_parse_ratio >= 0.9 else "string"
        elif pd.api.types.is_integer_dtype(series.dtype):
            data_type = "integer"
        elif pd.api.types.is_numeric_dtype(series.dtype):
            data_type = "number"
        else:
            data_type = "string"

        name = column_name[:120]
        if name.casefold() in used_names:
            suffix = f" ({source_name[:60]})"
            name = f"{column_name[:120 - len(suffix)]}{suffix}"
        if name.casefold() in used_names:
            continue
        digest = hashlib.sha256(f"{revision}:{source_id}:{column_name}".encode("utf-8")).hexdigest()[:24]
        dimensions.append({
            "dimension_id": f"arex_tmp_dim_{digest}",
            "name": name,
            "source_id": source_id,
            "column": column_name,
            "key_column": column_name,
            "description": "Dimensión temporal validada localmente para esta solicitud; no se guarda en el catálogo.",
            "data_type": data_type,
            "unit": "",
            "temporary": True,
            "validation_status": "validated",
            "project_revision": revision,
            "profile_evidence": {
                "rows": int(len(series)),
                "non_null": int(len(non_null)),
                "distinct": distinct,
                "missing_ratio": round(float(series.isna().mean()), 4) if len(series) else 0.0,
                **({"date_parse_ratio_sample": round(date_parse_ratio, 4)} if date_parse_ratio else {}),
            },
            "restrictions": [
                "La columna debe seguir presente en la revisión indicada.",
                "Las consultas entre fuentes requieren una ruta de relaciones confirmada por el motor.",
            ],
        })
        used_names.add(name.casefold())
        if len(dimensions) >= remaining:
            break
    return dimensions


def verified_currency(frame: pd.DataFrame) -> dict | None:
    """Infer a currency only from one complete, single-valued explicit currency column."""
    if not isinstance(frame, pd.DataFrame) or len(frame) > MAX_PROFILE_ROWS:
        return None
    candidates = [
        str(column) for column in frame.columns
        if "currency" in business_semantics.matching_concepts(str(column))
    ]
    if len(candidates) != 1:
        return None
    column = candidates[0]
    values = frame[column]
    if values.empty or values.isna().any():
        return None
    normalized = values.astype("string").str.strip().str.upper()
    codes = normalized.dropna().unique().tolist()
    if len(codes) != 1 or codes[0] not in _ISO_4217_CURRENCY_CODES:
        return None
    return {
        "currency": codes[0],
        "column": column,
        "rows": int(len(values)),
        "distinct": 1,
        "complete": True,
    }