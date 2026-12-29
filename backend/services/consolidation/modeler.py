"""Diagnóstico relacional y sugerencias deterministas para el modelador visual."""

from __future__ import annotations

from collections import defaultdict, deque

from backend.services.consolidation import projects
from backend.services.consolidation.profiling import profile_dataframe
from backend.services.consolidation.relationships import validate_key_relationship

MAX_AUTOMATIC_MODEL_SOURCES = 40


def _finding(code: str, severity: str, message: str, **details) -> dict:
    return {"code": code, "severity": severity, "message": message, **details}


def _graph_shape(table_ids: list[str], relationships: list[dict]) -> tuple[bool, bool, list[str]]:
    parent = {source_id: source_id for source_id in table_ids}

    def find(source_id: str) -> str:
        while parent[source_id] != source_id:
            parent[source_id] = parent[parent[source_id]]
            source_id = parent[source_id]
        return source_id

    structural_cycle = False
    undirected_degree = defaultdict(int)
    directed = {source_id: set() for source_id in table_ids}
    for relation in relationships:
        left, right = relation["source_id"], relation["target_id"]
        if left not in parent or right not in parent or relation.get("status") != "confirmed":
            continue
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            structural_cycle = True
        else:
            parent[left_root] = right_root
        undirected_degree[left] += 1
        undirected_degree[right] += 1
        direction = relation.get("filter_direction", "single")
        cardinality = relation.get("cardinality")
        if direction == "both":
            directed[left].add(right)
            directed[right].add(left)
        elif direction == "single":
            if cardinality == "N:1":
                directed[right].add(left)
            elif cardinality in {"1:N", "1:1"}:
                directed[left].add(right)

    directed_cycle = False
    colors = {source_id: 0 for source_id in table_ids}

    def visit(source_id: str) -> None:
        nonlocal directed_cycle
        colors[source_id] = 1
        for target_id in directed[source_id]:
            if colors[target_id] == 1:
                directed_cycle = True
            elif colors[target_id] == 0:
                visit(target_id)
        colors[source_id] = 2

    for source_id in table_ids:
        if colors[source_id] == 0:
            visit(source_id)

    ambiguous_targets = set()
    for start_id in table_ids:
        indegree = {source_id: 0 for source_id in table_ids}
        for source_id in table_ids:
            for target_id in directed[source_id]:
                indegree[target_id] += 1
        queue = deque(source_id for source_id in table_ids if indegree[source_id] == 0)
        topological = []
        while queue:
            source_id = queue.popleft()
            topological.append(source_id)
            for target_id in directed[source_id]:
                indegree[target_id] -= 1
                if indegree[target_id] == 0:
                    queue.append(target_id)
        path_count = {source_id: 0 for source_id in table_ids}
        path_count[start_id] = 1
        for source_id in topological:
            for target_id in directed[source_id]:
                path_count[target_id] = min(2, path_count[target_id] + path_count[source_id])
                if path_count[target_id] > 1:
                    ambiguous_targets.add(target_id)
    disconnected = [source_id for source_id in table_ids if not undirected_degree[source_id]]
    return structural_cycle, directed_cycle, disconnected + sorted(ambiguous_targets)


def validate_model(project_id: str, owner_id: str, company_id: str | None) -> dict:
    """Valida la estructura seleccionada; no materializa joins ni cambia datos."""
    configuration = projects.get_model_configuration(project_id, owner_id, company_id)
    model = configuration["model"]
    all_sources = projects.list_project_sources(project_id, owner_id, company_id)
    sources_by_id = {source["source_id"]: source for source in all_sources}
    relationships = projects.list_project_relationships(project_id, owner_id, company_id)
    table_layouts = model.get("tables", [])
    table_ids = [table["source_id"] for table in table_layouts]
    table_set = set(table_ids)
    findings: list[dict] = []
    table_suggestions = []
    profile_by_id = {}
    usable_relationships = []

    for table in table_layouts:
        source_id = table["source_id"]
        source = sources_by_id.get(source_id)
        if source is None:
            findings.append(_finding(
                "source_unavailable", "error", "La fuente vinculada ya no está disponible en este proyecto.", source_id=source_id,
            ))
            continue
        try:
            with projects.access_source(project_id, source_id, owner_id, company_id) as (_, dataframe):
                profile_by_id[source_id] = profile_dataframe(dataframe)
        except projects.ConsolidationError as exc:
            findings.append(_finding("source_unavailable", "error", exc.detail, source_id=source_id))

    seen_relationships = set()
    for relation in relationships:
        left, right = relation.get("source_id"), relation.get("target_id")
        if left not in table_set or right not in table_set:
            continue
        signature = (
            left, tuple(relation.get("source_columns", [])),
            right, tuple(relation.get("target_columns", [])),
        )
        if signature in seen_relationships:
            findings.append(_finding(
                "duplicate_relationship", "error", "Hay relaciones duplicadas con las mismas tablas y claves.",
                relationship_id=relation["relationship_id"],
            ))
        seen_relationships.add(signature)
        if relation.get("cardinality") == "N:N":
            findings.append(_finding(
                "many_to_many", "warning", "La relación N:N no puede ejecutarse analíticamente en esta fase.",
                relationship_id=relation["relationship_id"],
            ))
        if relation.get("status") != "confirmed":
            findings.append(_finding(
                "relationship_pending", "warning", "La relación no está confirmada; no se considera activa para análisis.",
                relationship_id=relation["relationship_id"], status=relation.get("status"),
            ))
            continue
        try:
            with projects.access_source(project_id, left, owner_id, company_id) as (_, source_frame):
                with projects.access_source(project_id, right, owner_id, company_id) as (_, target_frame):
                    result = validate_key_relationship(
                        source_frame, relation["source_columns"], target_frame,
                        relation["target_columns"], expected_cardinality=relation.get("cardinality"),
                    )
            if not result["valid"]:
                findings.append(_finding(
                    "relationship_invalid", "error", "La relación confirmada ya no supera la validación completa.",
                    relationship_id=relation["relationship_id"], cardinality_observed=result["cardinality"],
                    warnings=result["warnings"],
                ))
            elif relation.get("cardinality") != "N:N":
                usable_relationships.append(relation)
            if result["source_nulls"] or result["target_nulls"]:
                findings.append(_finding(
                    "relationship_null_keys", "warning", "Una o ambas claves contienen valores nulos.",
                    relationship_id=relation["relationship_id"], source_nulls=result["source_nulls"],
                    target_nulls=result["target_nulls"],
                ))
            if result["unmatched_records"]:
                findings.append(_finding(
                    "unmatched_records", "warning", "Hay filas de origen sin correspondencia en el destino.",
                    relationship_id=relation["relationship_id"], unmatched_records=result["unmatched_records"],
                ))
            if result["risk_of_multiplication"]:
                findings.append(_finding(
                    "multiplication_risk", "warning", "Los duplicados pueden multiplicar registros en futuras consultas.",
                    relationship_id=relation["relationship_id"],
                ))
        except (projects.ConsolidationError, TypeError, ValueError) as exc:
            findings.append(_finding(
                "relationship_keys_changed", "error", str(exc), relationship_id=relation["relationship_id"],
            ))

    if not table_layouts:
        findings.append(_finding("model_empty", "recommendation", "Agrega fuentes al lienzo para validar el modelo."))

    structural_cycle, directed_cycle, graph_details = _graph_shape(table_ids, usable_relationships)
    disconnected = [source_id for source_id in graph_details if source_id in table_set and not any(
        relation.get("source_id") == source_id or relation.get("target_id") == source_id
        for relation in usable_relationships
    )]
    ambiguous_targets = sorted(set(graph_details) - set(disconnected))
    for source_id in disconnected:
        findings.append(_finding(
            "table_disconnected", "warning", "La tabla no está conectada a otra tabla mediante relaciones confirmadas.",
            source_id=source_id,
        ))
    if structural_cycle:
        findings.append(_finding(
            "structural_cycle", "recommendation", "El grafo contiene un ciclo estructural; esto no es inválido por sí solo.",
        ))
    if directed_cycle:
        findings.append(_finding(
            "filter_cycle", "warning", "La dirección declarada de filtros forma un ciclo; la propagación efectiva no está implementada.",
        ))
    for source_id in ambiguous_targets:
        findings.append(_finding(
            "ambiguous_filter_path", "warning", "Existen varias rutas declaradas hacia esta tabla; revisa la dirección de filtrado.",
            source_id=source_id,
        ))

    role_counts = defaultdict(set)
    dimensional_edges = []
    for relation in usable_relationships:
        if relation.get("cardinality") == "N:1":
            role_counts[relation["source_id"]].add("many")
            role_counts[relation["target_id"]].add("one")
            dimensional_edges.append((relation["source_id"], relation["target_id"]))
        elif relation.get("cardinality") == "1:N":
            role_counts[relation["source_id"]].add("one")
            role_counts[relation["target_id"]].add("many")
            dimensional_edges.append((relation["target_id"], relation["source_id"]))
        elif relation.get("cardinality") == "1:1":
            role_counts[relation["source_id"]].add("one")
            role_counts[relation["target_id"]].add("one")

    suggestions_by_id = {}
    for table in table_layouts:
        source_id = table["source_id"]
        profile = profile_by_id.get(source_id)
        if not profile:
            continue
        columns = profile["columns"]
        keys = [column["name"] for column in columns if column["primary_key_candidate"]]
        measures = [
            column["name"] for column in columns
            if column["suggested_type"] in {"integer", "number"}
            and column["semantic_type"] not in {"identifier", "date"}
        ]
        dates = [column["name"] for column in columns if column["semantic_type"] == "date"]
        roles = role_counts[source_id]
        if "many" in roles and "one" in roles and len(roles) > 1 and not measures:
            suggested, reason = "bridge", "Participa como lado de muchos y de uno en relaciones confirmadas, sin medidas numéricas perfiladas."
        elif "many" in roles or (measures and not roles):
            suggested, reason = "fact", "Está en el lado de muchos o contiene medidas numéricas sin relaciones confirmadas."
        elif "one" in roles:
            suggested, reason = "dimension", "Aparece en el lado único de una relación confirmada."
        elif not measures and profile["row_count"] <= 1000:
            suggested, reason = "reference", "Tabla pequeña sin medidas; candidata a referencia, requiere confirmación."
        elif dates or measures:
            suggested, reason = "transactional", "El perfil contiene fechas o medidas, pero no hay evidencia relacional suficiente."
        else:
            suggested, reason = "unclassified", "El perfil no ofrece evidencia suficiente para una clasificación determinista."
        item = {
            "source_id": source_id,
            "current_classification": table["classification"],
            "suggested_classification": suggested,
            "explanation": reason,
            "candidate_primary_keys": keys,
            "measure_columns": measures,
            "date_columns": dates,
            "row_count": profile["row_count"],
            "column_count": profile["column_count"],
        }
        suggestions_by_id[source_id] = item
        table_suggestions.append(item)

    fact_ids = {source_id for source_id, item in suggestions_by_id.items() if item["suggested_classification"] == "fact"}
    dimension_ids = {source_id for source_id, item in suggestions_by_id.items() if item["suggested_classification"] == "dimension"}
    dimension_to_dimension = any(left in dimension_ids and right in dimension_ids for left, right in dimensional_edges)
    if len(fact_ids) > 1:
        shared_dimensions = any(
            sum(dimension_id in {right for left, right in dimensional_edges if left == fact_id} for fact_id in fact_ids) > 1
            for dimension_id in dimension_ids
        )
        model_pattern = "constellation" if shared_dimensions else "general"
    elif fact_ids and dimension_to_dimension:
        model_pattern = "snowflake"
    elif fact_ids and dimension_ids:
        model_pattern = "star"
    else:
        model_pattern = "relational_general"

    findings.append(_finding(
        "model_pattern", "recommendation", f"Estructura sugerida: {model_pattern.replace('_', ' ')}.", pattern=model_pattern,
    ))
    if not any(item["severity"] == "error" for item in findings):
        findings.append(_finding("model_validated", "success", "Las relaciones seleccionadas superan las validaciones estructurales actuales."))
    counts = {severity: sum(item["severity"] == severity for item in findings) for severity in (
        "error", "warning", "recommendation", "success",
    )}
    counts["tables"] = len(table_layouts)
    counts["relationships"] = len([relation for relation in relationships if relation["source_id"] in table_set and relation["target_id"] in table_set])
    counts["confirmed_relationships"] = sum(
        relation.get("status") == "confirmed" and relation["source_id"] in table_set and relation["target_id"] in table_set
        for relation in relationships
    )
    counts["pending_relationships"] = sum(
        relation.get("status") != "confirmed" and relation["source_id"] in table_set and relation["target_id"] in table_set
        for relation in relationships
    )
    counts["invalid_relationships"] = sum(item["code"] in {"relationship_invalid", "relationship_keys_changed"} for item in findings)
    counts["disconnected_tables"] = len(disconnected)
    counts["fact_tables"] = sum(table["classification"] == "fact" for table in table_layouts)
    counts["dimension_tables"] = sum(table["classification"] == "dimension" for table in table_layouts)
    return {
        "project_id": project_id,
        "revision": configuration["revision"],
        "model_pattern": model_pattern,
        "counts": counts,
        "findings": findings,
        "table_suggestions": table_suggestions,
        "usable_relationship_ids": sorted(item["relationship_id"] for item in usable_relationships),
        "filtering_note": "La dirección es declarativa; este modelador no ejecuta propagación de filtros ni joins.",
    }


def build_automatic_model(project_id: str, owner_id: str, company_id: str | None) -> dict:
    """Construye una disposición reversible de fuentes; solo incorpora relaciones confirmadas al lienzo."""
    configuration = projects.get_model_configuration(project_id, owner_id, company_id)
    model = configuration["model"]
    if model.get("auto_generated") is False:
        return {
            "project_id": project_id, "revision": configuration["revision"], "status": "manual_model_preserved",
            "model": model, "diagnostics": None,
        }

    sources = projects.list_project_sources(project_id, owner_id, company_id)
    if not sources:
        return {
            "project_id": project_id, "revision": configuration["revision"], "status": "no_sources",
            "model": model, "diagnostics": None,
        }
    if len(sources) > MAX_AUTOMATIC_MODEL_SOURCES:
        raise projects.ConsolidationError(
            f"El mapa automático admite como máximo {MAX_AUTOMATIC_MODEL_SOURCES} fuentes; el modelo manual sigue disponible.",
            413,
        )

    tables = list(model.get("tables", []))
    existing_ids = {table["source_id"] for table in tables}
    missing_sources = [source for source in sources if source["source_id"] not in existing_ids]
    if tables and not model.get("auto_generated"):
        return {
            "project_id": project_id, "revision": configuration["revision"], "status": "manual_model_preserved",
            "model": model, "diagnostics": None,
        }
    if not missing_sources:
        diagnostics = validate_model(project_id, owner_id, company_id) if tables else None
        return {
            "project_id": project_id, "revision": configuration["revision"], "status": "unchanged",
            "model": model, "diagnostics": diagnostics,
        }

    start_index = len(tables)
    for offset, source in enumerate(missing_sources):
        index = start_index + offset
        tables.append({
            "source_id": source["source_id"],
            "x": 80 + (index % 6) * 340,
            "y": 80 + (index // 6) * 550,
            "expanded": False,
            "classification": "unclassified",
        })
    next_model = {
        "tables": tables,
        "viewport": model.get("viewport", {"x": 0, "y": 0, "zoom": 1}),
        "auto_generated": True,
    }
    saved = projects.update_model_configuration(
        project_id, owner_id, company_id, next_model, configuration["revision"],
    )
    diagnostics = validate_model(project_id, owner_id, company_id)
    return {
        "project_id": project_id,
        "revision": saved["revision"],
        "status": "built",
        "model": saved["model"],
        "added_source_count": len(missing_sources),
        "diagnostics": diagnostics,
    }