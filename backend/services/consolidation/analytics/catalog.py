"""Validación del catálogo semántico persistido en metadata del proyecto."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .expressions import AnalyticsExpressionError, validate_expression
from .indicators import compile_indicator, get_template


class AnalyticsCatalogError(ValueError):
    """Definición semántica inválida o no autorizada para el proyecto."""


def empty_catalog() -> dict[str, Any]:
    return {"tables": [], "dimensions": [], "hierarchies": [], "measures": [], "calendar": None, "saved_queries": []}


def catalogue_payload(catalog: dict[str, Any] | None, sources: list[dict]) -> dict[str, Any]:
    result = deepcopy(catalog or empty_catalog())
    configured = {item.get("source_id"): item for item in result.get("tables", [])}
    result["tables"] = [
        {
            "source_id": source["source_id"],
            "name": source["logical_name"],
            "classification": "unclassified",
            "grain": "",
            **configured.get(source["source_id"], {}),
        }
        for source in sources
    ]
    result.setdefault("dimensions", [])
    result.setdefault("hierarchies", [])
    result.setdefault("measures", [])
    result.setdefault("calendar", None)
    result.setdefault("saved_queries", [])
    return result


def validate_catalog(catalog: dict[str, Any], sources: list[dict]) -> dict[str, Any]:
    source_by_id = {str(source["source_id"]): source for source in sources}
    if len(catalog.get("tables", [])) > len(source_by_id):
        raise AnalyticsCatalogError("El catálogo no puede declarar más tablas que las fuentes disponibles.")
    tables: list[dict] = []
    seen_tables: set[str] = set()
    classifications = {"fact", "dimension", "bridge", "reference", "transactional", "unclassified"}
    for item in catalog.get("tables", []):
        source_id = str(item.get("source_id", ""))
        if source_id not in source_by_id or source_id in seen_tables:
            raise AnalyticsCatalogError("Una tabla semántica no pertenece a una fuente única de este proyecto.")
        classification = item.get("classification", "unclassified")
        name = str(item.get("name", "")).strip()
        grain = str(item.get("grain", "")).strip()
        if classification not in classifications or not name or len(name) > 120 or len(grain) > 240:
            raise AnalyticsCatalogError("Nombre, granularidad o clasificación de tabla no válidos.")
        tables.append({"source_id": source_id, "name": name, "classification": classification, "grain": grain})
        seen_tables.add(source_id)
    for source_id, source in source_by_id.items():
        if source_id not in seen_tables:
            tables.append({
                "source_id": source_id,
                "name": source["logical_name"],
                "classification": "unclassified",
                "grain": "",
            })

    dimensions: list[dict] = []
    dimension_ids: set[str] = set()
    dimension_names: set[str] = set()
    for item in catalog.get("dimensions", []):
        identifier = str(item.get("dimension_id", ""))
        source_id = str(item.get("source_id", ""))
        column = str(item.get("column", ""))
        key_column = str(item.get("key_column") or column)
        name = str(item.get("name", "")).strip()
        if (not identifier or len(identifier) > 64 or identifier in dimension_ids or source_id not in source_by_id
                or column not in source_by_id[source_id].get("columns", [])
                or key_column not in source_by_id[source_id].get("columns", []) or not name or len(name) > 120
                or name.casefold() in dimension_names):
            raise AnalyticsCatalogError("Identificador, nombre, fuente o columna de dimensión no válidos.")
        dimensions.append({
            "dimension_id": identifier,
            "name": name,
            "source_id": source_id,
            "column": column,
            "key_column": key_column,
            "description": str(item.get("description", ""))[:500],
            "data_type": str(item.get("data_type", ""))[:32],
            "unit": str(item.get("unit", ""))[:80],
        })
        dimension_ids.add(identifier)
        dimension_names.add(name.casefold())

    measures: list[dict] = []
    measure_ids: set[str] = set()
    measure_names: set[str] = set()
    raw_measures = catalog.get("measures", [])
    for item in raw_measures:
        governance = item.get("governance")
        if governance is not None:
            from backend.schemas.consolidation_analytics import AnalyticsMeasureGovernance
            from pydantic import ValidationError

            try:
                governance = AnalyticsMeasureGovernance.model_validate(governance).model_dump(mode="json")
            except ValidationError as exc:
                raise AnalyticsCatalogError("El historial de aprobación/versionado de una medida no es válido.") from exc
        identifier = str(item.get("measure_id", ""))
        source_id = str(item.get("source_id", ""))
        name = str(item.get("name", "")).strip()
        if (not identifier or len(identifier) > 64 or identifier in measure_ids or source_id not in source_by_id
                or not name or len(name) > 120 or name.casefold() in measure_names):
            raise AnalyticsCatalogError("Identificador, nombre o tabla de medida no válidos.")
        template_id = item.get("system_template_id")
        template_version = item.get("system_template_version")
        template_inputs = item.get("template_inputs", {})
        if (template_id is not None and (not isinstance(template_id, str) or not template_id or len(template_id) > 80)
                or template_version is not None and (not isinstance(template_version, int) or template_version < 1)
                or not isinstance(template_inputs, dict) or len(template_inputs) > 20
                or any(not isinstance(key, str) or not isinstance(value, str) for key, value in template_inputs.items())):
            raise AnalyticsCatalogError("El origen/versionado de la plantilla no es válido.")
        measures.append({
            "measure_id": identifier,
            "name": name,
            "description": str(item.get("description", ""))[:500],
            "category": str(item.get("category", "General"))[:80],
            "expression": str(item.get("expression", "")),
            "source_id": source_id,
            "result_type": str(item.get("result_type", "number"))[:32],
            "aggregation_type": item.get("aggregation_type", "additive"),
            "unit": str(item.get("unit", ""))[:80],
            "currency": str(item.get("currency", ""))[:8].upper(),
            "format": str(item.get("format", "number"))[:24],
            "decimals": int(item.get("decimals", 2)),
            "null_policy": item.get("null_policy", "ignore"),
            "active": item.get("active", True) is True,
            "dependencies": [],
            "semi_additive": None,
            "system_template_id": template_id,
            "system_template_version": template_version,
            "template_inputs": deepcopy(template_inputs),
            "formula_documentation": str(item.get("formula_documentation", ""))[:500],
            "template_limitations": [str(value)[:300] for value in item.get("template_limitations", [])[:20]],
            **({"governance": governance} if governance is not None else {}),
        })
        measure_ids.add(identifier)
        measure_names.add(name.casefold())

    measure_by_id = {item["measure_id"]: item for item in measures}
    dimension_by_id = {item["dimension_id"]: item for item in dimensions}
    expression_columns: dict[str, set[str]] = {}
    for measure in measures:
        if (measure["aggregation_type"] not in {"additive", "semi_additive", "non_additive"}
                or measure["null_policy"] not in {"ignore", "zero", "error"}
                or measure["decimals"] < 0 or measure["decimals"] > 12):
            raise AnalyticsCatalogError("Tipo de agregación, política de nulos o decimales no válidos.")
        source_columns = source_by_id[measure["source_id"]].get("columns", [])
        try:
            parsed = validate_expression(measure["expression"], source_columns, measure_ids)
        except AnalyticsExpressionError as exc:
            raise AnalyticsCatalogError(f"Medida «{measure['name']}»: {exc}") from exc
        expression_columns[measure["measure_id"]] = set(parsed["columns"])
        template_generated = False
        if measure.get("system_template_id") is not None:
            try:
                template = get_template(measure["system_template_id"])
                canonical = compile_indicator(
                    template["id"], measure["template_inputs"], {"measures": measures},
                    measure_id=measure["measure_id"], name=measure["name"],
                    currency=measure["currency"] or None, unit=measure["unit"] or None,
                )
            except ValueError as exc:
                raise AnalyticsCatalogError(f"La plantilla del indicador no es válida: {exc}") from exc
            if (measure.get("system_template_version") != template["version"]
                    or canonical["expression"] != measure["expression"]
                    or canonical["source_id"] != measure["source_id"]
                    or set(measure["template_inputs"].values()) != set(parsed["dependencies"])):
                raise AnalyticsCatalogError("La definición del indicador no coincide con su plantilla versionada y mapeos.")
            template_generated = True
        for dependency_id in parsed["dependencies"]:
            dependency = measure_by_id.get(dependency_id)
            if dependency is None or (measure["active"] and dependency["active"] is not True):
                raise AnalyticsCatalogError("Las medidas dependientes deben existir y estar activas.")
            if dependency_id == measure["measure_id"]:
                raise AnalyticsCatalogError("Una medida no puede depender de sí misma.")
            ratio_unit = measure["unit"].casefold() in {"%", "percent", "percentage", "ratio"}
            if not template_generated and not ratio_unit and measure["unit"] and dependency["unit"] and measure["unit"] != dependency["unit"]:
                raise AnalyticsCatalogError("Una expresión no puede combinar unidades de medida incompatibles.")
            if measure["currency"] and dependency["currency"] and measure["currency"] != dependency["currency"]:
                raise AnalyticsCatalogError("No se pueden combinar monedas distintas sin una conversión explícita.")
        measure["dependencies"] = parsed["dependencies"]
        raw_semi_additive = next((raw.get("semi_additive") for raw in raw_measures if str(raw.get("measure_id")) == measure["measure_id"]), None)
        if measure["aggregation_type"] == "semi_additive":
            if raw_semi_additive is None:
                continue
            if not isinstance(raw_semi_additive, dict):
                raise AnalyticsCatalogError("La configuración semiaditiva debe ser un objeto estructurado.")
            config = deepcopy(raw_semi_additive)
            temporal_id = str(config.get("temporal_dimension_id", ""))
            entity_ids = [str(identifier) for identifier in config.get("entity_dimension_ids", [])]
            additive_ids = [str(identifier) for identifier in config.get("additive_dimension_ids", [])]
            temporal_dimension = dimension_by_id.get(temporal_id)
            if (temporal_dimension is None or temporal_dimension["data_type"] not in {"date", "datetime", "timestamp"}
                    or not entity_ids or len(entity_ids) != len(set(entity_ids))
                    or len(additive_ids) != len(set(additive_ids)) or temporal_id in additive_ids
                    or any(identifier not in dimension_by_id for identifier in [*entity_ids, *additive_ids])
                    or temporal_id in entity_ids):
                raise AnalyticsCatalogError("La medida semiaditiva requiere una dimensión temporal válida y claves de entidad únicas.")
            if config.get("policy") not in {"first_non_null", "last_non_null", "opening_balance", "closing_balance", "as_of", "snapshot_average"}:
                raise AnalyticsCatalogError("La política semiaditiva de snapshots no está permitida.")
            if config.get("snapshot_scope") not in {"within_period", "until_cutoff", "exact_date", "global_common_date"}:
                raise AnalyticsCatalogError("El alcance de selección de snapshots no está permitido.")
            if config.get("missing_date_policy", "exclude") not in {"exclude", "error"}:
                raise AnalyticsCatalogError("La política de fechas ausentes no está permitida.")
            if config.get("missing_entity_policy", "error") not in {"exclude", "error"}:
                raise AnalyticsCatalogError("La política de claves de entidad ausentes no está permitida.")
            if config.get("carry_forward") is True and config.get("policy") == "snapshot_average":
                raise AnalyticsCatalogError("El promedio de snapshots no puede arrastrar silenciosamente valores anteriores al período.")
            if config.get("carry_forward") is True and config.get("snapshot_scope") != "within_period":
                raise AnalyticsCatalogError("El arrastre de snapshots solo se admite dentro de un período configurado.")
            measure["semi_additive"] = {
                "temporal_dimension_id": temporal_id,
                "entity_dimension_ids": entity_ids,
                "policy": config["policy"],
                "snapshot_scope": config["snapshot_scope"],
                "additive_dimension_ids": additive_ids,
                "missing_date_policy": config.get("missing_date_policy", "exclude"),
                "missing_entity_policy": config.get("missing_entity_policy", "error"),
                "carry_forward": config.get("carry_forward") is True,
            }
        elif next((raw.get("semi_additive") for raw in raw_measures if str(raw.get("measure_id")) == measure["measure_id"]), None) is not None:
            raise AnalyticsCatalogError("La configuración de snapshots solo se admite en medidas semiaditivas.")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit_measure(identifier: str) -> None:
        if identifier in visiting:
            raise AnalyticsCatalogError("Se detectó una referencia circular entre medidas.")
        if identifier in visited:
            return
        visiting.add(identifier)
        for dependency in measure_by_id[identifier]["dependencies"]:
            visit_measure(dependency)
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in measure_ids:
        visit_measure(identifier)

    measure_scopes: dict[str, set[str]] = {}

    def measure_scope(identifier: str) -> set[str]:
        if identifier in measure_scopes:
            return measure_scopes[identifier]
        scope = {measure_by_id[identifier]["source_id"]}
        for dependency_id in measure_by_id[identifier]["dependencies"]:
            scope.update(measure_scope(dependency_id))
        measure_scopes[identifier] = scope
        return scope

    for identifier in measure_ids:
        if len(measure_scope(identifier)) > 1 and expression_columns.get(identifier):
            raise AnalyticsCatalogError("Las medidas que combinan hechos solo pueden usar expresiones escalares sobre medidas agregadas, sin columnas de fila.")
    if dimension_names.intersection(measure_names):
        raise AnalyticsCatalogError("Los nombres amigables de dimensiones y medidas deben ser únicos entre sí.")

    hierarchies: list[dict] = []
    hierarchy_ids: set[str] = set()
    for item in catalog.get("hierarchies", []):
        identifier = str(item.get("hierarchy_id", ""))
        levels = list(item.get("levels", []))
        name = str(item.get("name", "")).strip()
        if (not identifier or identifier in hierarchy_ids or not name or len(name) > 120
                or len(levels) < 2 or len(levels) > 12 or len(set(levels)) != len(levels)
                or any(level not in dimension_ids for level in levels)):
            raise AnalyticsCatalogError("La jerarquía requiere nombre e identificadores únicos de dos a doce dimensiones.")
        hierarchies.append({"hierarchy_id": identifier, "name": name, "description": str(item.get("description", ""))[:500], "levels": levels})
        hierarchy_ids.add(identifier)

    calendar = deepcopy(catalog.get("calendar"))
    if calendar is not None:
        source_id = str(calendar.get("source_id", ""))
        column = str(calendar.get("column", ""))
        fiscal_month = int(calendar.get("fiscal_start_month", 1))
        if (source_id not in source_by_id or column not in source_by_id[source_id].get("columns", [])
                or not 1 <= fiscal_month <= 12
                or not any(item["source_id"] == source_id and item["column"] == column and item["data_type"] in {"date", "datetime", "timestamp"} for item in dimensions)):
            raise AnalyticsCatalogError("El calendario debe utilizar una dimensión de fecha declarada y un mes fiscal válido.")
        calendar = {"source_id": source_id, "column": column, "fiscal_start_month": fiscal_month}

    saved_queries: list[dict] = []
    seen_queries: set[str] = set()
    for item in catalog.get("saved_queries", []):
        identifier = str(item.get("query_id", ""))
        name = str(item.get("name", "")).strip()
        query = deepcopy(item.get("query", {}))
        if (not identifier or identifier in seen_queries or not name or len(name) > 120
                or len(saved_queries) >= 50):
            raise AnalyticsCatalogError("Consulta guardada con identificador o nombre no válido; límite: 50.")
        saved_queries.append({"query_id": identifier, "name": name, "query": query})
        seen_queries.add(identifier)

    return {
        "tables": tables,
        "dimensions": dimensions,
        "hierarchies": hierarchies,
        "measures": measures,
        "calendar": calendar,
        "saved_queries": saved_queries,
    }