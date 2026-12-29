"""Evaluación efímera y ejecución segura de plantillas KPI por proyecto."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Callable

import pandas as pd

from backend.schemas.consolidation_analytics import AnalyticsQueryRequest
from backend.services.arex_agent import semantic_discovery
from backend.services.consolidation.projects import ConsolidationError
from . import automatic_report, engine
from .catalog import catalogue_payload, validate_catalog
from .indicators import compile_indicator, list_indicators
from .semantic import matching_concepts


_DIRECT_TEMPLATE_CONCEPTS = {
    "sales.gross": "sales_gross",
    "sales.units": "sales_quantity",
    "purchases.total": "purchase_amount",
    "inventory.valued": "inventory_value",
    "seller.sales": "sales_net",
}
_SELLER_TEMPLATE_IDS = {
    "seller.sales", "seller.attainment", "seller.customers", "seller.share",
    "seller.growth", "seller.productivity", "seller.ticket", "seller.margin",
}


@dataclass
class PreparedIndicatorAvailability:
    payload: dict[str, Any]
    catalog: dict[str, Any]
    relationships: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    candidates: dict[str, dict[str, Any]]
    source_frames: dict[str, pd.DataFrame]


def _query_request(measure_id: str, source_id: str, dimension_id: str | None = None,
                   visualization: str | None = None) -> dict[str, Any]:
    grouped = bool(dimension_id)
    query = AnalyticsQueryRequest.model_validate({
        "fact_source_id": source_id,
        "dimension_ids": [dimension_id] if dimension_id else [],
        "measure_ids": [measure_id],
        "filters": [],
        "visualization": {
            "type": visualization or ("table" if grouped else "kpi"),
            "dimension_id": dimension_id,
            "measure_id": measure_id,
            "trend_direction": "neutral",
        },
        "include_subtotals": False,
        "offset": 0,
        "limit": automatic_report.MAX_DIMENSION_CARDINALITY,
    })
    return query.model_dump(mode="json")


def _candidate_id(revision: int, template_id: str, source_id: str, measure_id: str) -> str:
    return automatic_report._stable_id("indicator", revision, source_id, f"{template_id}:{measure_id}")


def _safe_source_frames(
    sources: list[dict[str, Any]], source_loader: Callable[[str], pd.DataFrame],
) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    frames: dict[str, pd.DataFrame] = {}
    blocked: dict[str, str] = {}
    total_rows = 0
    analyzed = 0
    for source in sources:
        source_id = str(source.get("source_id", ""))
        source_name = str(source.get("logical_name", "Fuente"))[:120]
        if not source_id:
            continue
        declared_rows = int(source.get("rows", 0) or 0)
        if declared_rows > automatic_report.MAX_SOURCE_ROWS:
            blocked[source_id] = f"{source_name}: excede el límite de filas para la evaluación automática."
            continue
        if analyzed >= automatic_report.MAX_ANALYZED_SOURCES:
            blocked[source_id] = f"{source_name}: se superó el límite de fuentes por evaluación."
            continue
        if total_rows + declared_rows > automatic_report.MAX_TOTAL_SOURCE_ROWS:
            blocked[source_id] = f"{source_name}: se superó el límite total de filas por evaluación."
            continue
        try:
            frame = source_loader(source_id)
        except Exception:
            blocked[source_id] = f"{source_name}: no se pudo leer la fuente autorizada en esta revisión."
            continue
        if (not isinstance(frame, pd.DataFrame) or not frame.columns.is_unique
                or len(frame) > automatic_report.MAX_SOURCE_ROWS
                or total_rows + len(frame) > automatic_report.MAX_TOTAL_SOURCE_ROWS):
            blocked[source_id] = f"{source_name}: la estructura no cumple los límites del análisis automático."
            continue
        frames[source_id] = frame
        total_rows += len(frame)
        analyzed += 1
    return frames, blocked


def _profile_temporary_catalog(
    catalog: dict[str, Any], sources: list[dict[str, Any]], frames: dict[str, pd.DataFrame], revision: int,
) -> tuple[dict[str, Any], dict[str, dict[str, dict]], dict[str, list[dict]], dict[str, set[str]], dict[str, str]]:
    working = catalogue_payload(catalog, sources)
    used_names = {str(item.get("name", "")).casefold() for item in working.get("measures", [])}
    source_measures: dict[str, dict[str, dict]] = {}
    source_columns: dict[str, dict[str, str]] = {}
    source_dimensions: dict[str, list[dict]] = {}
    ambiguous_concepts: dict[str, set[str]] = {}
    blocked_inventory_snapshots: dict[str, str] = {}

    for source in sources:
        source_id = str(source.get("source_id", ""))
        frame = frames.get(source_id)
        if frame is None:
            continue
        source_name = str(source.get("logical_name", "Fuente"))[:120]
        discovered = semantic_discovery.discover_source(frame, source_name)
        by_concept: dict[str, list[dict]] = {}
        for raw in discovered.get("candidates", []):
            candidate = automatic_report._normalized_candidate(raw)
            for concept in candidate.get("concept_ids", []):
                by_concept.setdefault(str(concept), []).append(candidate)

        source_measures[source_id] = {}
        source_columns[source_id] = {}
        currency_metadata = semantic_discovery.verified_currency(frame)
        currency = str((currency_metadata or {}).get("currency", ""))
        inventory_snapshot_safe, inventory_snapshot_reason = automatic_report.inventory_snapshot_status(frame)
        if by_concept.get("inventory_value") and not inventory_snapshot_safe:
            blocked_inventory_snapshots[source_id] = inventory_snapshot_reason
        for concept, specification in sorted(
            automatic_report._DIRECT_METRICS.items(), key=lambda item: item[1]["priority"],
        ):
            candidates = by_concept.get(concept, [])
            usable = [
                item for item in candidates
                if item.get("status") == "candidate" and item.get("role_candidate") == "measure"
                and float(item.get("confidence", 0)) >= 0.9
            ]
            if len(candidates) != 1 or len(usable) != 1:
                if candidates:
                    ambiguous_concepts.setdefault(source_id, set()).add(str(concept))
                continue
            if concept == "inventory_value" and not inventory_snapshot_safe:
                continue
            candidate = usable[0]
            measure = automatic_report._measure_for_concept(working, source_id, concept)
            if measure is None:
                measure = automatic_report._new_measure(
                    source_id=source_id, source_name=source_name, revision=revision,
                    column=str(candidate["column"]), concept=concept,
                    specification=specification, currency=currency,
                )
                if str(measure["name"]).casefold() in used_names:
                    measure["name"] = automatic_report._unique_name(
                        str(specification["name"]), used_names, source_name,
                    )
                else:
                    used_names.add(str(measure["name"]).casefold())
                working["measures"].append(measure)
            source_measures[source_id][concept] = measure
            source_columns[source_id][concept] = str(candidate["column"])

        sales = source_measures[source_id].get("sales_net")
        cost = source_measures[source_id].get("cost_of_sales")
        if sales and cost and currency:
            sales_values = pd.to_numeric(frame[source_columns[source_id]["sales_net"]], errors="coerce")
            cost_values = pd.to_numeric(frame[source_columns[source_id]["cost_of_sales"]], errors="coerce")
            if not sales_values.isna().any() and not cost_values.isna().any() and not (cost_values < 0).any():
                mappings = {"sales": sales["measure_id"], "cogs": cost["measure_id"]}
                for template_id, label in (
                    ("finance.gross_margin", "Beneficio bruto preliminar"),
                    ("finance.gross_margin_pct", "Margen bruto preliminar"),
                ):
                    if any(item.get("source_id") == source_id and item.get("system_template_id") == template_id
                           and item.get("active") is True for item in working.get("measures", [])):
                        continue
                    measure = compile_indicator(
                        template_id, mappings, working,
                        measure_id=automatic_report._stable_id("measure", revision, source_id, template_id),
                        name=label, currency=currency,
                    )
                    measure["temporary"] = True
                    measure["validation_status"] = "validated"
                    measure["certification_status"] = "not_certified"
                    if measure["name"].casefold() in used_names:
                        measure["name"] = automatic_report._unique_name(measure["name"], used_names, source_name)
                    else:
                        used_names.add(measure["name"].casefold())
                    working["measures"].append(measure)

        dimensions = [item for item in working.get("dimensions", []) if item.get("source_id") == source_id]
        generated = semantic_discovery.temporary_dimensions(
            frame, source_id, source_name, revision, working.get("dimensions", []), remaining=40,
        )
        for dimension in generated:
            distinct = int(dimension.get("profile_evidence", {}).get("distinct", 0))
            if not 2 <= distinct <= automatic_report.MAX_DIMENSION_CARDINALITY:
                continue
            dimensions.append(dimension)
            working["dimensions"].append(dimension)

        eligible_dimensions = []
        for dimension in dimensions:
            column = str(dimension.get("column", ""))
            if column not in frame.columns:
                continue
            try:
                distinct = int(frame[column].nunique(dropna=True))
            except (TypeError, ValueError):
                continue
            if 2 <= distinct <= automatic_report.MAX_DIMENSION_CARDINALITY:
                eligible_dimensions.append({
                    **dimension,
                    "temporary": bool(dimension.get("temporary")),
                    "validation_status": "validated" if dimension.get("temporary") else "catalog",
                    "profile_evidence": {
                        "rows": int(len(frame)), "distinct": distinct,
                        "non_null": int(frame[column].notna().sum()),
                    },
                })
        source_dimensions[source_id] = eligible_dimensions

    return working, source_measures, source_dimensions, ambiguous_concepts, blocked_inventory_snapshots


def _seller_dimension(dimension: dict[str, Any]) -> bool:
    concepts = set(matching_concepts(f"{dimension.get('name', '')} {dimension.get('column', '')}"))
    return bool(concepts.intersection({"seller", "seller_id"}))


def _query_plan(
    catalog: dict[str, Any], relationships: list[dict[str, Any]], sources: list[dict[str, Any]],
    measure: dict[str, Any], dimension: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    request = _query_request(
        str(measure["measure_id"]), str(measure["source_id"]),
        str(dimension["dimension_id"]) if dimension else None,
    )
    return request, engine.build_query_plan(catalog, relationships, sources, request)


def prepare_project_indicators(
    *, catalog: dict[str, Any], sources: list[dict[str, Any]], relationships: list[dict[str, Any]],
    source_loader: Callable[[str], pd.DataFrame], project_id: str, owner_id: str,
    company_id: str | None, revision: int,
) -> PreparedIndicatorAvailability:
    """Profile a bounded project and compile only plans accepted by the analytic engine."""
    frames, blocked_sources = _safe_source_frames(sources, source_loader)
    working, discovered_measures, source_dimensions, ambiguous_concepts, blocked_inventory_snapshots = _profile_temporary_catalog(
        catalog, sources, frames, revision,
    )
    safe_relationships, excluded_relationships = automatic_report._validated_confirmed_relationships(
        relationships, frames, {str(item.get("source_id", "")): item for item in sources},
    )
    try:
        base_catalog = validate_catalog(working, sources)
    except (TypeError, ValueError) as exc:
        raise ConsolidationError("El catálogo semántico actual no puede evaluarse de forma segura.", 409) from exc

    template_suggestions = {item["id"]: item for item in list_indicators(working)}
    persisted_catalog = catalogue_payload(catalog, sources)
    dimension_by_id = {
        str(item["dimension_id"]): item
        for dimensions in source_dimensions.values() for item in dimensions
    }
    source_by_id = {str(item.get("source_id", "")): item for item in sources}
    dimensions_payload = [
        {
            "dimension_id": identifier,
            "name": str(item.get("name", "")),
            "source_id": str(item.get("source_id", "")),
            "source_name": str(source_by_id.get(str(item.get("source_id", "")), {}).get("logical_name", "")),
            "column": str(item.get("column", "")),
            "data_type": str(item.get("data_type", "")),
            "distinct_count": int(item.get("profile_evidence", {}).get("distinct", 0)),
            "temporary": bool(item.get("temporary")),
        }
        for identifier, item in dimension_by_id.items()
    ]
    dimensions_payload.sort(key=lambda item: (item["name"].casefold(), item["source_name"].casefold()))

    candidate_map: dict[str, dict[str, Any]] = {}
    templates_payload = []
    for template in list_indicators(working):
        template_id = str(template["id"])
        candidates_public: list[dict[str, Any]] = []
        issues: list[str] = []
        ambiguous = False
        suggestion = template_suggestions.get(template_id, template)
        active_measures = [item for item in base_catalog.get("measures", []) if item.get("active") is True]

        for source in sources:
            source_id = str(source.get("source_id", ""))
            if source_id not in frames:
                continue
            source_name = str(source.get("logical_name", "Fuente"))[:120]
            existing_template = [
                item for item in active_measures
                if item.get("source_id") == source_id and item.get("system_template_id") == template_id
            ]
            if template_id == "inventory.valued":
                if "inventory_value" in ambiguous_concepts.get(source_id, set()):
                    ambiguous = True
                    issues.append(f"{source_name}: se detectaron varias columnas candidatas para el valor de inventario.")
                    continue
                if source_id in blocked_inventory_snapshots:
                    issues.append(f"{source_name}: {blocked_inventory_snapshots[source_id]}")
                    continue
                has_inventory_measure = bool(
                    existing_template
                    or discovered_measures.get(source_id, {}).get("inventory_value")
                    or _direct_measure_for_source(working, source_id, "inventory_value")
                )
                if has_inventory_measure:
                    snapshot_safe, snapshot_reason = automatic_report.inventory_snapshot_status(frames[source_id])
                    if not snapshot_safe:
                        issues.append(f"{source_name}: {snapshot_reason}")
                        continue
            measure = None
            is_new_measure = False
            mappings: dict[str, str] = {}
            if len(existing_template) > 1:
                ambiguous = True
                issues.append(f"{source_name}: hay más de una medida activa para esta plantilla.")
                continue
            if existing_template:
                measure = existing_template[0]
            else:
                direct_concept = _DIRECT_TEMPLATE_CONCEPTS.get(template_id)
                direct = discovered_measures.get(source_id, {}).get(direct_concept) or _direct_measure_for_source(
                    working, source_id, direct_concept,
                )
                if template_id == "sales.net":
                    direct = discovered_measures.get(source_id, {}).get("sales_net") or _direct_measure_for_source(
                        working, source_id, "sales_net",
                    )
                    if direct is None and "sales_net" in ambiguous_concepts.get(source_id, set()):
                        ambiguous = True
                        issues.append(f"{source_name}: se detectaron varias columnas candidatas para ventas netas.")
                    measure = direct
                    if direct and not _measure_has_verified_currency(direct):
                        issues.append(f"{source_name}: la moneda de ventas netas no está verificada.")
                        measure = None
                if direct and measure is None:
                    required_fields = [item for item in template["fields"] if item.get("required")]
                    if len(required_fields) == 1:
                        mappings = {str(required_fields[0]["id"]): str(direct["measure_id"])}
                if measure is None and not mappings:
                    missing_fields = []
                    for field in template.get("fields", []):
                        if not field.get("required"):
                            continue
                        local_matches = {
                            str(identifier) for identifier in suggestion.get("suggested_measure_ids", {}).get(field["id"], [])
                            if any(item.get("measure_id") == identifier and item.get("source_id") == source_id
                                   for item in active_measures)
                        }
                        if len(local_matches) > 1:
                            ambiguous = True
                            issues.append(f"{source_name}: hay varias medidas posibles para «{field['label']}».")
                        elif not local_matches:
                            missing_fields.append(str(field["label"]))
                        else:
                            mappings[str(field["id"])] = next(iter(local_matches))
                    if missing_fields:
                        mappings = {}
                        remote_matches = any(
                            identifier in {str(item.get("measure_id")) for item in active_measures
                                            if item.get("source_id") != source_id}
                            for field in template.get("fields", []) if field.get("required")
                            for identifier in suggestion.get("suggested_measure_ids", {}).get(field["id"], [])
                        )
                        reason = f"{source_name}: faltan dependencias: {', '.join(missing_fields)}."
                        if remote_matches:
                            reason = f"{source_name}: los componentes no pertenecen a la misma fuente de hechos; no se combinan hechos por inferencia."
                        issues.append(reason)
                    if mappings and len(set(mappings.values())) != len(mappings):
                        ambiguous = True
                        issues.append(f"{source_name}: dos dependencias resolverían a la misma medida.")
                        mappings = {}

                if measure is None and mappings:
                    mapped_measures = [
                        next((item for item in active_measures if item.get("measure_id") == identifier), {})
                        for identifier in mappings.values()
                    ]
                    currency_values = {_measure_currency(item) for item in mapped_measures}
                    monetary_formula = str(template.get("unit", "")) in {
                        "currency", "currency_per_unit", "currency_per_hour",
                    } or any(item.get("currency") or _measure_currency(item) for item in mapped_measures)
                    if monetary_formula and (None in currency_values or len(currency_values) != 1):
                        issues.append(f"{source_name}: falta moneda verificable y compatible para las dependencias monetarias.")
                        mappings = {}

                if measure is None and mappings:
                    candidate_measure_id = automatic_report._stable_id(
                        "measure", revision, source_id, f"indicator:{template_id}:{sorted(mappings.items())}",
                    )
                    candidate_name = f"{template['name']} · {source_name}"[:120]
                    existing_names = {str(item.get("name", "")).casefold() for item in working.get("measures", [])}
                    if candidate_name.casefold() in existing_names:
                        candidate_name = automatic_report._unique_name(
                            str(template["name"]), existing_names, source_name,
                        )
                    try:
                        measure = compile_indicator(
                            template_id, mappings, working, measure_id=candidate_measure_id,
                            name=candidate_name,
                        )
                    except (KeyError, TypeError, ValueError) as exc:
                        issues.append(f"{source_name}: {str(exc)[:240]}")
                        continue
                    measure["temporary"] = True
                    measure["validation_status"] = "validated"
                    measure["certification_status"] = "not_certified"
                    is_new_measure = True

            if measure is None:
                continue
            candidate_catalog_raw = deepcopy(working)
            if is_new_measure:
                candidate_catalog_raw["measures"].append(measure)
            try:
                candidate_catalog = validate_catalog(candidate_catalog_raw, sources)
                validated_measure = next(
                    item for item in candidate_catalog["measures"]
                    if item["measure_id"] == measure["measure_id"]
                )
                _, base_plan = _query_plan(candidate_catalog, safe_relationships, sources, validated_measure)
            except (StopIteration, TypeError, ValueError, engine.AnalyticsQueryError) as exc:
                detail = getattr(exc, "detail", None) or str(exc)
                issues.append(f"{source_name}: el motor no validó el KPI: {str(detail)[:240]}")
                continue
            if template.get("unit") in {"currency", "currency_per_unit", "currency_per_hour"} \
                    and not _measure_has_verified_currency(validated_measure):
                issues.append(f"{source_name}: la moneda de la medida configurada no está verificada.")
                continue
            if template_id == "inventory.valued" and validated_measure.get("aggregation_type") == "semi_additive":
                issues.append(
                    f"{source_name}: la medida requiere contexto temporal y política semiaditiva explícitos, "
                    "que este contrato de ejecución todavía no solicita."
                )
                continue

            eligible_dimensions = []
            for dimensions in source_dimensions.values():
                for dimension in dimensions:
                    try:
                        _, dimension_plan = _query_plan(
                            candidate_catalog, safe_relationships, sources, validated_measure, dimension,
                        )
                    except (TypeError, ValueError, engine.AnalyticsQueryError):
                        continue
                    eligible_dimensions.append({
                        "dimension_id": str(dimension["dimension_id"]),
                        "name": str(dimension.get("name", "")),
                        "source_id": str(dimension.get("source_id", "")),
                        "source_name": str(source_by_id.get(str(dimension.get("source_id", "")), {}).get("logical_name", "")),
                        "temporary": bool(dimension.get("temporary")),
                        "relationships_used": [str(join.get("relationship_id", ""))
                                                for join in dimension_plan.get("joins", [])],
                        "seller_dimension": _seller_dimension(dimension),
                    })
            seller_required = template_id in _SELLER_TEMPLATE_IDS
            seller_dimensions = [item for item in eligible_dimensions if item["seller_dimension"]]
            if seller_required and not seller_dimensions:
                issues.append(f"{source_name}: falta una dimensión de vendedor compatible con una ruta confirmada y validada.")
                continue
            eligible_dimensions.sort(key=lambda item: (
                not item["seller_dimension"], item["source_id"] != source_id,
                item["name"].casefold(),
            ))
            default_dimension = next(iter(seller_dimensions), None) if seller_required else None
            identifier = _candidate_id(revision, template_id, source_id, str(measure["measure_id"]))
            measure_details = {
                "measure_id": str(validated_measure["measure_id"]),
                "name": str(validated_measure["name"]),
                "unit": str(validated_measure.get("unit", "")),
                "currency": str(validated_measure.get("currency", "")),
                "temporary": bool(is_new_measure or measure.get("temporary")),
                "formula": str(template.get("formula", "")),
                "dependencies": [str(value) for value in validated_measure.get("dependencies", [])],
            }
            public_candidate = {
                "candidate_id": identifier,
                "source_id": source_id,
                "source_name": source_name,
                "measure": measure_details,
                "eligible_dimensions": eligible_dimensions,
                "default_dimension_id": default_dimension["dimension_id"] if default_dimension else None,
                "relationships_validated": [str(join.get("relationship_id", ""))
                                             for join in base_plan.get("joins", [])],
                "status": "available",
                "certification_status": validated_measure.get("certification_status", "not_certified"),
                "warnings": ["Resultado temporal del motor analítico; no queda aprobado ni certificado automáticamente."],
            }
            candidates_public.append(public_candidate)
            candidate_map[identifier] = {
                "public": public_candidate,
                "measure": validated_measure,
                "catalog": candidate_catalog,
                "template": template,
                "source_id": source_id,
            }

        if candidates_public:
            project_status = "available"
        elif ambiguous:
            project_status = "ambiguous"
        elif issues or suggestion.get("availability") == "configurable":
            project_status = "requires_configuration"
        else:
            project_status = "not_available"
        template_result = deepcopy(template)
        template_result.update({
            "status": project_status,
            "project_availability": project_status,
            "availability_reasons": list(dict.fromkeys(issues))[:8],
            "candidates": candidates_public,
        })
        templates_payload.append(template_result)

    templates_payload.sort(key=lambda item: (str(item.get("category", "")).casefold(), str(item.get("name", "")).casefold()))
    payload = {
        "project_id": project_id,
        "revision": revision,
        "categories": ["Ventas", "Finanzas", "Inventario", "Compras", "Vendedores", "Planificación"],
        "evaluation": {
            "mode": "read_only_temporary",
            "sources_profiled": len(frames),
            "sources_skipped": len(blocked_sources),
            "temporary_candidates": True,
            "relationships_revalidated": len(safe_relationships),
            "blocked_sources": list(blocked_sources.values())[:12],
            "excluded_relationships": [
                {key: item.get(key) for key in ("relationship_id", "source_name", "target_source_name", "reason")}
                for item in excluded_relationships[:20]
            ],
        },
        "measures": [
            {key: item.get(key) for key in (
                "measure_id", "name", "description", "unit", "currency", "aggregation_type", "active",
            )}
            for item in persisted_catalog.get("measures", []) if item.get("active") is True
        ],
        "dimensions": dimensions_payload,
        "templates": templates_payload,
    }
    return PreparedIndicatorAvailability(
        payload=payload, catalog=base_catalog, relationships=safe_relationships,
        sources=sources, candidates=candidate_map, source_frames=frames,
    )


def _direct_measure_for_source(catalog: dict[str, Any], source_id: str, concept: str | None) -> dict | None:
    if not concept:
        return None
    return automatic_report._measure_for_concept(catalog, source_id, concept)


def _measure_currency(measure: dict[str, Any]) -> str | None:
    currency = str(measure.get("currency", "")).strip().upper()
    if currency:
        return currency
    unit = str(measure.get("unit", "")).strip()
    if re.fullmatch(r"[A-Z]{3}", unit):
        return unit
    return None


def _measure_has_verified_currency(measure: dict[str, Any]) -> bool:
    return _measure_currency(measure) is not None


def evaluate_project_indicators(**kwargs: Any) -> dict[str, Any]:
    return prepare_project_indicators(**kwargs).payload


def validate_indicator_draft_items(
    prepared: PreparedIndicatorAvailability, items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Revalida referencias efímeras y conserva únicamente una configuración ejecutable."""
    if not 1 <= len(items) <= 12:
        raise ConsolidationError("Un borrador debe contener entre 1 y 12 KPIs.", 422)
    normalized = []
    for item in items:
        candidate = prepared.candidates.get(str(item.get("candidate_id", "")))
        if candidate is None:
            raise ConsolidationError("Un KPI del borrador ya no está disponible en esta revisión.", 409)
        public = candidate["public"]
        dimension_id = item.get("dimension_id") or public.get("default_dimension_id")
        allowed_dimensions = {str(value["dimension_id"]) for value in public.get("eligible_dimensions", [])}
        if dimension_id and str(dimension_id) not in allowed_dimensions:
            raise ConsolidationError("Una dimensión del borrador no es compatible con el KPI actual.", 422)
        visualization = str(item.get("visualization", "table"))
        if dimension_id and visualization == "kpi":
            visualization = "table"
        if not dimension_id and visualization not in {"kpi", "table"}:
            raise ConsolidationError("La visualización guardada requiere una dimensión elegible.", 422)
        normalized.append({
            "candidate_id": str(item["candidate_id"]),
            "dimension_id": str(dimension_id) if dimension_id else None,
            "visualization": visualization,
        })
    return normalized


def execute_project_indicator(
    *, prepared: PreparedIndicatorAvailability, candidate_id: str, expected_revision: int,
    current_revision: int, dimension_id: str | None, visualization: str,
    source_loader: Callable[[str], pd.DataFrame], owner_id: str, company_id: str | None,
    project_id: str,
) -> dict[str, Any]:
    if expected_revision != prepared.payload["revision"] or current_revision != expected_revision:
        raise ConsolidationError("El proyecto cambió; actualiza la disponibilidad de KPIs antes de ejecutar.", 409)
    candidate = prepared.candidates.get(candidate_id)
    if candidate is None:
        raise ConsolidationError("El KPI ya no está disponible en esta revisión; vuelve a cargar la evaluación.", 409)

    public = candidate["public"]
    measure = candidate["measure"]
    requested_dimension_id = dimension_id or public.get("default_dimension_id")
    allowed_dimensions = {item["dimension_id"] for item in public.get("eligible_dimensions", [])}
    if requested_dimension_id and requested_dimension_id not in allowed_dimensions:
        raise ConsolidationError("La dimensión no es compatible con este KPI y la revisión actual.", 422)
    if not requested_dimension_id and visualization not in {"kpi", "table"}:
        raise ConsolidationError("La visualización seleccionada requiere una dimensión compatible.", 422)
    if requested_dimension_id and visualization == "kpi":
        visualization = "table"
    dimension = next((item for item in public["eligible_dimensions"]
                      if item["dimension_id"] == requested_dimension_id), None)
    request = _query_request(
        str(measure["measure_id"]), str(candidate["source_id"]), requested_dimension_id, visualization,
    )
    plan = engine.build_query_plan(candidate["catalog"], prepared.relationships, prepared.sources, request)
    def cached_source_loader(source_id: str) -> pd.DataFrame:
        if source_id in prepared.source_frames:
            return prepared.source_frames[source_id]
        return source_loader(source_id)

    result = engine.run_query(
        catalog=candidate["catalog"], relationships=prepared.relationships,
        sources=prepared.sources, request=request, source_loader=cached_source_loader,
        owner_id=owner_id, company_id=company_id, project_id=project_id,
        revision=expected_revision, use_cache=False,
    )

    reconciliation = {"status": "not_applicable"}
    if dimension and str(measure.get("aggregation_type")) == "additive":
        total = result.get("totals", {}).get(measure["name"])
        records = result.get("records", [])
        if total is not None and len(records) == int(result.get("total_rows", len(records))):
            try:
                group_values = [Decimal(str(record[measure["name"]])) for record in records]
                grand_total = Decimal(str(total))
                if all(value.is_finite() for value in group_values) and grand_total.is_finite():
                    group_total = sum(group_values, Decimal("0"))
                    reconciliation = {
                        "status": "matched" if group_total == grand_total else "mismatch",
                        "group_total": str(group_total),
                        "grand_total": str(grand_total),
                    }
            except (InvalidOperation, KeyError, TypeError, ValueError):
                reconciliation = {"status": "not_applicable"}
        if reconciliation["status"] == "mismatch":
            raise ConsolidationError("Los grupos no concilian con el total general; el resultado se bloqueó.", 422)

    return {
        "project_id": project_id,
        "revision": expected_revision,
        "candidate_id": candidate_id,
        "template": {
            "id": candidate["template"]["id"],
            "name": candidate["template"]["name"],
            "category": candidate["template"]["category"],
            "formula": candidate["template"]["formula"],
            "unit": measure.get("unit", ""),
            "currency": measure.get("currency", ""),
        },
        "source_id": candidate["source_id"],
        "measure": public["measure"],
        "dimension": {
            key: dimension.get(key) for key in ("dimension_id", "name", "source_id", "source_name", "temporary")
        } if dimension else None,
        "query": request,
        "plan": plan,
        "result": result,
        "relationships_used": [str(join.get("relationship_id", "")) for join in plan.get("joins", [])],
        "reconciliation": reconciliation,
        "status": "calculated_not_certified",
        "warnings": public["warnings"],
        "catalog": {
            "measures": [measure],
            "dimensions": [dimension] if dimension else [],
            "hierarchies": [],
        },
    }