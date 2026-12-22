"""Normalización explicable y generación acotada de candidatos MDM."""

from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from hashlib import sha256
import json
import math
import re
import unicodedata
from threading import BoundedSemaphore
from typing import Any
from uuid import uuid4

import pandas as pd

MAX_SOURCE_ROWS = 50_000
MAX_MAPPED_CELLS = 500_000
MAX_BLOCK_SIZE = 200
ALGORITHM_VERSION = "arex-mdm-3"
MAX_RECORD_KEY_CHARS = 1_024
_RUN_SEMAPHORE = BoundedSemaphore(1)


class MdmError(ValueError):
    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class MdmCancelled(Exception):
    """Cancelación cooperativa observada entre filas, bloques o pares."""


@contextmanager
def run_slot():
    """Limita generación MDM a un run simultáneo por proceso de API."""
    if not _RUN_SEMAPHORE.acquire(blocking=False):
        raise MdmError("Ya hay una ejecución MDM en curso en este proceso; inténtalo nuevamente.", 429)
    try:
        yield
    finally:
        _RUN_SEMAPHORE.release()


def _missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        result = pd.isna(value)
        return bool(result) if not hasattr(result, "__len__") else False
    except (TypeError, ValueError):
        return False


def json_value(value: Any) -> Any:
    if _missing(value):
        return None
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        value = value.item()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (str, int, float, bool)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def normalize_value(value: Any, rules: list[str] | tuple[str, ...]) -> str | None:
    """Aplica solo reglas declaradas; nunca quita ceros iniciales ni guiones por defecto."""
    if _missing(value):
        return None
    text = str(json_value(value))
    enabled = set(rules)
    if "unicode_nfkc" in enabled:
        text = unicodedata.normalize("NFKC", text)
    if "strip" in enabled:
        text = text.strip()
    if "collapse_whitespace" in enabled:
        text = re.sub(r"\s+", " ", text)
    if "casefold" in enabled:
        text = text.casefold()
    if "accent_fold" in enabled:
        text = "".join(char for char in unicodedata.normalize("NFD", text) if unicodedata.category(char) != "Mn")
    if "remove_spaces" in enabled:
        text = re.sub(r"\s+", "", text)
    if "remove_hyphens" in enabled:
        text = text.replace("-", "")
    if "remove_punctuation" in enabled:
        text = "".join(char for char in text if not unicodedata.category(char).startswith("P"))
    return text if text else None


def _token_blocks(value: str, data_type: str) -> set[str]:
    if data_type in {"reference", "number", "date"}:
        return {f"exact:{value}"} if value else set()
    tokens = {token for token in re.split(r"[^\w]+", value, flags=re.UNICODE) if len(token) >= 2}
    return {f"token:{token}" for token in tokens}


def _blocking_keys(value: str, data_type: str, strategies: list[str] | tuple[str, ...]) -> set[str]:
    selected = set(strategies)
    if not selected:
        selected = {"exact"} if data_type in {"reference", "number", "date", "boolean"} else {"tokens"}
    keys: set[str] = set()
    if "exact" in selected and value:
        keys.add(f"exact:{value}")
    if "prefix" in selected and len(value) >= 3:
        keys.update(f"prefix:{value[:size]}" for size in (3, 4, 5) if len(value) >= size)
    if "tokens" in selected:
        keys.update(_token_blocks(value, "text"))
    if "ngrams" in selected and len(value) >= 3:
        compact = re.sub(r"\s+", " ", value)
        keys.update(f"ngram:{compact[index:index + 3]}" for index in range(len(compact) - 2))
    return keys


def _similarity(left: str, right: str, attribute: dict[str, Any]) -> float:
    if attribute.get("comparison") in {"exact", "normalized"}:
        return 1.0 if left == right else 0.0
    if attribute.get("comparison") == "reference_similarity":
        if left == right:
            return 1.0
        # Códigos cortos y sufijos de longitud distinta suelen ser identificadores
        # diferentes; solo habilita tolerancia tipográfica para códigos más largos.
        if len(left) != len(right) or min(len(left), len(right)) <= 5:
            return 0.0
        left_suffix = re.findall(r"[a-z0-9]+", left.casefold())
        right_suffix = re.findall(r"[a-z0-9]+", right.casefold())
        if left_suffix and right_suffix and left_suffix[-1] != right_suffix[-1]:
            left_tail, right_tail = left_suffix[-1], right_suffix[-1]
            confusables = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5", "z": "2", "b": "8"})
            if not any(character.isdigit() for character in left_tail + right_tail):
                return 0.0
            if left_tail.translate(confusables) != right_tail.translate(confusables):
                return 0.0
            return 1.0
        return SequenceMatcher(None, left, right, autojunk=False).ratio()
    if attribute.get("comparison") == "numeric_tolerance":
        try:
            difference = abs(Decimal(left) - Decimal(right))
            tolerance = Decimal(str(attribute.get("numeric_tolerance", 0)))
        except (InvalidOperation, ValueError):
            return 0.0
        if difference == 0:
            return 1.0
        if tolerance <= 0 or difference > tolerance:
            return 0.0
        return max(0.0, float(Decimal(1) - difference / tolerance))
    sequence = SequenceMatcher(None, left, right, autojunk=False).ratio()
    left_tokens, right_tokens = set(left.split()), set(right.split())
    token_score = len(left_tokens & right_tokens) / len(left_tokens | right_tokens) if left_tokens | right_tokens else 0.0
    return max(sequence, token_score)


def prepare_records(
    source_mapping: dict[str, Any],
    dataframe: pd.DataFrame,
    attributes: list[dict[str, Any]],
    *,
    source_name: str,
    source_revision: str,
    source_fingerprint: str,
    source_updated_at: str,
    dictionary_by_attribute: dict[str, dict[str, str]] | None = None,
    progress_callback=None,
    is_cancelled=None,
    progress_interval: int = 500,
) -> list[dict[str, Any]]:
    if len(dataframe) > MAX_SOURCE_ROWS:
        raise MdmError(f"La fuente supera el límite MDM de {MAX_SOURCE_ROWS:,} filas.", 413)
    columns = set(map(str, dataframe.columns))
    key_columns = source_mapping["record_key_columns"]
    mappings = source_mapping["attributes"]
    missing_columns = [column for column in [*key_columns, *mappings.values()] if column not in columns]
    if missing_columns:
        raise MdmError(f"La estructura de «{source_name}» cambió; faltan columnas mapeadas.", 409)
    attr_by_id = {item["attribute_id"]: item for item in attributes}
    records: list[dict[str, Any]] = []
    dictionary_by_attribute = dictionary_by_attribute or {}
    seen_keys: set[str] = set()
    for row_number, (_, row) in enumerate(dataframe.iterrows()):
        if is_cancelled and row_number % max(1, progress_interval) == 0 and is_cancelled():
            raise MdmCancelled("La ejecución MDM fue cancelada durante la preparación de registros.")
        key_parts = [(column, json_value(row[column])) for column in key_columns]
        if any(value is None for _, value in key_parts):
            raise MdmError(f"La clave estable de registro contiene valores nulos en «{source_name}» (fila {row_number + 1}).")
        record_key = json.dumps(key_parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(record_key) > MAX_RECORD_KEY_CHARS:
            raise MdmError(f"La clave estable supera el límite de {MAX_RECORD_KEY_CHARS:,} caracteres en «{source_name}».", 413)
        if record_key in seen_keys:
            raise MdmError(f"La clave de registro no es única en «{source_name}»; ajusta la clave o limpia duplicados.", 409)
        seen_keys.add(record_key)
        originals: dict[str, Any] = {}
        canonical: dict[str, Any] = {}
        normalized: dict[str, str | None] = {}
        dictionary_hits: list[str] = []
        for attribute_id, column in mappings.items():
            attribute = attr_by_id[attribute_id]
            value = json_value(row[column])
            originals[attribute_id] = value
            normalized_value = normalize_value(value, attribute["normalization"])
            canonical_value = dictionary_by_attribute.get(attribute_id, {}).get(normalized_value, value) if normalized_value else value
            if normalized_value is not None and canonical_value != value:
                dictionary_hits.append(attribute_id)
            normalized[attribute_id] = normalize_value(canonical_value, attribute["normalization"])
            canonical[attribute_id] = canonical_value
        records.append({
            "source_id": source_mapping["source_id"],
            "source_name": source_name,
            "source_revision": source_revision,
            "source_fingerprint": source_fingerprint,
            "source_priority": source_mapping.get("priority", 100),
            "source_updated_at": source_updated_at,
            "record_key": record_key,
            "row_number": row_number,
            "attributes": originals,
            "canonical_attributes": canonical,
            "normalized": normalized,
            "dictionary_hits": dictionary_hits,
        })
        if progress_callback and ((row_number + 1) % max(1, progress_interval) == 0 or row_number + 1 == len(dataframe)):
            progress_callback(row_number + 1, len(dataframe))
    return records


def record_fingerprint(record: dict[str, Any]) -> str:
    """Huella reproducible del contenido semántico; excluye posición y revisión de archivo."""
    content = {
        "source_id": record["source_id"],
        "record_key": record["record_key"],
        "attributes": record["attributes"],
        "canonical_attributes": record.get("canonical_attributes", record["attributes"]),
        "normalized": record["normalized"],
    }
    serialized = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return sha256(serialized.encode("utf-8")).hexdigest()


def compare_record_fingerprints(previous: dict[tuple[str, str], str],
                                current: list[dict[str, Any]], *, include_details: bool = True) -> dict[str, Any]:
    """Clasifica cambios con claves estables, rechazando claves ausentes o repetidas."""
    current_by_key: dict[tuple[str, str], str] = {}
    for record in current:
        identity = (record["source_id"], record["record_key"])
        if not identity[0] or not identity[1] or identity in current_by_key:
            raise MdmError("La actualización incremental requiere claves de registro únicas y estables.", 409)
        current_by_key[identity] = record_fingerprint(record)
    added_keys = current_by_key.keys() - previous.keys()
    deleted_keys = previous.keys() - current_by_key.keys()
    shared_keys = current_by_key.keys() & previous.keys()
    modified_keys = {identity for identity in shared_keys if current_by_key[identity] != previous[identity]}
    unchanged_count = len(shared_keys) - len(modified_keys)
    by_source: dict[str, dict[str, int]] = defaultdict(lambda: {"added": 0, "modified": 0, "deleted": 0, "unchanged": 0})
    for source_id, _ in added_keys:
        by_source[source_id]["added"] += 1
    for source_id, _ in modified_keys:
        by_source[source_id]["modified"] += 1
    for source_id, _ in deleted_keys:
        by_source[source_id]["deleted"] += 1
    for (source_id, _), _fingerprint in current_by_key.items():
        if (source_id, _) in shared_keys and (source_id, _) not in modified_keys:
            by_source[source_id]["unchanged"] += 1
    changed = added_keys | modified_keys | deleted_keys
    result = {
        "records_added": len(added_keys), "records_modified": len(modified_keys),
        "records_deleted": len(deleted_keys), "records_unchanged": unchanged_count,
        "records_changed": len(changed), "changes_by_source": dict(by_source),
        "incremental_keyed": True,
    }
    if include_details:
        result["record_fingerprints"] = [
            {"source_id": source_id, "record_key": record_key,
             "fingerprint": current_by_key.get((source_id, record_key)),
             "change": "added" if (source_id, record_key) in added_keys else
                      "modified" if (source_id, record_key) in modified_keys else "deleted"}
            for source_id, record_key in sorted(changed)
        ]
        result["current_fingerprints"] = [
            {"source_id": source_id, "record_key": record_key, "fingerprint": fingerprint}
            for (source_id, record_key), fingerprint in sorted(current_by_key.items())
        ]
    return result


def evaluate_labeled_candidate_pairs(candidates: list[dict[str, Any]],
                                     labels: dict[tuple[tuple[str, str], tuple[str, str]], bool],
                                     *, suggestion_threshold: float) -> dict[str, Any]:
    """Evalúa candidatos contra pares etiquetados externamente; la puntuación no es probabilidad."""
    def identity(candidate: dict[str, Any]) -> tuple[tuple[str, str], tuple[str, str]]:
        left = (candidate["left"]["source_id"], candidate["left"]["record_key"])
        right = (candidate["right"]["source_id"], candidate["right"]["record_key"])
        return tuple(sorted((left, right)))

    positive = {pair for pair, match in labels.items() if match}
    generated = {identity(candidate) for candidate in candidates}
    suggested = {
        identity(candidate) for candidate in candidates
        if candidate.get("status") != "blocked"
        and candidate.get("recommendation") != "insufficient_key_data"
        and candidate.get("score", 0) >= suggestion_threshold
    }
    candidate_true_positives = positive & generated
    true_positives = positive & suggested
    false_positives = suggested & {pair for pair, match in labels.items() if not match}
    candidate_recall = len(candidate_true_positives) / len(positive) if positive else None
    precision = len(true_positives) / (len(true_positives) + len(false_positives)) if true_positives or false_positives else None
    recall = len(true_positives) / len(positive) if positive else None
    f1 = 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else 0.0
    return {
        "labelled_positive_pairs": len(positive), "labelled_negative_pairs": len(labels) - len(positive),
        "generated_candidate_pairs": len(generated), "suggested_pairs_at_threshold": len(suggested),
        "candidate_generation_recall": candidate_recall,
        "suggestion_precision": precision, "suggestion_recall": recall, "suggestion_f1": f1,
        "false_positive_count": len(false_positives),
        "false_negative_candidate_count": len(positive - generated),
        "false_negative_suggestion_count": len(positive - suggested),
        "unlabelled_candidate_pairs": len(generated - labels.keys()),
        "scores_are_probabilities": False,
    }


def _score_pair(left: dict[str, Any], right: dict[str, Any], attributes: list[dict[str, Any]]) -> dict[str, Any]:
    evidence = []
    contradictions = []
    missing = []
    missing_required = []
    weighted_score = 0.0
    total_weight = 0.0
    for attribute in attributes:
        attribute_id = attribute["attribute_id"]
        left_value = left["normalized"].get(attribute_id)
        right_value = right["normalized"].get(attribute_id)
        if left_value is None or right_value is None:
            missing.append(attribute_id)
            if attribute.get("required"):
                missing_required.append(attribute_id)
            continue
        raw_score = _similarity(left_value, right_value, attribute)
        threshold = float(attribute.get("threshold", 0))
        score = raw_score if raw_score >= threshold else 0.0
        weight = float(attribute.get("weight", 1))
        weighted_score += score * weight
        total_weight += weight
        item = {
            "attribute_id": attribute_id,
            "name": attribute["name"],
            "left_value": left["attributes"].get(attribute_id),
            "right_value": right["attributes"].get(attribute_id),
            "normalized_left": left_value,
            "normalized_right": right_value,
            "score": round(raw_score, 6),
            "contributed_score": round(score, 6),
            "threshold": threshold,
            "weight": weight,
        }
        evidence.append(item)
        if attribute.get("block_if_different") and raw_score < 1:
            contradictions.append({**item, "reason": "critical_attribute_mismatch"})
    return {
        "score": round(weighted_score / total_weight, 6) if total_weight else None,
        "evidence": evidence,
        "missing_attributes": missing,
        "missing_required_attributes": missing_required,
        "contradictions": contradictions,
    }


def generate_candidates(
    records: list[dict[str, Any]],
    attributes: list[dict[str, Any]],
    *,
    review_threshold: float,
    max_candidates: int,
    match_threshold: float = 0.9,
    max_block_size: int = MAX_BLOCK_SIZE,
    max_comparisons: int | None = None,
    max_candidates_per_record: int = 1_000,
    focus_record_keys: set[tuple[str, str]] | None = None,
    progress_callback=None,
    is_cancelled=None,
) -> dict[str, Any]:
    """Genera pares solo dentro de bloques y nunca convierte puntuaciones en fusiones."""
    if len(records) > MAX_SOURCE_ROWS:
        raise MdmError(f"El dominio supera el límite MDM de {MAX_SOURCE_ROWS:,} registros por ejecución.", 413)
    attr_by_id = {item["attribute_id"]: item for item in attributes}
    blocks: dict[str, set[int]] = defaultdict(set)
    record_blocks: list[dict[str, set[str]]] = []
    focus_indexes: set[int] | None = None
    if focus_record_keys is not None:
        focus_indexes = {
            index for index, record in enumerate(records)
            if (record["source_id"], record["record_key"]) in focus_record_keys
        }
    for index, record in enumerate(records):
        if is_cancelled and index % 500 == 0 and is_cancelled():
            raise MdmCancelled("La ejecución MDM fue cancelada durante la construcción de índices.")
        own_blocks: dict[str, set[str]] = {}
        for attribute_id, attribute in attr_by_id.items():
            if not attribute.get("blocking") and not attribute.get("business_key"):
                continue
            normalized = record["normalized"].get(attribute_id)
            if normalized:
                strategies = attribute.get("blocking_strategies") or []
                for block in _blocking_keys(normalized, attribute["data_type"], strategies):
                    key = f"{attribute_id}:{block}"
                    blocks[key].add(index)
                    own_blocks.setdefault(attribute_id, set()).add(key)
        business_keys = sorted(
            attribute_id for attribute_id, attribute in attr_by_id.items()
            if attribute.get("business_key") and record["normalized"].get(attribute_id) is not None
        )
        if business_keys:
            compound = json.dumps(
                [[attribute_id, record["normalized"][attribute_id]] for attribute_id in business_keys],
                ensure_ascii=False, separators=(",", ":"),
            )
            key = f"__compound__:exact:{compound}"
            blocks[key].add(index)
            own_blocks.setdefault("__compound__", set()).add(key)
        record_blocks.append(own_blocks)
        if progress_callback and ((index + 1) % 500 == 0 or index + 1 == len(records)):
            progress_callback("building_indexes", index + 1, len(records))

    pairs: set[tuple[int, int]] = set()
    pair_evidence: dict[tuple[int, int], set[str]] = defaultdict(set)
    pair_strategies: dict[tuple[int, int], set[str]] = defaultdict(set)
    pairs_per_record = [0] * len(records)
    skipped_blocks = 0
    skipped_block_details: list[dict[str, Any]] = []
    comparisons_possible = len(records) * (len(records) - 1) // 2
    max_comparisons = max_comparisons or max_candidates * 20
    ordered_blocks = sorted(blocks.items())

    def add_block_pairs(block_key: str, indexes: set[int], *, subdivided: bool = False) -> None:
        nonlocal skipped_blocks
        if len(indexes) < 2:
            return
        if len(indexes) > max_block_size:
            skipped_blocks += 1
            skipped_block_details.append({"block": block_key.split(":", 1)[0], "size": len(indexes), "subdivided": subdivided})
            return
        ordered = sorted(indexes)
        if focus_indexes is None:
            pair_indexes = (
                (ordered[position], right_index)
                for position in range(len(ordered) - 1)
                for right_index in ordered[position + 1:]
            )
        else:
            pair_indexes = (
                (left_index, right_index)
                for left_index in ordered if left_index in focus_indexes
                for right_index in ordered if left_index != right_index
            )
        for pair_number, (left_index, right_index) in enumerate(pair_indexes, 1):
            if is_cancelled and pair_number % 128 == 0 and is_cancelled():
                raise MdmCancelled("La ejecución MDM fue cancelada durante la generación de candidatos.")
            pair = (min(left_index, right_index), max(left_index, right_index))
            first, second = records[pair[0]], records[pair[1]]
            if first["source_id"] == second["source_id"] and first["record_key"] == second["record_key"]:
                continue
            pair_evidence[pair].add(block_key.split(":", 1)[0] + (":subdivision" if subdivided else ""))
            attribute_key, _, blocking_key = block_key.partition(":")
            strategy_key = "compound" if attribute_key == "__compound__" else blocking_key.split(":", 1)[0]
            if strategy_key == "token":
                strategy_key = "tokens"
            pair_strategies[pair].add(strategy_key + (":subdivision" if subdivided else ""))
            if pair in pairs:
                continue
            pairs.add(pair)
            pairs_per_record[pair[0]] += 1
            pairs_per_record[pair[1]] += 1
            if len(pairs) > max_comparisons:
                raise MdmError(
                    f"La generación excedería el máximo configurado de {max_comparisons:,} comparaciones; ajusta las estrategias o límites.", 413,
                )
            if pairs_per_record[pair[0]] > max_candidates_per_record or pairs_per_record[pair[1]] > max_candidates_per_record:
                raise MdmError(
                    f"Un registro excedería el límite de {max_candidates_per_record:,} candidatos; refina las estrategias de blocking.", 413,
                )

    for block_number, (block_key, indexes) in enumerate(ordered_blocks, 1):
        if is_cancelled and block_number % 32 == 0 and is_cancelled():
            raise MdmCancelled("La ejecución MDM fue cancelada durante el blocking.")
        if focus_indexes is not None and not indexes.intersection(focus_indexes):
            continue
        if len(indexes) <= max_block_size:
            add_block_pairs(block_key, indexes)
        else:
            # Subdivide el bloque con evidencias independientes. Si no basta,
            # el resumen informa explícitamente la cobertura incompleta.
            skipped_blocks += 1
            skipped_block_details.append({
                "block": block_key.split(":", 1)[0], "size": len(indexes), "subdivided": True,
            })
            attribute_prefix = block_key.split(":", 1)[0]
            secondary: dict[str, set[int]] = defaultdict(set)
            for record_index in indexes:
                for attribute_id, keys in record_blocks[record_index].items():
                    if attribute_id == attribute_prefix:
                        continue
                    for secondary_key in keys:
                        secondary[secondary_key].add(record_index)
            for secondary_key, subset in sorted(secondary.items()):
                add_block_pairs(secondary_key, subset, subdivided=True)
        if progress_callback and (block_number % 32 == 0 or block_number == len(ordered_blocks)):
            progress_callback("blocking", block_number, len(ordered_blocks))
    if len(pairs) > max_candidates:
        raise MdmError(
            f"La generación excedería el máximo configurado de {max_candidates:,} candidatos; refina los bloques.", 413,
        )

    candidates = []
    ordered_pairs = sorted(pairs)
    for pair_number, (left_index, right_index) in enumerate(ordered_pairs, 1):
        if is_cancelled and pair_number % 128 == 0 and is_cancelled():
            raise MdmCancelled("La ejecución MDM fue cancelada durante la evaluación de coincidencias.")
        left, right = records[left_index], records[right_index]
        scored = _score_pair(left, right, attributes)
        score = scored["score"]
        if score is None or (score < review_threshold and not scored["contradictions"]):
            continue
        insufficient_key_data = any(
            attribute.get("business_key") and attribute["attribute_id"] in scored["missing_attributes"]
            for attribute in attributes
        )
        insufficient_required_data = bool(scored["missing_required_attributes"])
        candidates.append({
            "candidate_id": str(uuid4()),
            "left": left,
            "right": right,
            "score": score,
            "status": "blocked" if scored["contradictions"] else "pending",
            "evidence": scored["evidence"],
            "missing_attributes": scored["missing_attributes"],
            "missing_required_attributes": scored["missing_required_attributes"],
            "contradictions": scored["contradictions"],
            "blocking_evidence": sorted(pair_evidence[(left_index, right_index)]),
            "blocking_strategies": sorted(pair_strategies[(left_index, right_index)]),
            "recommendation": (
                "insufficient_key_data" if insufficient_key_data
                else "insufficient_required_data" if insufficient_required_data
                else "strong_candidate" if score >= match_threshold
                else "review_candidate"
            ),
            "algorithm_version": ALGORITHM_VERSION,
        })
        if progress_callback and (pair_number % 128 == 0 or pair_number == len(ordered_pairs)):
            progress_callback("scoring", pair_number, len(ordered_pairs))
    warnings = []
    if skipped_blocks:
        warnings.append({
            "code": "oversized_blocks_incomplete",
            "message": "Uno o más bloques siguieron excediendo el máximo después de subdividirlos; la búsqueda puede estar incompleta.",
            "count": skipped_blocks,
        })
    return {
        "candidates": candidates,
        "metrics": {
            "records_analyzed": len(records),
            "candidate_pairs_scored": len(pairs),
            "candidates_for_review": len(candidates),
            "critical_conflicts": sum(bool(item["contradictions"]) for item in candidates),
            "oversized_blocks_skipped": skipped_blocks,
            "oversized_block_details": skipped_block_details[:100],
            "candidate_search_complete": skipped_blocks == 0,
            "blocking_strategies": sorted({
                strategy for attribute in attributes
                for strategy in (attribute.get("blocking_strategies") or (["exact"] if attribute.get("data_type") in {"reference", "number", "date", "boolean"} else ["tokens"]))
                if attribute.get("blocking") or attribute.get("business_key")
            } | {"compound"}),
            "warnings": warnings,
            "all_pairs_comparison_count": comparisons_possible,
            "comparisons_avoided": max(0, comparisons_possible - len(pairs)),
            "algorithm_version": ALGORITHM_VERSION,
            "scores_are_probabilities": False,
        },
    }


def merge_incremental_candidates(
    records: list[dict[str, Any]],
    previous_candidates: list[dict[str, Any]],
    changed_record_keys: set[tuple[str, str]],
    recalculated_candidates: list[dict[str, Any]],
    *,
    max_candidates: int,
) -> tuple[list[dict[str, Any]], int]:
    """Reutiliza solo pares intactos y sustituye los que tocan registros cambiados."""
    current_by_key = {
        (record["source_id"], record["record_key"]): record
        for record in records
    }
    merged: list[dict[str, Any]] = []
    seen_pairs: set[tuple[tuple[str, str], tuple[str, str]]] = set()

    def pair_key(candidate: dict[str, Any]) -> tuple[tuple[str, str], tuple[str, str]]:
        left = (candidate["left"]["source_id"], candidate["left"]["record_key"])
        right = (candidate["right"]["source_id"], candidate["right"]["record_key"])
        return tuple(sorted((left, right)))

    def refresh_record(record: dict[str, Any]) -> dict[str, Any] | None:
        identity = (record["source_id"], record["record_key"])
        current = current_by_key.get(identity)
        if current is None:
            return None
        return deepcopy(current)

    for previous in previous_candidates:
        old_pair = pair_key(previous)
        if any(identity in changed_record_keys for identity in old_pair):
            continue
        candidate = deepcopy(previous)
        left, right = refresh_record(candidate["left"]), refresh_record(candidate["right"])
        if left is None or right is None or old_pair in seen_pairs:
            continue
        candidate["left"], candidate["right"] = left, right
        candidate["candidate_id"] = str(uuid4())
        candidate["reused"] = True
        seen_pairs.add(old_pair)
        merged.append(candidate)

    reused_count = len(merged)
    for candidate in recalculated_candidates:
        key = pair_key(candidate)
        if key in seen_pairs:
            continue
        candidate = deepcopy(candidate)
        candidate["reused"] = False
        seen_pairs.add(key)
        merged.append(candidate)
        if len(merged) > max_candidates:
            raise MdmError(
                f"La actualización excedería el máximo configurado de {max_candidates:,} candidatos; refina las estrategias o ejecuta una reconstrucción completa.",
                413,
            )
    if len(merged) > max_candidates:
        raise MdmError(
            f"La actualización excedería el máximo configurado de {max_candidates:,} candidatos; refina las estrategias o ejecuta una reconstrucción completa.",
            413,
        )
    return merged, reused_count


def consolidate_attributes(
    members: list[dict[str, Any]],
    attributes: list[dict[str, Any]],
    *,
    overrides: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Aplica supervivencia determinista y devuelve conflictos con procedencia."""
    overrides = overrides or {}
    result: dict[str, Any] = {}
    conflicts: list[dict[str, Any]] = []
    for attribute in attributes:
        attribute_id = attribute["attribute_id"]
        if attribute_id in overrides:
            result[attribute_id] = {"value": overrides[attribute_id], "provenance": {"strategy": "manual"}}
            continue
        available = [
            member for member in members
            if member.get("attributes", {}).get(attribute_id) is not None
        ]
        if not available:
            result[attribute_id] = {"value": None, "provenance": {"strategy": attribute["survivorship"], "status": "missing"}}
            if attribute.get("required"):
                conflicts.append({"attribute_id": attribute_id, "type": "required_value_missing"})
            continue
        strategy = attribute["survivorship"]
        if strategy == "manual":
            result[attribute_id] = {"value": None, "provenance": {"strategy": "manual", "status": "override_required"}}
            conflicts.append({"attribute_id": attribute_id, "type": "manual_value_required"})
            continue
        if strategy == "most_frequent":
            counts = Counter(member.get("normalized", {}).get(attribute_id) for member in available)
            winner_count = max(counts.values())
            winners = {value for value, count in counts.items() if count == winner_count}
            if len(winners) != 1 and attribute.get("block_if_different"):
                result[attribute_id] = {"value": None, "provenance": {"strategy": strategy, "status": "conflict"}}
                conflicts.append({"attribute_id": attribute_id, "type": "critical_survivorship_tie"})
                continue
            available.sort(key=lambda member: (
                member.get("normalized", {}).get(attribute_id) not in winners,
                member.get("source_priority", 100),
                member.get("source_id", ""),
                member.get("record_key", ""),
            ))
        elif strategy == "most_complete":
            available.sort(key=lambda member: (
                -sum(value is not None for value in member.get("attributes", {}).values()),
                member.get("source_priority", 100), member.get("source_id", ""), member.get("record_key", ""),
            ))
        elif strategy == "latest":
            available.sort(key=lambda member: (
                str(member.get("source_updated_at") or ""),
                -member.get("source_priority", 100), member.get("source_id", ""),
            ), reverse=True)
        else:
            available.sort(key=lambda member: (member.get("source_priority", 100), member.get("source_id", ""), member.get("record_key", "")))
        selected = available[0]
        distinct = {member.get("normalized", {}).get(attribute_id) for member in available}
        if attribute.get("block_if_different") and len(distinct) > 1:
            conflicts.append({"attribute_id": attribute_id, "type": "critical_attribute_conflict"})
        result[attribute_id] = {
            "value": selected.get("canonical_attributes", {}).get(attribute_id, selected.get("attributes", {}).get(attribute_id)),
            "provenance": {
                "strategy": "dictionary" if attribute_id in selected.get("dictionary_hits", []) else strategy,
                "source_id": selected.get("source_id"),
                "record_key": selected.get("record_key"),
                "source_revision": selected.get("source_revision"),
            },
        }
    return result, conflicts
