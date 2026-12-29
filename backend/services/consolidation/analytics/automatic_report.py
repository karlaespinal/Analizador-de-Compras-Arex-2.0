"""Borrador automático, local y efímero basado en capacidades analíticas validadas."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

import pandas as pd

from backend.schemas.consolidation_analytics import AnalyticsQueryRequest
from backend.services.arex_agent import semantic_discovery
from backend.services.consolidation.relationships import validate_key_relationship
from . import engine
from .catalog import catalogue_payload, validate_catalog
from .indicators import compile_indicator, list_indicators
from .semantic import matching_concepts


MAX_SOURCE_ROWS = 250_000
MAX_TOTAL_SOURCE_ROWS = 1_000_000
MAX_ANALYZED_SOURCES = 12
MAX_REPORT_WIDGETS = 36
MAX_AUTO_TEMPLATE_MEASURES_PER_SOURCE = 10
MAX_DIMENSION_CARDINALITY = 20
MAX_DIMENSIONS_PER_SOURCE = 2
MAX_QUALITY_SIGNALS = 30

_DIRECT_METRICS = {
    "sales_net": {
        "name": "Total de ventas netas", "category": "Ventas", "unit": "currency",
        "description": "Suma de una columna identificada explícitamente como ventas netas.",
        "indicator_id": "sales.net", "priority": 0,
    },
    "sales_gross": {
        "name": "Total de ventas brutas", "category": "Ventas", "unit": "currency",
        "description": "Suma de una columna identificada explícitamente como ventas brutas.",
        "indicator_id": "sales.gross", "priority": 1,
    },
    "cost_of_sales": {
        "name": "Total de costo de ventas", "category": "Finanzas", "unit": "currency",
        "description": "Suma de una columna identificada explícitamente como costo de ventas.",
        "indicator_id": "finance.cogs", "priority": 2,
    },
    "discount": {
        "name": "Descuentos reportados", "category": "Ventas", "unit": "currency",
        "description": "Suma del importe de descuentos reportados, conservando el signo de origen.",
        "indicator_id": "sales.discount", "priority": 3,
    },
    "returns": {
        "name": "Devoluciones reportadas", "category": "Ventas", "unit": "currency",
        "description": "Suma del importe de devoluciones reportadas, conservando el signo de origen.",
        "indicator_id": "sales.returns", "priority": 4,
    },
    "purchase_amount": {
        "name": "Total de compras", "category": "Compras", "unit": "currency",
        "description": "Suma de una columna identificada explícitamente como importe de compra.",
        "indicator_id": "purchases.total", "priority": 5,
    },
    "sales_quantity": {
        "name": "Unidades vendidas", "category": "Ventas", "unit": "units",
        "description": "Suma de una columna identificada explícitamente como cantidad vendida.",
        "indicator_id": "sales.units", "priority": 6,
    },
    "purchase_quantity": {
        "name": "Unidades compradas", "category": "Compras", "unit": "units",
        "description": "Suma de una columna identificada explícitamente como cantidad comprada.",
        "indicator_id": "purchases.units", "priority": 7,
    },
    "inventory_value": {
        "name": "Valor del inventario", "category": "Inventario", "unit": "currency",
        "description": "Suma de un importe explícito de inventario valorizado; no infiere la moneda.",
        "indicator_id": "inventory.valued", "priority": 8,
    },
}

_NON_ADDITIVE_OR_AMBIGUOUS = {
    "sales_amount_ambiguous": "El campo de ventas no especifica si representa importe bruto o neto.",
    "unit_cost": "Un costo unitario no se suma; requiere cantidad compatible y regla de valoración.",
    "unit_price": "Un precio unitario no se suma; requiere una cantidad y una definición ponderada.",
    "total_cost": "El concepto de costo total no identifica si corresponde a costo de venta o adquisición.",
    "inventory_quantity": "El saldo puede ser una instantánea; se necesita una fecha de corte y política semiaditiva.",
}
_SPECIFIC_MEASURE_CONCEPTS = set(_DIRECT_METRICS) | {
    "unit_cost", "unit_price", "total_cost", "inventory_quantity",
}

_DIMENSION_PRIORITY = (
    "family", "brand", "category", "seller_id", "seller", "customer_id", "customer",
    "region", "warehouse_id", "warehouse", "product_id", "supplier_id", "supplier",
)


def _stable_id(kind: str, revision: int, source_id: str, value: str) -> str:
    digest = hashlib.sha256(f"{revision}:{source_id}:{value}".encode("utf-8")).hexdigest()[:24]
    return f"arex_auto_{kind}_{digest}"


def inventory_snapshot_status(frame: pd.DataFrame) -> tuple[bool, str]:
    """Allow an inventory balance total only when one complete cut is evidenced."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return False, "El saldo de inventario no tiene registros para validar una fecha de corte."
    date_columns = [
        str(column) for column in frame.columns
        if "inventory_date" in matching_concepts(str(column))
    ]
    if not date_columns:
        return False, "No se identificó una fecha de corte de inventario; no se suman saldos sin contexto temporal."
    if len(date_columns) != 1:
        return False, "Hay varias columnas candidatas a fecha de corte; se requiere aclarar cuál define el snapshot."
    values = frame[date_columns[0]]
    if values.isna().any():
        return False, "La fecha de corte de inventario tiene valores ausentes; el saldo queda bloqueado."
    try:
        parsed = pd.to_datetime(values, errors="coerce", format="mixed", utc=True)
    except (TypeError, ValueError, OverflowError):
        return False, "No se pudo validar la fecha de corte de inventario."
    if parsed.isna().any():
        return False, "La fecha de corte de inventario contiene valores inválidos; el saldo queda bloqueado."
    if int(parsed.nunique(dropna=True)) != 1:
        return False, (
            "La fuente contiene múltiples snapshots de inventario; este recorrido no permite elegir una fecha de corte. "
            "Reduce la fuente a un solo corte o configura la política semiaditiva antes de ejecutar el KPI."
        )
    return True, "Se validó un único corte de inventario completo; el saldo solo se agrega dentro de esa fecha."


def _unique_name(base: str, used: set[str], source_name: str) -> str:
    candidate = f"{base} · {source_name}"[:120]
    if candidate.casefold() not in used:
        used.add(candidate.casefold())
        return candidate
    suffix = 2
    while True:
        value = f"{candidate[:112]} ({suffix})"
        if value.casefold() not in used:
            used.add(value.casefold())
            return value
        suffix += 1


def _measure_for_concept(catalog: dict, source_id: str, concept: str) -> dict | None:
    matches = []
    for measure in catalog.get("measures", []):
        if measure.get("source_id") != source_id or measure.get("active") is not True:
            continue
        description = " ".join(str(measure.get(key, "")) for key in ("name", "description", "category"))
        if concept in matching_concepts(description):
            matches.append(measure)
    return matches[0] if len(matches) == 1 else None


def _new_measure(
    *, source_id: str, source_name: str, revision: int, column: str, concept: str,
    specification: dict, currency: str,
) -> dict:
    identifier = _stable_id("measure", revision, source_id, f"{concept}:{column}")
    name = f"{specification['name']} · {source_name}"[:120]
    measure_currency = currency if specification["unit"] == "currency" else ""
    measure_unit = specification["unit"]
    if specification["unit"] == "currency" and not measure_currency:
        measure_unit = "importe · moneda por verificar"
    return {
        "measure_id": identifier,
        "name": name,
        "description": specification["description"],
        "category": specification["category"],
        "expression": f"SUM(COL({json.dumps(column, ensure_ascii=False)}))",
        "source_id": source_id,
        "result_type": "number",
        "aggregation_type": "additive",
        "unit": measure_unit,
        "currency": measure_currency,
        "format": "currency" if measure_currency else "number",
        "decimals": 2,
        "null_policy": "ignore",
        "active": True,
        "semi_additive": None,
        "system_template_id": None,
        "system_template_version": None,
        "template_inputs": {},
        "formula_documentation": f"SUM(COL({json.dumps(column, ensure_ascii=False)})); definición candidata por encabezado y perfil local.",
        "template_limitations": ["Medida efímera del borrador automático; no está aprobada ni certificada."],
        "temporary": True,
        "validation_status": "validated",
        "certification_status": "not_certified",
        "source_column": column,
        "concept_id": concept,
    }


def _compile_available_template_measures(
    catalog: dict, source_id: str, source_name: str, revision: int, used_names: set[str],
    blocked_template_ids: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Compila plantillas solo cuando cada entrada tiene un mapeo único en el mismo hecho."""
    measures_by_id = {
        str(item.get("measure_id")): item for item in catalog.get("measures", [])
        if item.get("active") is True
    }
    existing_template_ids = {
        (str(item.get("source_id", "")), str(item.get("system_template_id", "")))
        for item in catalog.get("measures", []) if item.get("system_template_id")
    }
    generated = []
    excluded = []
    blocked_template_ids = blocked_template_ids or set()
    for template in list_indicators(catalog):
        template_id = str(template.get("id", ""))
        if ((source_id, template_id) in existing_template_ids
                or template_id in blocked_template_ids
                or template_id in {item["indicator_id"] for item in _DIRECT_METRICS.values()}):
            continue
        mappings = {}
        for field in template.get("fields", []):
            if not field.get("required"):
                continue
            local_matches = {
                identifier for identifier in template.get("suggested_measure_ids", {}).get(field["id"], [])
                if identifier in measures_by_id and measures_by_id[identifier].get("source_id") == source_id
            }
            if len(local_matches) != 1:
                mappings = {}
                break
            mappings[str(field["id"])] = next(iter(local_matches))
        if (not mappings or len(mappings) != sum(bool(field.get("required")) for field in template.get("fields", []))
                or len(set(mappings.values())) != len(mappings)):
            continue
        if len(generated) >= MAX_AUTO_TEMPLATE_MEASURES_PER_SOURCE:
            break
        identifier = _stable_id("measure", revision, source_id, f"template:{template_id}")
        try:
            measure = compile_indicator(
                template_id, mappings, catalog, measure_id=identifier,
                name=_unique_name(str(template.get("name", "Indicador")), used_names, source_name),
            )
        except (KeyError, TypeError, ValueError) as exc:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": template_id,
                "reason": "La plantilla tiene entradas compatibles, pero sus unidades, moneda o dependencias no permiten compilarla.",
            })
            continue
        if measure.get("source_id") != source_id:
            continue
        measure["temporary"] = True
        measure["validation_status"] = "validated"
        measure["certification_status"] = "not_certified"
        measure["template_limitations"] = [
            *measure.get("template_limitations", []),
            "Borrador automático efímero; el mapeo no modifica ni aprueba el catálogo persistente.",
        ][:20]
        catalog.setdefault("measures", []).append(measure)
        generated.append(measure)
        existing_template_ids.add((source_id, template_id))
    return generated, excluded


def _dimension_priority(dimension: dict) -> tuple[int, str]:
    concepts = matching_concepts(dimension.get("column", ""))
    positions = [index for index, concept in enumerate(_DIMENSION_PRIORITY) if concept in concepts]
    if not positions:
        positions = [len(_DIMENSION_PRIORITY)]
    return min(positions), str(dimension.get("name", "")).casefold()


def _has_relationship_path(start_id: str, target_id: str, relationships: list[dict]) -> bool:
    if start_id == target_id:
        return True
    neighbors: dict[str, set[str]] = {}
    for relation in relationships:
        left, right = relation.get("source_id"), relation.get("target_id")
        neighbors.setdefault(left, set()).add(right)
        neighbors.setdefault(right, set()).add(left)
    pending = [start_id]
    seen = {start_id}
    while pending:
        current = pending.pop()
        for neighbor in neighbors.get(current, set()):
            if neighbor == target_id:
                return True
            if neighbor not in seen:
                seen.add(neighbor)
                pending.append(neighbor)
    return False


def _validated_confirmed_relationships(
    relationships: list[dict], source_frames: dict[str, pd.DataFrame], source_by_id: dict[str, dict],
) -> tuple[list[dict], list[dict]]:
    usable = []
    excluded = []
    for relation in relationships:
        if relation.get("status") != "confirmed":
            continue
        source_id = str(relation.get("source_id", ""))
        target_id = str(relation.get("target_id", ""))
        source_name = str(source_by_id.get(source_id, {}).get("logical_name", "Fuente"))
        target_name = str(source_by_id.get(target_id, {}).get("logical_name", "Fuente"))
        reason = None
        cardinality = relation.get("cardinality")
        direction = relation.get("filter_direction", "single")
        if relation.get("validation_state") != "full":
            reason = "La relación no cuenta con validación completa sobre las filas actuales."
        elif cardinality not in {"1:1", "1:N", "N:1"}:
            reason = "La relación no tiene una cardinalidad compatible con el análisis automático."
        elif direction == "none" or (direction == "both" and cardinality != "1:1"):
            reason = "La dirección declarada no permite una propagación analítica segura."
        elif source_id not in source_frames or target_id not in source_frames:
            reason = "No se pudieron perfilar ambas fuentes dentro de los límites de esta ejecución."
        else:
            try:
                if cardinality == "1:N":
                    # Evalúa la cobertura desde el lado de muchos (hecho), no desde la dimensión.
                    result = validate_key_relationship(
                        source_frames[target_id], relation.get("target_columns", []),
                        source_frames[source_id], relation.get("source_columns", []),
                        expected_cardinality="N:1",
                    )
                else:
                    result = validate_key_relationship(
                        source_frames[source_id], relation.get("source_columns", []),
                        source_frames[target_id], relation.get("target_columns", []),
                        expected_cardinality=cardinality,
                    )
                if not result["valid"] or result["risk_of_multiplication"]:
                    reason = "La cardinalidad o las claves actuales no superan la validación independiente."
                elif result["source_nulls"] or result["target_nulls"]:
                    reason = "La relación contiene claves nulas; se omite para no ocultar registros en los grupos."
                elif result["unmatched_records"]:
                    reason = "Hay registros del lado de hechos sin correspondencia; se omite para no perder importes agrupados."
            except (KeyError, TypeError, ValueError):
                reason = "Las claves declaradas ya no son compatibles con las fuentes actuales."
        if reason:
            excluded.append({
                "source_id": source_id, "source_name": source_name,
                "target_source_id": target_id, "target_source_name": target_name,
                "relationship_id": str(relation.get("relationship_id", "")),
                "indicator_id": "relationship.validation", "reason": reason,
            })
        else:
            usable.append(relation)
    return usable, excluded


def _normalized_candidate(candidate: dict) -> dict:
    """Discard only the generic sales alias shadowed by a more specific field concept."""
    concepts = list(candidate.get("concept_ids", []))
    if "sales_amount_ambiguous" in concepts and any(
        concept in _SPECIFIC_MEASURE_CONCEPTS for concept in concepts
    ):
        concepts = [concept for concept in concepts if concept != "sales_amount_ambiguous"]
    normalized = {**candidate, "concept_ids": concepts}
    if (candidate.get("status") == "ambiguous" and len(concepts) == 1
            and candidate.get("role_candidate") == "measure"
            and "unit_vs_total_ambiguous" not in candidate.get("evidence", [])):
        normalized["status"] = "candidate"
        normalized["confidence"] = max(float(candidate.get("confidence", 0)), 0.9)
    return normalized


def _request(measure_ids: list[str], dimension: dict | None, visualization: str, sort_measure: str | None = None) -> dict:
    dimension_ids = [dimension["dimension_id"]] if dimension else []
    payload = {
        "fact_source_id": None,
        "dimension_ids": dimension_ids,
        "measure_ids": measure_ids,
        "filters": [],
        "time_context": None,
        "rolling_window": None,
        "sort_by": ([{"field": sort_measure, "direction": "desc"}] if sort_measure and dimension else []),
        "matrix": None,
        "visualization": {
            "type": visualization,
            "dimension_id": dimension["dimension_id"] if dimension else None,
            "measure_id": measure_ids[0],
            "trend_direction": "neutral",
        },
        "include_subtotals": False,
        "share_scope": None,
        "share_measure_id": None,
        "drill_context": None,
        "offset": 0,
        "limit": MAX_DIMENSION_CARDINALITY,
    }
    return AnalyticsQueryRequest.model_validate(payload).model_dump(mode="json")


def generate_automatic_report(
    *, catalog: dict, sources: list[dict], relationships: list[dict],
    source_loader: Callable[[str], pd.DataFrame], owner_id: str, company_id: str | None,
    project_id: str, revision: int,
) -> dict[str, Any]:
    """Detecta indicadores inequívocos y consulta dimensiones locales o relacionadas ya validadas."""
    working_catalog = catalogue_payload(catalog, sources)
    discovered: list[dict] = []
    excluded: list[dict] = []
    quality_signals: list[dict] = []
    source_frames: dict[str, pd.DataFrame] = {}
    source_plans: dict[str, dict] = {}
    total_rows_scanned = 0
    used_dimension_names = {str(item.get("name", "")).casefold() for item in working_catalog.get("dimensions", [])}
    used_dimension_names.update(str(item.get("name", "")).casefold() for item in working_catalog.get("measures", []))
    analyzed_source_ids: set[str] = set()

    def cached_source_loader(source_id: str) -> pd.DataFrame:
        if source_id not in source_frames:
            source_frames[source_id] = source_loader(source_id)
        return source_frames[source_id]

    for source in sources:
        source_id = str(source.get("source_id", ""))
        source_name = str(source.get("logical_name", "Fuente"))[:120]
        row_count = int(source.get("rows", 0) or 0)
        if not source_id:
            continue
        if row_count > MAX_SOURCE_ROWS or total_rows_scanned + row_count > MAX_TOTAL_SOURCE_ROWS:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "source.profile",
                "reason": "La fuente excede el límite de filas del informe automático; usa el perfilado y consultas manuales acotadas.",
            })
            continue
        if len(analyzed_source_ids) >= MAX_ANALYZED_SOURCES:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "source.profile",
                "reason": f"El borrador analiza como máximo {MAX_ANALYZED_SOURCES} fuentes por ejecución.",
            })
            continue

        try:
            frame = cached_source_loader(source_id)
        except Exception:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "source.profile",
                "reason": "No se pudo leer la fuente autorizada en la revisión actual.",
            })
            continue
        if not isinstance(frame, pd.DataFrame) or not frame.columns.is_unique or len(frame) > MAX_SOURCE_ROWS:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "source.profile",
                "reason": "La estructura excede los límites o no es válida para un análisis automático seguro.",
            })
            continue
        if total_rows_scanned + len(frame) > MAX_TOTAL_SOURCE_ROWS:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "source.profile",
                "reason": "El conjunto de fuentes supera el límite total de filas del informe automático.",
            })
            continue

        total_rows_scanned += len(frame)
        analyzed_source_ids.add(source_id)
        source_candidates = semantic_discovery.discover_source(frame, source_name)
        candidates_by_concept: dict[str, list[dict]] = {}
        inventory_snapshot_safe, inventory_snapshot_reason = inventory_snapshot_status(frame)
        for raw_candidate in source_candidates.get("candidates", []):
            candidate = _normalized_candidate(raw_candidate)
            for concept in candidate.get("concept_ids", []):
                candidates_by_concept.setdefault(concept, []).append(candidate)
                if concept in _NON_ADDITIVE_OR_AMBIGUOUS:
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "column": candidate["column"],
                        "indicator_id": concept,
                        "reason": _NON_ADDITIVE_OR_AMBIGUOUS[concept],
                    })

        profile = source_candidates.get("candidates", [])
        for item in profile:
            evidence = item.get("profile", {})
            row_total = max(int(evidence.get("rows", 0)), 1)
            missing = row_total - int(evidence.get("non_null", 0))
            missing_ratio = missing / row_total
            if missing and missing_ratio >= 0.1 and len(quality_signals) < MAX_QUALITY_SIGNALS:
                quality_signals.append({
                    "type": "missing_values", "source_name": source_name, "column": item["column"],
                    "count": missing, "percentage": round(missing_ratio * 100, 2),
                    "interpretation": "Señal de calidad; AREX no imputa valores ni atribuye causas.",
                })

        currency_metadata = semantic_discovery.verified_currency(frame)
        currency = str(currency_metadata.get("currency", "")) if currency_metadata else ""
        measure_names = {str(item.get("name", "")).casefold() for item in working_catalog.get("measures", [])}
        source_measures: dict[str, dict] = {}
        source_columns: dict[str, str] = {}
        for concept, specification in sorted(_DIRECT_METRICS.items(), key=lambda item: item[1]["priority"]):
            candidates = candidates_by_concept.get(concept, [])
            if not candidates:
                continue
            if concept == "inventory_value" and not inventory_snapshot_safe:
                for candidate in candidates:
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "column": candidate["column"],
                        "indicator_id": specification["indicator_id"],
                        "reason": inventory_snapshot_reason,
                    })
                continue
            usable = [
                item for item in candidates
                if item.get("status") == "candidate" and item.get("role_candidate") == "measure"
                and float(item.get("confidence", 0)) >= 0.9
            ]
            if len(candidates) != 1 or len(usable) != 1:
                for candidate in candidates:
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "column": candidate["column"],
                        "indicator_id": specification["indicator_id"],
                        "reason": "El concepto o la columna es ambiguo; se necesita revisar la semántica antes de agregar.",
                    })
                continue

            candidate = usable[0]
            existing_measure = _measure_for_concept(working_catalog, source_id, concept)
            if existing_measure:
                measure = existing_measure
            else:
                measure = _new_measure(
                    source_id=source_id, source_name=source_name, revision=revision,
                    column=candidate["column"], concept=concept, specification=specification, currency=currency,
                )
                if measure["name"].casefold() in measure_names:
                    measure["name"] = _unique_name(specification["name"], measure_names, source_name)
                else:
                    measure_names.add(measure["name"].casefold())
                working_catalog["measures"].append(measure)
            source_measures[concept] = measure
            source_columns[concept] = candidate["column"]
            discovered.append({
                "source_id": source_id, "source_name": source_name,
                "indicator_id": specification["indicator_id"], "name": measure["name"],
                "column": candidate["column"], "status": "candidate",
                "evidence": ["encabezado semántico reconocido", "perfil numérico parseable; los nulos no se imputan"],
            })

        profit_measure = None
        margin_measure = None
        sales_measure = source_measures.get("sales_net")
        cost_measure = source_measures.get("cost_of_sales")
        if sales_measure and cost_measure:
            sales_values = pd.to_numeric(frame[source_columns["sales_net"]], errors="coerce")
            cost_values = pd.to_numeric(frame[source_columns["cost_of_sales"]], errors="coerce")
            if not currency:
                for indicator_id, name in (("finance.gross_margin", "Beneficio bruto"),
                                           ("finance.gross_margin_pct", "Margen bruto porcentual")):
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "indicator_id": indicator_id,
                        "reason": f"No se puede combinar ventas y costos: la moneda no está verificada por una columna explícita completa y homogénea ({name}).",
                    })
            elif sales_values.isna().any() or cost_values.isna().any():
                for indicator_id, name in (("finance.gross_margin", "Beneficio bruto"),
                                           ("finance.gross_margin_pct", "Margen bruto porcentual")):
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "indicator_id": indicator_id,
                        "reason": f"No se combinan ventas y costos porque uno de los componentes tiene valores ausentes o no numéricos; no se sustituyen por cero ({name}).",
                    })
            elif (cost_values < 0).any():
                for indicator_id, name in (("finance.gross_margin", "Beneficio bruto"),
                                           ("finance.gross_margin_pct", "Margen bruto porcentual")):
                    excluded.append({
                        "source_id": source_id, "source_name": source_name, "indicator_id": indicator_id,
                        "reason": f"El costo contiene importes negativos; se requiere confirmar la convención de signos antes de calcular beneficio o margen ({name}).",
                    })
            else:
                mappings = {"sales": sales_measure["measure_id"], "cogs": cost_measure["measure_id"]}
                profit_measure = compile_indicator(
                    "finance.gross_margin", mappings, working_catalog,
                    measure_id=_stable_id("measure", revision, source_id, "finance.gross_margin"),
                    name="Beneficio bruto preliminar", currency=currency,
                )
                profit_measure["temporary"] = True
                profit_measure["validation_status"] = "validated"
                profit_measure["certification_status"] = "not_certified"
                profit_measure["name"] = _unique_name(profit_measure["name"], measure_names, source_name)
                working_catalog["measures"].append(profit_measure)
                margin_measure = compile_indicator(
                    "finance.gross_margin_pct", mappings, working_catalog,
                    measure_id=_stable_id("measure", revision, source_id, "finance.gross_margin_pct"),
                    name="Margen bruto preliminar", currency=currency,
                )
                margin_measure["temporary"] = True
                margin_measure["validation_status"] = "validated"
                margin_measure["certification_status"] = "not_certified"
                margin_measure["name"] = _unique_name(margin_measure["name"], measure_names, source_name)
                working_catalog["measures"].append(margin_measure)
                for identifier, item in (("finance.gross_margin", profit_measure),
                                         ("finance.gross_margin_pct", margin_measure)):
                    discovered.append({
                        "source_id": source_id, "source_name": source_name, "indicator_id": identifier,
                        "name": item["name"], "status": "candidate",
                        "evidence": ["componentes explícitos en la misma fuente", f"moneda ISO verificada: {currency}"],
                    })

        configured_template_measures = [
            item for item in working_catalog.get("measures", [])
            if item.get("source_id") == source_id and item.get("active") is True
            and item.get("system_template_id")
            and not (item.get("system_template_id") == "inventory.valued" and not inventory_snapshot_safe)
        ]
        blocked_templates = set()
        if not currency:
            blocked_templates.update({"finance.gross_margin", "finance.gross_margin_pct"})
        if not inventory_snapshot_safe:
            blocked_templates.add("inventory.valued")
        generated_template_measures, template_exclusions = _compile_available_template_measures(
            working_catalog, source_id, source_name, revision, measure_names,
            blocked_template_ids=blocked_templates,
        )
        excluded.extend(template_exclusions)
        template_measures = list({
            item["measure_id"]: item for item in [*configured_template_measures, *generated_template_measures]
        }.values())
        for item in generated_template_measures:
            discovered.append({
                "source_id": source_id, "source_name": source_name,
                "indicator_id": item["system_template_id"], "name": item["name"],
                "status": "temporary_candidate",
                "evidence": ["mapeo único de medidas activas", "entradas de una misma fuente de hechos", "fórmula de plantilla validada"],
            })

        if source_measures and not currency:
            for measure in source_measures.values():
                measure["template_limitations"] = [
                    "Moneda no verificada; el resultado es un importe numérico, no un KPI monetario certificado.",
                    "Medida efímera del borrador automático; no está aprobada ni certificada.",
                ]

        existing_source_dimensions = [
            item for item in working_catalog.get("dimensions", []) if item.get("source_id") == source_id
        ]
        dimensions = list(existing_source_dimensions)
        temp_dimensions = semantic_discovery.temporary_dimensions(
            frame, source_id, source_name, revision, working_catalog.get("dimensions", []), remaining=40,
        )
        for dimension in temp_dimensions:
            distinct = int(dimension.get("profile_evidence", {}).get("distinct", 0))
            if not 2 <= distinct <= MAX_DIMENSION_CARDINALITY:
                continue
            if dimension["name"].casefold() in used_dimension_names:
                dimension["name"] = _unique_name(dimension["name"], used_dimension_names, source_name)
            else:
                used_dimension_names.add(dimension["name"].casefold())
            dimension["description"] = "Dimensión temporal perfilada; se usa con medidas locales o mediante una ruta confirmada y revalidada."
            dimensions.append(dimension)
            working_catalog["dimensions"].append(dimension)
        for dimension in existing_source_dimensions:
            try:
                distinct = int(frame[dimension["column"]].nunique(dropna=True))
            except (KeyError, TypeError, ValueError):
                distinct = 0
            if not 2 <= distinct <= MAX_DIMENSION_CARDINALITY:
                dimensions.remove(dimension)
        source_plans[source_id] = {
            "dimensions": sorted(dimensions, key=_dimension_priority),
            "measures": source_measures,
            "profit": profit_measure,
            "margin": margin_measure,
            "template_measures": template_measures,
            "generated_template_measures": generated_template_measures,
        }

    source_by_id = {str(item.get("source_id", "")): item for item in sources}
    safe_relationships, relationship_exclusions = _validated_confirmed_relationships(
        relationships, source_frames, source_by_id,
    )
    excluded.extend(relationship_exclusions)
    measure_source_ids = {
        source_id for source_id, plan in source_plans.items()
        if plan.get("measures") or plan.get("template_measures")
    }
    for table in working_catalog.get("tables", []):
        if table.get("classification") == "unclassified" and table.get("source_id") in measure_source_ids:
            table["classification"] = "fact"

    validated_catalog = validate_catalog(working_catalog, sources)
    validated_catalog["dimensions"] = [
        {**item, "temporary": (item["dimension_id"].startswith("arex_tmp_dim_")),
         "validation_status": "validated" if item["dimension_id"].startswith("arex_tmp_dim_") else "catalog"}
        for item in validated_catalog["dimensions"]
    ]
    validated_catalog["measures"] = [
        {**item, "temporary": item["measure_id"].startswith("arex_auto_measure_"),
         "validation_status": "validated" if item["measure_id"].startswith("arex_auto_measure_") else "catalog",
         "certification_status": "not_certified" if item["measure_id"].startswith("arex_auto_measure_") else item.get("governance", {}).get("certification_status", "not_certified")}
        for item in validated_catalog["measures"]
    ]
    measures_by_id = {item["measure_id"]: item for item in validated_catalog["measures"]}
    dimensions_by_id = {item["dimension_id"]: item for item in validated_catalog["dimensions"]}

    widgets: list[dict] = []
    patterns: list[dict] = []
    for source in sources:
        source_id = str(source.get("source_id", ""))
        source_name = str(source.get("logical_name", "Fuente"))[:120]
        source_plan = source_plans.get(source_id, {})
        measure_map = source_plan.get("measures", {})
        if not measure_map and not source_plan.get("template_measures"):
            continue
        if len(widgets) >= MAX_REPORT_WIDGETS:
            break
        source_measure_ids = [measure_map[key]["measure_id"] for key in sorted(
            measure_map, key=lambda concept: _DIRECT_METRICS[concept]["priority"],
        )]
        profit = source_plan.get("profit")
        margin = source_plan.get("margin")
        if profit:
            source_measure_ids.extend([profit["measure_id"], margin["measure_id"]])
        source_measure_ids.extend(
            item["measure_id"] for item in source_plan.get("template_measures", [])
        )
        source_measure_ids = list(dict.fromkeys(source_measure_ids))[:20]
        source_measures = [measures_by_id[identifier] for identifier in source_measure_ids]
        kpi_query = _request(source_measure_ids, None, "kpi")
        try:
            with engine.query_slot():
                result = engine.run_query(
                    catalog=validated_catalog, relationships=safe_relationships, sources=sources,
                    request=kpi_query, source_loader=cached_source_loader, owner_id=owner_id,
                    company_id=company_id, project_id=project_id, revision=revision, use_cache=False,
                )
        except engine.AnalyticsQueryError as exc:
            excluded.append({
                "source_id": source_id, "source_name": source_name, "indicator_id": "analytics.query",
                "reason": f"El motor rechazó la consulta automática sin ejecutar una operación no validada: {exc.detail}",
            })
            continue
        widgets.append({
            "widget_id": _stable_id("widget", revision, source_id, "kpi"),
            "kind": "kpi", "title": f"Indicadores detectados · {source_name}",
            "source_id": source_id, "source_name": source_name, "query": kpi_query,
            "measure_ids": source_measure_ids, "result": result,
            "indicator_ids": list(dict.fromkeys([
                *(_DIRECT_METRICS[concept]["indicator_id"] for concept in measure_map),
                *( ["finance.gross_margin", "finance.gross_margin_pct"] if profit else [] ),
                *(item["system_template_id"] for item in source_plan.get("template_measures", [])),
            ])),
            "generated_indicator_ids": [
                item["system_template_id"] for item in source_plan.get("generated_template_measures", [])
                if item["measure_id"] in source_measure_ids
            ],
            "status": "calculated_not_certified", "certification_status": "not_certified",
            "warnings": ["Borrador calculado por el motor analítico; no está guardado, aprobado ni certificado."],
        })

        chart_measure_ids = []
        if "sales_net" in measure_map:
            chart_measure_ids.append(measure_map["sales_net"]["measure_id"])
            if profit and "cost_of_sales" in measure_map:
                chart_measure_ids.extend([
                    measure_map["cost_of_sales"]["measure_id"], profit["measure_id"],
                ])
        elif measure_map:
            primary_concept = min(measure_map, key=lambda concept: _DIRECT_METRICS[concept]["priority"])
            chart_measure_ids = [measure_map[primary_concept]["measure_id"]]
        chart_measure_ids = list(dict.fromkeys(chart_measure_ids))
        primary_name = measures_by_id[chart_measure_ids[0]]["name"] if chart_measure_ids else None

        dimension_candidates = []
        for dimension_source_id, dimension_plan in source_plans.items():
            if dimension_source_id != source_id and (
                dimension_source_id in measure_source_ids
                or not _has_relationship_path(source_id, dimension_source_id, safe_relationships)
            ):
                continue
            dimension_candidates.extend(dimension_plan.get("dimensions", []))
        dimension_candidates.sort(key=lambda item: (
            item.get("source_id") != source_id, *_dimension_priority(item),
        ))
        for dimension in dimension_candidates[:MAX_DIMENSIONS_PER_SOURCE]:
            if len(widgets) >= MAX_REPORT_WIDGETS or not chart_measure_ids:
                break
            valid_dimension = dimensions_by_id.get(dimension["dimension_id"])
            if not valid_dimension:
                continue
            chart_query = _request(chart_measure_ids, valid_dimension, "grouped_bar", primary_name)
            try:
                query_plan = engine.build_query_plan(
                    validated_catalog, safe_relationships, sources, chart_query,
                )
                with engine.query_slot():
                    chart_result = engine.run_query(
                        catalog=validated_catalog, relationships=safe_relationships, sources=sources,
                        request=chart_query, source_loader=cached_source_loader, owner_id=owner_id,
                        company_id=company_id, project_id=project_id, revision=revision, use_cache=False,
                    )
            except engine.AnalyticsQueryError as exc:
                excluded.append({
                    "source_id": source_id, "source_name": source_name,
                    "indicator_id": "analytics.grouped_query", "column": valid_dimension["column"],
                    "reason": f"No se generó el gráfico porque el motor no validó la agrupación: {exc.detail}",
                })
                continue
            widgets.append({
                "widget_id": _stable_id("widget", revision, source_id, f"chart:{valid_dimension['dimension_id']}"),
                "kind": "chart", "title": f"{measures_by_id[chart_measure_ids[0]]['name']} por {valid_dimension['name']}",
                "source_id": source_id, "source_name": source_name,
                "dimension_source_id": valid_dimension["source_id"],
                "dimension_source_name": source_by_id.get(valid_dimension["source_id"], {}).get("logical_name", "Fuente"),
                "dimension_id": valid_dimension["dimension_id"], "dimension_name": valid_dimension["name"],
                "relationships_used": [join["relationship_id"] for join in query_plan.get("joins", [])],
                "query": chart_query, "measure_ids": chart_measure_ids, "result": chart_result,
                "status": "calculated_not_certified", "certification_status": "not_certified",
                "warnings": [
                    "Agrupación ejecutada por el motor analítico con una ruta confirmada y revalidada."
                    if valid_dimension["source_id"] != source_id
                    else "Agrupación mediante dimensión perfilada de la misma fuente."
                ],
            })
            dimension_name = valid_dimension["name"]
            measure_name = measures_by_id[chart_measure_ids[0]]["name"]
            top_group = None
            top_value = None
            for record in chart_result.get("records", []):
                try:
                    value = Decimal(str(record.get(measure_name)))
                except (InvalidOperation, TypeError, ValueError):
                    continue
                if value.is_finite() and (top_value is None or value > top_value):
                    top_group = record
                    top_value = value
            if top_group is not None and len(patterns) < 24:
                patterns.append({
                    "type": "largest_group_value",
                    "source_name": source_name,
                    "dimension_name": dimension_name,
                    "measure_name": measure_name,
                    "category": str(top_group.get(dimension_name, ""))[:200],
                    "value": str(top_value),
                    "unit": measures_by_id[chart_measure_ids[0]].get("currency") or measures_by_id[chart_measure_ids[0]].get("unit", ""),
                    "interpretation": "Mayor valor agregado observado en los grupos devueltos; no demuestra una causa empresarial.",
                })

    render_measure_ids = {identifier for widget in widgets for identifier in widget["measure_ids"]}
    render_dimension_ids = {identifier for widget in widgets for identifier in widget["query"]["dimension_ids"]}
    render_catalog = {
        "measures": [item for item in validated_catalog["measures"] if item["measure_id"] in render_measure_ids],
        "dimensions": [item for item in validated_catalog["dimensions"] if item["dimension_id"] in render_dimension_ids],
        "hierarchies": [],
    }
    template_ids = {
        str(item.get("id")) for item in list_indicators(catalogue_payload(catalog, sources))
    }
    template_count = len(template_ids)
    calculated_indicator_ids = {
        identifier for widget in widgets if widget.get("kind") == "kpi"
        for identifier in widget.get("indicator_ids", [])
        if identifier in template_ids
    }
    generated_indicator_ids = {
        identifier for widget in widgets if widget.get("kind") == "kpi"
        for identifier in widget.get("generated_indicator_ids", [])
        if identifier in template_ids
    }
    return {
        "project_id": project_id,
        "revision": revision,
        "status": "ready" if widgets else "no_safe_kpis",
        "mode": "read_only_temporary_draft",
        "source_count": len(sources),
        "sources_analyzed": len(analyzed_source_ids),
        "rows_profiled": total_rows_scanned,
        "widgets": widgets,
        "indicator_summary": {
            "template_count": template_count,
            "calculated": len(calculated_indicator_ids),
            "generated": len(generated_indicator_ids),
            "not_calculated": max(0, template_count - len(calculated_indicator_ids)),
        },
        "catalog": render_catalog,
        "patterns": patterns,
        "relationships_validated": [
            {"relationship_id": item.get("relationship_id"), "source_id": item.get("source_id"),
             "target_id": item.get("target_id"), "cardinality": item.get("cardinality")}
            for item in safe_relationships
        ],
        "discovered": discovered[:80],
        "excluded": excluded[:80],
        "quality_signals": quality_signals,
        "disclaimer": "AREX detecta candidatos por encabezados y perfiles locales; los importes salen del motor analítico. El borrador no cambia el catálogo, no guarda el Dashboard y no certifica definiciones empresariales.",
    }