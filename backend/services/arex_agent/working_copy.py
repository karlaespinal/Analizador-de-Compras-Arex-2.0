"""Preparación asistida de una estrella de ventas. No escribe en el proyecto de entrada."""
from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json

import pandas as pd

from backend.schemas.consolidation import RelationshipSuggestionResponse
from backend.schemas.consolidation_transformations import PipelineUpsertRequest, QualityRule
from backend.services.consolidation import projects, transforms
from backend.services.consolidation.relationships import validate_key_relationship, score_single_relationship
from backend.services.consolidation.storage import semantic_fingerprint
from .project_preview import ReviewRequired, _candidate, _cents, _money, _words


@dataclass
class PreparedModel:
    plan: dict
    frames: dict[str, pd.DataFrame]


# Una equivalencia semántica se propone al usuario. No se eligen claves por solapamiento numérico.
_ALIASES = {
    "articulo": {"articulo", "articulo id", "id articulo", "product id", "productid", "sku", "cod art"},
    "almacen": {"almacen", "almacen id", "id almacen", "bodega", "warehouse id"},
    "sucursal": {"sucursal", "sucursal id", "id sucursal", "branch id"},
    "cliente": {"cliente id", "id cliente", "customer id"},
    "vendedor": {"vendedor id", "id vendedor", "seller id"},
    "empresa": {"empresa id", "id empresa", "company id"},
    "fecha": {"fecha", "date", "fecha id"},
}


def _keys(source):
    result = {}
    for col in source.columns:
        name = _words(col)
        role = next((key for key, aliases in _ALIASES.items() if name in aliases), None)
        if role is None and (name.endswith(" id") or name.startswith("id ")):
            role = name
        if role:
            result.setdefault(role, []).append(col)
    return result


def _bindings(fact, sources, links):
    keys = _keys(fact)
    pairs, omitted = [], []
    for dim in sources:
        if dim == fact:
            continue
        headings = {_words(c) for c in dim.columns}
        if headings & {"snapshot id", "orden linea id", "stock fisico", "cantidad ordenada", "venta id"}:
            omitted.append(dict(source_id=dim.source_id, reason="Otro hecho con granularidad propia"))
            continue
        target = _keys(dim)
        roles = [key for key in keys if key in target]
        pair = {fact.source_id, dim.source_id}
        existing = [r for r in links if {r["source_id"], r["target_id"]} == pair]
        if len(existing) > 1:
            raise ReviewRequired(f"Hay varias relaciones con {dim.logical_name}. Revisa las rutas.", ambiguous=True)
        if existing:
            rel = existing[0]
            forward = rel["source_id"] == fact.source_id
            if (rel["status"] not in {"proposed", "confirmed"} or rel["filter_direction"] != "single"
                    or rel["cardinality"] != ("N:1" if forward else "1:N")):
                raise ReviewRequired(f"Revisa el estado, cardinalidad o dirección de la relación con {dim.logical_name}.")
            left, right = (rel["source_columns"], rel["target_columns"]) if forward else (
                rel["target_columns"], rel["source_columns"])
            # Una sugerencia sin confirmar nunca sustituye la identificación semántica.
            if rel["status"] != "confirmed" and (
                sorted(zip(left, right)) != sorted((keys[k][0], target[k][0]) for k in roles)
                or any(len(keys[k]) != 1 or len(target[k]) != 1 for k in roles)
            ):
                raise ReviewRequired(f"Confirma la correspondencia propuesta con {dim.logical_name}.", ambiguous=True)
        elif not roles:
            omitted.append(dict(source_id=dim.source_id, reason="Sin clave de negocio compartida"))
            continue
        else:
            if any(len(keys[k]) != 1 or len(target[k]) != 1 for k in roles):
                raise ReviewRequired(f"Claves ambiguas en {dim.logical_name}. Define una relación manual.", ambiguous=True)
            left, right = [keys[k][0] for k in roles], [target[k][0] for k in roles]
        if not 1 <= len(left) == len(right) <= 5 or set(left) - set(fact.columns) or set(right) - set(dim.columns):
            raise ReviewRequired("Las claves no son válidas para la revisión seleccionada.")
        if any(set(left) == set(other) for _, other, _ in pairs):
            raise ReviewRequired("Hay maestros competidores para la misma clave. Selecciona solo uno.", ambiguous=True)
        pairs.append((dim, left, right))
    if not pairs:
        raise ReviewRequired("Selecciona ventas y al menos un maestro con claves de negocio identificables.", ambiguous=True)
    dimensions = {s.source_id for s, _, _ in pairs}
    if any(r["status"] == "confirmed" and r["filter_direction"] != "none"
           and {r["source_id"], r["target_id"]} <= dimensions for r in links):
        raise ReviewRequired("Hay una ruta alternativa entre dimensiones. Revisa el modelo antes de continuar.")
    if len(pairs) > 11:
        raise ReviewRequired("Elige hasta once dimensiones por estrella.")
    return pairs, omitted


def _prepare(source, raw, columns, position):
    if not raw.columns.is_unique or not 0 < len(raw) <= 250_000 or list(raw.columns) != source.columns:
        raise ReviewRequired("Verifica encabezados, filas y versión de las fuentes.")
    operations, changes = [], {}
    for col in sorted(columns):
        series = raw[col]
        if pd.api.types.infer_dtype(series, skipna=True) not in {"string", "unicode"}:
            continue
        changed = int(series.ne(series.str.strip()).fillna(False).sum())
        if changed:
            changes[col] = changed
            operations.append(dict(step_id=f"trim-{len(operations)}", name="Quitar espacios exteriores",
                                   type="trim", parameters={"column": col}))
    sid = source.source_id
    recipe = PipelineUpsertRequest(expected_revision=0, name=f"Preparación IA {position} · {source.logical_name}"[:120],
                                   source_ids=[sid], operations=operations).model_dump(exclude={"expected_revision"})
    pipelines = {"copy": recipe}
    transforms.validate_pipeline_graph(pipelines)
    frame = transforms.execute_pipeline("copy", pipelines, {sid: raw}.__getitem__)
    if len(raw) != len(frame):
        raise ReviewRequired("La preparación cambió la cantidad de filas.")
    return frame, recipe, changes


def _totals(frame, amount, currency):
    totals = Counter()
    for value, code in zip(frame[amount], frame[currency]):
        if (not isinstance(code, str) or len(code) != 3 or not code.isascii() or not code.isalpha()
                or (_words(amount) == "venta neta rd" and code.upper() != "DOP")):
            raise ReviewRequired("Revisa la moneda de cada venta antes de conciliar.")
        totals[code.upper()] += _cents(value)
    return {code: _money(total) for code, total in sorted(totals.items())}


def _validate_link(fact, dim, left, right, frames, amount, currency, totals):
    sales, master = frames[fact.source_id], frames[dim.source_id]
    metrics = validate_key_relationship(sales, left, master, right, "N:1")
    if metrics["cardinality"] == "N:N":
        raise ReviewRequired(f"N:N con {dim.logical_name}. No se permite multiplicar filas ni importes.")
    if metrics["source_nulls"] or metrics["target_nulls"] or metrics["unmatched_records"]:
        raise ReviewRequired(f"Hay claves nulas o huérfanas en la relación con {dim.logical_name}.")
    if not metrics["valid"] or metrics["target_duplicates"]:
        raise ReviewRequired(f"Se requiere N:1 con un maestro único en {dim.logical_name}.")
    # Evitar usar columnas extra solo porque, por casualidad, coinciden.
    if len(left) > 1:
        for index in range(len(right)):
            subset = right[:index] + right[index+1:]
            if not master.duplicated(subset=subset).any():
                raise ReviewRequired(f"Hay una clave más corta en {dim.logical_name}. Confirma la clave correcta.",
                                     ambiguous=True)
    probe = sales[left + [amount, currency]]
    keys = master[right]
    diagnosis = transforms.diagnose_join(probe, keys, dict(left_columns=left, right_columns=right, how="left"))
    if (diagnosis["blocked"] or diagnosis["left_unmatched_rows"] or diagnosis["right_duplicate_key_rows"]
            or diagnosis["estimated_output_rows"] != len(sales)):
        raise ReviewRequired("El cruce exacto no es seguro. Revisa tipos, correspondencias y tamaño.")
    checked = probe.merge(keys, left_on=left, right_on=right, how="inner", validate="many_to_one")
    if len(checked) != len(sales) or _totals(checked, amount, currency) != totals:
        raise ReviewRequired("No se conservaron filas e importes por moneda.")
    evidence = {}
    if len(left) == 1:
        evidence = score_single_relationship(fact.source_id, fact.logical_name, sales, left[0],
                                             dim.source_id, dim.logical_name, master, right[0], "N:1")
    return RelationshipSuggestionResponse.model_validate({
        **metrics, "relationship_id": dim.source_id, "source_id": fact.source_id,
        "source_table": fact.logical_name, "target_id": dim.source_id, "target_table": dim.logical_name,
        "source_columns": left, "target_columns": right, "filter_direction": "single",
        "created_by": "manual", "status": "proposed", "validation_state": "full",
        "confidence_band": evidence.get("confidence_band", "manual"), "confidence": evidence.get("confidence"),
        "evidence": evidence.get("evidence", {}), "sample_matches": [], "sample_unmatched": [],
        "explanation": "Clave verificada en todas las filas. Filtro del maestro hacia ventas.",
    }).model_dump()


def _quality(frames, relations, fact_id, line):
    rules = []

    def add(sid, name, kind, cols, **params):
        rule = QualityRule(rule_id=f"control-{len(rules)+1}", source_id=sid, severity="blocking",
                           name=name[:120], type=kind, columns=cols, **params)
        rules.append(rule.model_dump(exclude_none=True))

    add(fact_id, "Identificación de línea", "required", [line])
    add(fact_id, "Línea de venta única", "unique", [line])
    for rel in relations:
        sid, name = rel["target_id"], rel["target_table"]
        left, right = rel["source_columns"], rel["target_columns"]
        for fk, pk in zip(left, right):
            add(fact_id, f"Clave requerida · {fk}", "required", [fk])
            add(sid, f"Clave requerida · {pk}", "required", [pk])
        add(sid, f"Clave única · {name}", "unique", right)
        target = dict(target_column=right[0]) if len(right) == 1 else dict(target_columns=right)
        add(fact_id, f"Correspondencia · {name}", "exists_in_table", left, target_source_id=sid, **target)
    for sid, frame in frames.items():
        subset = [rule for rule in rules if rule["source_id"] == sid]
        result = transforms.analyze_quality(frame, subset, frames.__getitem__, limit=1)
        if result["rules_failed"] or result["duplicate_rows"]:
            raise ReviewRequired("Control de calidad fallido. Revisa la unicidad de las líneas y las claves.")
    return rules


def prepare(ref, owner, company, sources, links):
    """El plan y la aprobación repiten el mismo cálculo desde una revisión concreta."""
    fact_id, amount = _candidate(sources, {"venta neta rd", "venta neta", "ventas netas", "net sales"}, "ventas netas")
    fact = next(s for s in sources if s.source_id == fact_id)
    _, line = _candidate([fact], {"venta id", "id venta", "linea id", "sale id"}, "identificador de línea")
    _, currency = _candidate([fact], {"moneda", "currency"}, "moneda")
    pairs, omitted = _bindings(fact, sources, links)
    selected = [fact] + [dim for dim, _, _ in pairs]
    key_columns = {fact_id: {c for _, left, _ in pairs for c in left}}
    key_columns.update({dim.source_id: set(right) for dim, _, right in pairs})
    if {amount, currency, line} & key_columns[fact_id]:
        raise ReviewRequired("La clave de artículo o dimensión no puede ser un importe, una moneda o la línea.")
    frames, manifest, recipes = {}, [], []
    with ExitStack() as stack:
        raw = {}
        size = 0
        for s in selected:
            sid = s.source_id
            _, frame = stack.enter_context(projects.access_source(ref.project_id, sid, owner, company))
            size += int(frame.memory_usage(index=True, deep=True).sum())
            if size > transforms.MAX_PIPELINE_GRAPH_MEMORY_BYTES:
                raise ReviewRequired("La copia excede el límite de memoria del grafo. Reduce las fuentes.")
            raw[sid] = frame
        totals = _totals(raw[fact_id], amount, currency)
        for pos, source in enumerate(selected):
            sid = source.source_id
            fingerprint = semantic_fingerprint(raw[sid])
            frame, recipe, changes = _prepare(source, raw[sid], key_columns[sid], pos + 1)
            frames[sid] = frame
            if recipe["operations"]:
                recipes.append(recipe)
            manifest.append(dict(source_id=sid, name=source.logical_name, role="dimension" if pos else "fact",
                                 rows=len(frame), input_sha256=fingerprint, output_sha256=semantic_fingerprint(frame),
                                 trimmed=changes))
        relations = [_validate_link(fact, dim, left, right, frames, amount, currency, totals)
                     for dim, left, right in pairs]
        rules = _quality(frames, relations, fact_id, line)
        if any(semantic_fingerprint(raw[item["source_id"]]) != item["input_sha256"] for item in manifest):
            raise projects.ConsolidationError("Las fuentes cambiaron.", 409)

    plan = dict(version="F2.1", context=ref.model_dump(), tables=manifest, omitted=omitted,
                relationships=relations, quality_rules=rules, pipelines=recipes,
                totals=totals, amount=amount, currency=currency, line=line)
    encoded = json.dumps([owner, company, plan], sort_keys=True, ensure_ascii=False, allow_nan=False)
    plan["plan_id"] = hashlib.sha256(encoded.encode()).hexdigest()
    return PreparedModel(plan, frames)
