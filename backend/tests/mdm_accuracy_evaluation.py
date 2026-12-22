"""Evaluación reproducible contra pares sintéticos etiquetados manualmente."""

from __future__ import annotations

from statistics import median
from importlib.metadata import PackageNotFoundError, distribution
import sys
from pathlib import Path
from time import perf_counter

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.consolidation import mdm as mdm_service
from backend.services.consolidation.mdm import evaluate_labeled_candidate_pairs, generate_candidates, prepare_records


CASES = [
    ("exact", {"reference": "AX-100", "manufacturer": "ACME", "description": "Filtro sintético x001", "diameter": 10},
     {"reference": "AX-100", "manufacturer": "ACME", "description": "Filtro sintético x001", "diameter": 10}, True),
    ("normalized", {"reference": " 0007-AB ", "manufacturer": "ACME", "description": "Filtro aceite sintético x002", "diameter": 12},
     {"reference": "0007-ab", "manufacturer": " acme ", "description": "Filtro aceite sintético x002", "diameter": 12}, True),
    ("transcription", {"reference": "BRG-30", "manufacturer": "ACME", "description": "Rodamiento posterior x003", "diameter": 30},
     {"reference": "BRG-3O", "manufacturer": "ACME", "description": "Rodamiento posterior x003", "diameter": 30}, True),
    ("multilingual", {"reference": "PL-44", "manufacturer": "MECA", "description": "Filtér à huile spécial x004", "diameter": 44},
     {"reference": "PL-44", "manufacturer": "MECA", "description": "Filter a huile special x004", "diameter": 44}, True),
    ("composite_key", {"reference": "M-200", "manufacturer": "FAB-1", "description": "Bomba agua x005", "diameter": 20},
     {"reference": "M-200", "manufacturer": "FAB-1", "description": "Bomba agua x005", "diameter": 20}, True),
    ("similar_reference", {"reference": "FILTER-20", "manufacturer": "ACME", "description": "Filtro hidráulico 20 micron x006", "diameter": 20},
     {"reference": "FILTER-200", "manufacturer": "ACME", "description": "Filtro hidráulico 20 micron x006", "diameter": 20}, False),
    ("leading_zeroes", {"reference": "000123", "manufacturer": "ACME", "description": "Código con ceros x007", "diameter": 12},
     {"reference": "123", "manufacturer": "ACME", "description": "Código con ceros x007", "diameter": 12}, False),
    ("technical_contradiction", {"reference": "PMP-480", "manufacturer": "ACME", "description": "Bomba industrial x008", "diameter": 40},
     {"reference": "PMP-480", "manufacturer": "ACME", "description": "Bomba industrial x008", "diameter": 48}, False),
    ("manufacturer_contradiction", {"reference": "ZX-1", "manufacturer": "FAB-A", "description": "Sensor presión x009", "diameter": 10},
     {"reference": "ZX-1", "manufacturer": "FAB-B", "description": "Sensor presión x009", "diameter": 10}, False),
    ("commercial_equivalence", {"reference": "ALT-1", "manufacturer": "ACME", "description": "Kit espejo lateral x010", "diameter": 15},
     {"reference": "ALT-2", "manufacturer": "ACME", "description": "Kit espejo lateral x010", "diameter": 15}, False),
    ("missing_key", {"reference": None, "manufacturer": "ACME", "description": "Pastilla freno sintética x011", "diameter": 11},
     {"reference": "BRK-11", "manufacturer": "ACME", "description": "Pastilla freno sintética x011", "diameter": 11}, False),
]

EXTENDED_PRODUCT_CASES = [
    ("long_reference_typo", {"reference": "GENERIC-12345", "manufacturer": "ACME", "description": "Bomba industrial", "diameter": 40, "voltage": 12, "position": "central"},
     {"reference": "GENERIC-1234S", "manufacturer": "ACME", "description": "Bomba industrial", "diameter": 40, "voltage": 12, "position": "central"}, True),
    ("short_code_collision", {"reference": "AB1", "manufacturer": "ACME", "description": "Sensor presión", "diameter": 10, "voltage": 12, "position": "central"},
     {"reference": "AB2", "manufacturer": "ACME", "description": "Sensor presión", "diameter": 10, "voltage": 12, "position": "central"}, False),
    ("significant_suffix", {"reference": "FILTER-20", "manufacturer": "ACME", "description": "Filtro hidráulico", "diameter": 20, "voltage": 12, "position": "central"},
     {"reference": "FILTER-200", "manufacturer": "ACME", "description": "Filtro hidráulico", "diameter": 20, "voltage": 12, "position": "central"}, False),
    ("significant_suffix_same_length", {"reference": "FILTER-201", "manufacturer": "ACME", "description": "Filtro hidráulico", "diameter": 20, "voltage": 12, "position": "central"},
     {"reference": "FILTER-202", "manufacturer": "ACME", "description": "Filtro hidráulico", "diameter": 20, "voltage": 12, "position": "central"}, False),
    ("leading_zeroes_distinct", {"reference": "000123", "manufacturer": "ACME", "description": "Código de repuesto", "diameter": 12, "voltage": 12, "position": "central"},
     {"reference": "123", "manufacturer": "ACME", "description": "Código de repuesto", "diameter": 12, "voltage": 12, "position": "central"}, False),
    ("voltage_conflict", {"reference": "LAMP-120", "manufacturer": "ACME", "description": "Lámpara LED", "diameter": 10, "voltage": 12, "position": "front"},
     {"reference": "LAMP-120", "manufacturer": "ACME", "description": "Lámpara LED", "diameter": 10, "voltage": 24, "position": "front"}, False),
    ("position_conflict", {"reference": "MIRROR-77", "manufacturer": "ACME", "description": "Espejo lateral", "diameter": 15, "voltage": 12, "position": "left"},
     {"reference": "MIRROR-77", "manufacturer": "ACME", "description": "Espejo lateral", "diameter": 15, "voltage": 12, "position": "right"}, False),
    ("commercial_equivalence", {"reference": "ALT-100", "manufacturer": "ACME", "description": "Filtro compatible", "diameter": 20, "voltage": 12, "position": "central"},
     {"reference": "ALT-200", "manufacturer": "ACME", "description": "Filtro compatible", "diameter": 20, "voltage": 12, "position": "central"}, False),
    ("oem_reference_relation", {"reference": "OEM-321", "manufacturer": "OEMCO", "description": "Pastilla freno", "diameter": 18, "voltage": 12, "position": "front"},
     {"reference": "DIST-654", "manufacturer": "DISTCO", "description": "Pastilla freno compatible", "diameter": 18, "voltage": 12, "position": "front"}, False),
    ("bilingual_duplicate", {"reference": "KIT-44001", "manufacturer": "MECA", "description": "Filtro de aceite", "diameter": 44, "voltage": 12, "position": "central"},
     {"reference": "KIT-44001", "manufacturer": "MECA", "description": "Oil filter", "diameter": 44, "voltage": 12, "position": "central"}, True),
    ("diameter_conflict", {"reference": "SEAL-9001", "manufacturer": "ACME", "description": "Retén industrial", "diameter": 30, "voltage": 12, "position": "central"},
     {"reference": "SEAL-9001", "manufacturer": "ACME", "description": "Retén industrial", "diameter": 40, "voltage": 12, "position": "central"}, False),
    ("missing_reference", {"reference": None, "manufacturer": "ACME", "description": "Válvula hidráulica", "diameter": 22, "voltage": 12, "position": "central"},
     {"reference": None, "manufacturer": "ACME", "description": "Válvula hidráulica", "diameter": 22, "voltage": 12, "position": "central"}, False),
    ("long_code_typo_duplicate", {"reference": "REF-771234565", "manufacturer": "MECA", "description": "Rodamiento cónico", "diameter": 33, "voltage": 12, "position": "rear"},
     {"reference": "REF-77123456S", "manufacturer": "MECA", "description": "Rodamiento cónico", "diameter": 33, "voltage": 12, "position": "rear"}, True),
    ("manufacturer_conflict", {"reference": "SENSOR-31", "manufacturer": "FAB-A", "description": "Sensor temperatura", "diameter": 8, "voltage": 12, "position": "central"},
     {"reference": "SENSOR-31", "manufacturer": "FAB-B", "description": "Sensor temperatura", "diameter": 8, "voltage": 12, "position": "central"}, False),
    ("substitution_not_identity", {"reference": "BEARING-OLD", "manufacturer": "ACME", "description": "Rodamiento anterior", "diameter": 26, "voltage": 12, "position": "rear"},
     {"reference": "BEARING-NEW", "manufacturer": "ACME", "description": "Rodamiento sustituto", "diameter": 26, "voltage": 12, "position": "rear"}, False),
]

SUPPLIER_CASES = [
    ("tax_id_exact", {"tax_id": "900-123-456", "name": "Repuestos Andinos SAS", "country": "CO"},
     {"tax_id": "900-123-456", "name": "Repuestos Andinos SAS", "country": "CO"}, True),
    ("tax_id_formatting", {"tax_id": "800.123.456-7", "name": "Comercial Motor Ltda", "country": "CO"},
     {"tax_id": "8001234567", "name": "Comercial Motor Ltda.", "country": "CO"}, True),
    ("legal_name_typo", {"tax_id": "901-555-001", "name": "Importadora del Norte", "country": "CO"},
     {"tax_id": "901-555-001", "name": "Importadora del Nrote", "country": "CO"}, True),
    ("verified_alias_same_registration", {"tax_id": "830-777-002", "name": "Distribuciones Globales", "country": "CO"},
     {"tax_id": "830-777-002", "name": "Global Parts Trading", "country": "CO"}, True),
    ("same_name_different_tax_id", {"tax_id": "900-111-100", "name": "Suministros del Valle", "country": "CO"},
     {"tax_id": "900-111-101", "name": "Suministros del Valle", "country": "CO"}, False),
    ("tax_id_contradiction", {"tax_id": "901-222-333", "name": "Motores Industriales", "country": "CO"},
     {"tax_id": "901-222-334", "name": "Motores Industriales", "country": "CO"}, False),
    ("country_conflict", {"tax_id": "MXA-445-10", "name": "Autopartes Central", "country": "MX"},
     {"tax_id": "MXA-445-10", "name": "Autopartes Central", "country": "CO"}, False),
    ("missing_tax_identifier", {"tax_id": None, "name": "Proveedor sin registro", "country": "CO"},
     {"tax_id": None, "name": "Proveedor sin registro", "country": "CO"}, False),
    ("similar_tax_ids", {"tax_id": "TAX-77881", "name": "Piezas del Caribe", "country": "CO"},
     {"tax_id": "TAX-77818", "name": "Piezas del Caribe", "country": "CO"}, False),
    ("multilingual_name_same_id", {"tax_id": "901-444-555", "name": "Rodamientos y Sellos", "country": "CO"},
     {"tax_id": "901-444-555", "name": "Bearings and Seals", "country": "CO"}, True),
]

CUSTOMER_CASES = [
    ("customer_exact_identifier", {"tax_id": "CC-100-200", "name": "Taller El Roble", "country": "CO"},
     {"tax_id": "CC-100-200", "name": "Taller El Roble", "country": "CO"}, True),
    ("customer_identifier_formatting", {"tax_id": "901.234.567-8", "name": "Distribuidora del Sur SAS", "country": "CO"},
     {"tax_id": "9012345678", "name": "Distribuidora del Sur S.A.S.", "country": "CO"}, True),
    ("customer_name_alias_same_id", {"tax_id": "NIT-800-111", "name": "Comercializadora Andina", "country": "CO"},
     {"tax_id": "NIT-800-111", "name": "Andina Comercial", "country": "CO"}, True),
    ("customer_same_name_distinct_id", {"tax_id": "CC-111-001", "name": "Juan Pérez", "country": "CO"},
     {"tax_id": "CC-111-002", "name": "Juan Perez", "country": "CO"}, False),
    ("customer_tax_id_typo", {"tax_id": "NIT-900-100", "name": "Autopartes del Valle", "country": "CO"},
     {"tax_id": "NIT-900-101", "name": "Autopartes del Valle", "country": "CO"}, False),
    ("customer_country_conflict", {"tax_id": "TAX-77-88", "name": "Central Parts", "country": "MX"},
     {"tax_id": "TAX-77-88", "name": "Central Parts", "country": "CO"}, False),
    ("customer_missing_identifier_ambiguous", {"tax_id": None, "name": "Repuestos La Estrella", "country": "CO"},
     {"tax_id": None, "name": "Repuestos Estrella", "country": "CO"}, None),
    ("customer_multilingual_same_id", {"tax_id": "CO-556-901", "name": "Rodamientos y Sellos", "country": "CO"},
     {"tax_id": "CO-556-901", "name": "Bearings and Seals", "country": "CO"}, True),
]

BRAND_CASES = [
    ("brand_exact_code", {"manufacturer": "FAB-A", "brand_code": "BR-100", "brand_name": "Mecánica Norte"},
     {"manufacturer": "FAB-A", "brand_code": "BR-100", "brand_name": "Mecánica Norte"}, True),
    ("brand_name_formatting", {"manufacturer": "FAB-B", "brand_code": "M-200", "brand_name": "Motores del Pacífico"},
     {"manufacturer": "FAB-B", "brand_code": "M-200", "brand_name": "Motores Del Pacifico"}, True),
    ("brand_alias_same_codes", {"manufacturer": "FAB-C", "brand_code": "C-300", "brand_name": "Global Parts"},
     {"manufacturer": "FAB-C", "brand_code": "C-300", "brand_name": "Global Automotive Parts"}, True),
    ("brand_similar_name_distinct_code", {"manufacturer": "FAB-D", "brand_code": "D-401", "brand_name": "Acme Filters"},
     {"manufacturer": "FAB-D", "brand_code": "D-402", "brand_name": "Acme Filter"}, False),
    ("brand_same_code_different_maker", {"manufacturer": "FAB-E", "brand_code": "E-500", "brand_name": "Prime"},
     {"manufacturer": "FAB-F", "brand_code": "E-500", "brand_name": "Prime"}, False),
    ("brand_distinct_short_codes", {"manufacturer": "FAB-G", "brand_code": "AB1", "brand_name": "SensorPro"},
     {"manufacturer": "FAB-G", "brand_code": "AB2", "brand_name": "SensorPro"}, False),
    ("brand_missing_maker_ambiguous", {"manufacturer": None, "brand_code": "X-700", "brand_name": "Industrial Select"},
     {"manufacturer": None, "brand_code": "X-700", "brand_name": "Industrial Select"}, None),
    ("brand_equivalent_not_identity", {"manufacturer": "FAB-H", "brand_code": "H-801", "brand_name": "RoadMax"},
     {"manufacturer": "FAB-I", "brand_code": "I-802", "brand_name": "RoadMax Compatible"}, False),
    ("brand_bilingual_same_code", {"manufacturer": "FAB-J", "brand_code": "J-900", "brand_name": "Filtro Andino"},
     {"manufacturer": "FAB-J", "brand_code": "J-900", "brand_name": "Andean Filter"}, True),
]

EXPECTED_CRITICAL_CONTRADICTION_CASES = {
    "products": {"voltage_conflict", "position_conflict", "diameter_conflict", "manufacturer_conflict"},
    "suppliers": {"same_name_different_tax_id", "tax_id_contradiction", "country_conflict", "similar_tax_ids"},
    "customers": {"customer_same_name_distinct_id", "customer_tax_id_typo", "customer_country_conflict"},
    "brands_and_manufacturers": {
        "brand_similar_name_distinct_code", "brand_same_code_different_maker",
        "brand_distinct_short_codes", "brand_equivalent_not_identity",
    },
}


def _attributes(strategy: str, reference_comparison: str = "text_similarity") -> list[dict]:
    strategies = [strategy] if strategy != "union" else ["exact", "prefix", "tokens", "ngrams"]
    return [
        {"attribute_id": "reference", "name": "Referencia", "data_type": "reference", "required": True,
         "business_key": True, "weight": 3, "comparison": reference_comparison, "threshold": 0.7,
         "blocking": True, "blocking_strategies": strategies, "block_if_different": False,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "manufacturer", "name": "Fabricante", "data_type": "text", "required": True,
         "business_key": True, "weight": 2, "comparison": "normalized", "threshold": 1,
         "blocking": True, "blocking_strategies": strategies, "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "description", "name": "Descripción", "data_type": "text", "required": False,
         "business_key": False, "weight": 1, "comparison": "text_similarity", "threshold": 0.5,
         "blocking": True, "blocking_strategies": strategies, "block_if_different": False,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold", "accent_fold"],
         "numeric_tolerance": 0, "survivorship": "most_complete"},
        {"attribute_id": "diameter", "name": "Diámetro", "data_type": "number", "required": False,
         "business_key": False, "weight": 2, "comparison": "numeric_tolerance", "threshold": 1,
         "blocking": True, "blocking_strategies": strategies, "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
    ]


def _labelled_records(cases, attributes: list[dict]):
    left_rows = [{"record_id": f"L-{case[0]}", **case[1]} for case in cases]
    right_rows = [{"record_id": f"R-{case[0]}", **case[2]} for case in cases]
    mapped_fields = {attribute["attribute_id"]: attribute["attribute_id"] for attribute in attributes}
    records = []
    for source_id, rows in (("source-a", left_rows), ("source-b", right_rows)):
        frame = pd.DataFrame(rows)
        mapping = {"source_id": source_id, "priority": 10, "record_key_columns": ["record_id"],
                   "attributes": mapped_fields}
        records.extend(prepare_records(
            mapping, frame, attributes, source_name=source_id, source_revision="eval-r1",
            source_fingerprint=f"eval-{source_id}", source_updated_at="2026-01-01T00:00:00Z",
        ))

    labelled_records = [
        (record["source_id"], record["record_key"], record["row_number"])
        for record in records
    ]
    labels = {}
    case_by_identity = {}
    ambiguous_pairs = set()
    for index, left_record in enumerate(labelled_records):
        left_identity = (left_record[0], left_record[1])
        case_by_identity[left_identity] = cases[int(left_record[2])][0]
        for right_record in labelled_records[index + 1:]:
            right_identity = (right_record[0], right_record[1])
            pair = tuple(sorted((left_identity, right_identity)))
            same_entity_case = left_record[2] == right_record[2] and left_record[0] != right_record[0]
            if same_entity_case and cases[int(left_record[2])][3] is None:
                ambiguous_pairs.add(pair)
            else:
                labels[pair] = bool(cases[int(left_record[2])][3]) if same_entity_case else False
    expected_pairs = len(labelled_records) * (len(labelled_records) - 1) // 2
    expected_positives = sum(case[3] is True for case in cases)
    expected_ambiguous = sum(case[3] is None for case in cases)
    if len(labels) + len(ambiguous_pairs) != expected_pairs or sum(labels.values()) != expected_positives \
            or len(ambiguous_pairs) != expected_ambiguous:
        raise RuntimeError("El conjunto sintético no etiquetó o clasificó como ambiguos todos los pares esperados.")
    return records, labels, case_by_identity, ambiguous_pairs


def _labelled_product_records(attributes: list[dict]):
    return _labelled_records(CASES, attributes)


def _extended_product_attributes() -> list[dict]:
    attributes = _attributes("union", "reference_similarity")
    attributes[0]["weight"] = 4
    attributes.extend([
        {"attribute_id": "voltage", "name": "Voltaje", "data_type": "number", "required": False,
         "business_key": False, "weight": 2, "comparison": "numeric_tolerance", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip"], "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "position", "name": "Posición", "data_type": "text", "required": False,
         "business_key": False, "weight": 2, "comparison": "normalized", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "casefold"], "numeric_tolerance": 0, "survivorship": "source_priority"},
    ])
    return attributes


def _supplier_attributes() -> list[dict]:
    return [
        {"attribute_id": "tax_id", "name": "Identificación fiscal", "data_type": "reference", "required": True,
         "business_key": True, "weight": 7, "comparison": "exact", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "remove_punctuation", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "name", "name": "Razón social", "data_type": "text", "required": True,
         "business_key": False, "weight": 2, "comparison": "text_similarity", "threshold": 0.65,
         "blocking": True, "blocking_strategies": ["tokens", "prefix", "ngrams"], "block_if_different": False,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold", "accent_fold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "country", "name": "País de registro", "data_type": "text", "required": False,
         "business_key": False, "weight": 1, "comparison": "normalized", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
    ]


def _customer_attributes() -> list[dict]:
    attributes = _supplier_attributes()
    attributes[1]["name"] = "Nombre del cliente"
    return attributes


def _brand_attributes() -> list[dict]:
    return [
        {"attribute_id": "manufacturer", "name": "Fabricante", "data_type": "reference", "required": True,
         "business_key": True, "weight": 4, "comparison": "exact", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "brand_code", "name": "Código de marca", "data_type": "reference", "required": True,
         "business_key": True, "weight": 4, "comparison": "reference_similarity", "threshold": 1,
         "blocking": True, "blocking_strategies": ["exact", "prefix"], "block_if_different": True,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"],
         "numeric_tolerance": 0, "survivorship": "source_priority"},
        {"attribute_id": "brand_name", "name": "Nombre comercial", "data_type": "text", "required": False,
         "business_key": False, "weight": 2, "comparison": "text_similarity", "threshold": 0.6,
         "blocking": True, "blocking_strategies": ["tokens", "prefix", "ngrams"], "block_if_different": False,
         "normalization": ["unicode_nfkc", "strip", "collapse_whitespace", "casefold", "accent_fold"],
         "numeric_tolerance": 0, "survivorship": "most_complete"},
    ]


def _run_extended_scenario(name: str, cases, attributes: list[dict], split: str) -> dict:
    records, labels, case_by_identity, ambiguous_pairs = _labelled_records(cases, attributes)
    durations = []
    result = None
    for _ in range(3):
        started = perf_counter()
        result = generate_candidates(
            records, attributes, review_threshold=0.55, match_threshold=0.9,
            max_candidates=10_000, max_block_size=200, max_comparisons=100_000,
        )
        durations.append((perf_counter() - started) * 1000)
    threshold_metrics = {
        str(threshold): evaluate_labeled_candidate_pairs(result["candidates"], labels, suggestion_threshold=threshold)
        for threshold in (0.55, 0.75, 0.9)
    }
    candidates_by_pair = {
        tuple(sorted(((candidate["left"]["source_id"], candidate["left"]["record_key"]),
                      (candidate["right"]["source_id"], candidate["right"]["record_key"])))): candidate
        for candidate in result["candidates"]
    }
    ambiguous_candidates = [
        {"case": case_by_identity[pair[0]], "score": candidates_by_pair[pair]["score"],
         "status": candidates_by_pair[pair]["status"],
         "recommendation": candidates_by_pair[pair]["recommendation"]}
        for pair in sorted(ambiguous_pairs) if pair in candidates_by_pair
    ]
    expected_critical_cases = EXPECTED_CRITICAL_CONTRADICTION_CASES.get(name, set()) & {
        case[0] for case in cases
    }
    detected_critical_cases = set()
    blocked_critical_cases = set()
    for pair, candidate in candidates_by_pair.items():
        left_case, right_case = case_by_identity[pair[0]], case_by_identity[pair[1]]
        if left_case == right_case and left_case in expected_critical_cases and candidate["contradictions"]:
            detected_critical_cases.add(left_case)
            if candidate["status"] == "blocked":
                blocked_critical_cases.add(left_case)
    false_negatives = []
    for pair, is_match in labels.items():
        if not is_match:
            continue
        candidate = candidates_by_pair.get(pair)
        if candidate is None:
            reason = "not_generated_by_blocking"
        elif candidate["status"] == "blocked" or candidate["recommendation"] == "insufficient_key_data":
            reason = "blocked_or_insufficient_identity_data"
        elif candidate["score"] < 0.75:
            reason = "score_below_threshold"
        else:
            continue
        false_negatives.append({
            "left_case": case_by_identity[pair[0]], "right_case": case_by_identity[pair[1]],
            "reason": reason, "score": candidate["score"] if candidate else None,
            "blocking_evidence": candidate["blocking_evidence"] if candidate else [],
            "missing_attributes": candidate["missing_attributes"] if candidate else [],
            "contradictions": candidate["contradictions"] if candidate else [],
        })
    false_positives = []
    for pair, candidate in candidates_by_pair.items():
        if (labels.get(pair) is False and candidate["status"] != "blocked"
                and candidate["recommendation"] != "insufficient_key_data" and candidate["score"] >= 0.75):
            false_positives.append({
                "left_case": case_by_identity[pair[0]], "right_case": case_by_identity[pair[1]],
                "score": candidate["score"], "blocking_evidence": candidate["blocking_evidence"],
                "contradictions": candidate["contradictions"],
            })
    return {
        "domain": name, "split": split, "records": len(records), "labelled_pairs": len(labels),
        "ambiguous_pairs": len(ambiguous_pairs),
        "labelled_matches": sum(labels.values()), "candidate_pairs_scored": result["metrics"]["candidate_pairs_scored"],
        "candidate_search_complete": result["metrics"]["candidate_search_complete"],
        "candidate_generation_recall_at_0_75": threshold_metrics["0.75"]["candidate_generation_recall"],
        "threshold_metrics": threshold_metrics,
        "ambiguous_candidates_generated": len(ambiguous_candidates),
        "ambiguous_candidates_pending_human_review": sum(item["status"] == "pending" for item in ambiguous_candidates),
        "ambiguous_candidates": ambiguous_candidates,
        "all_candidates_require_human_decision": True,
        "false_positives_at_0_75": false_positives,
        "false_negatives_at_0_75": false_negatives,
        "critical_contradiction_cases_expected": sorted(expected_critical_cases),
        "critical_contradiction_cases_detected": sorted(detected_critical_cases),
        "critical_contradiction_cases_blocked": sorted(blocked_critical_cases),
        "critical_contradiction_cases_not_detected": sorted(expected_critical_cases - detected_critical_cases),
        "median_scoring_ms": round(median(durations), 3),
        "unblocked_critical_contradictions": sum(
            bool(candidate["contradictions"]) and candidate["status"] != "blocked"
            for candidate in result["candidates"]
        ),
        "scores_are_probabilities": False,
    }


def run_expanded_evaluation() -> list[dict]:
    product_attributes = _extended_product_attributes()
    supplier_attributes = _supplier_attributes()
    customer_attributes = _customer_attributes()
    brand_attributes = _brand_attributes()
    # Las particiones se fijan antes de medir; este harness no ajusta parámetros con desarrollo ni holdout.
    return [
        _run_extended_scenario("products", EXTENDED_PRODUCT_CASES[:7], product_attributes, "development"),
        _run_extended_scenario("products", EXTENDED_PRODUCT_CASES[7:], product_attributes, "held_out"),
        _run_extended_scenario("suppliers", SUPPLIER_CASES[:5], supplier_attributes, "development"),
        _run_extended_scenario("suppliers", SUPPLIER_CASES[5:], supplier_attributes, "held_out"),
        _run_extended_scenario("customers", CUSTOMER_CASES[:4], customer_attributes, "development"),
        _run_extended_scenario("customers", CUSTOMER_CASES[4:], customer_attributes, "held_out"),
        _run_extended_scenario("brands_and_manufacturers", BRAND_CASES[:4], brand_attributes, "development"),
        _run_extended_scenario("brands_and_manufacturers", BRAND_CASES[4:], brand_attributes, "held_out"),
    ]


def run_rapidfuzz_evaluation() -> dict:
    try:
        from rapidfuzz import fuzz
        package = distribution("rapidfuzz")
    except (PackageNotFoundError, ImportError):
        return {"available": False, "reason": "RapidFuzz no está instalado en este intérprete."}

    baseline = run_evaluation()
    original_matcher = mdm_service.SequenceMatcher

    class RapidFuzzMatcher:
        def __init__(self, _unused, left: str, right: str, **_kwargs):
            self.left = left
            self.right = right

        def ratio(self) -> float:
            return fuzz.ratio(self.left, self.right) / 100

    try:
        mdm_service.SequenceMatcher = RapidFuzzMatcher
        alternative = run_evaluation()
    finally:
        mdm_service.SequenceMatcher = original_matcher

    baseline_by_strategy = {
        (item["name"], item["reference_comparison"]): item for item in baseline["strategies"]
    }
    equivalent = all(
        baseline_by_strategy[(item["name"], item["reference_comparison"])]["threshold_metrics"] == item["threshold_metrics"]
        and baseline_by_strategy[(item["name"], item["reference_comparison"])]["candidate_pairs_scored"] == item["candidate_pairs_scored"]
        for item in alternative["strategies"]
    )
    package_size = sum(
        (package.locate_file(file).stat().st_size for file in (package.files or [])
         if package.locate_file(file).is_file()),
        0,
    )
    return {
        "available": True, "version": package.version, "python": sys.version.split()[0],
        "semantic_metrics_equivalent": equivalent,
        "sequence_matcher_median_ms": median(item["median_blocking_and_scoring_ms"] for item in baseline["strategies"]),
        "rapidfuzz_median_ms": median(item["median_blocking_and_scoring_ms"] for item in alternative["strategies"]),
        "installed_distribution_bytes": package_size,
        "production_dependency_added": False,
        "note": "Component substitute benchmark on the labeled pair suite; no production adapter or Docker image was changed.",
    }


def run_evaluation(repetitions: int = 3) -> dict:
    report = {"repetitions": repetitions, "labels_authored_independently_of_matcher": True, "strategies": []}
    for comparison_mode in ("text_similarity", "reference_similarity"):
        for strategy in ("exact", "prefix", "tokens", "ngrams", "union"):
            attributes = _attributes(strategy, comparison_mode)
            records, labels, case_by_identity, _ambiguous_pairs = _labelled_product_records(attributes)
            durations = []
            final_result = None
            for _ in range(repetitions):
                started = perf_counter()
                final_result = generate_candidates(
                    records, attributes, review_threshold=0.55, match_threshold=0.9,
                    max_candidates=10_000, max_block_size=200, max_comparisons=100_000,
                )
                durations.append((perf_counter() - started) * 1000)
            thresholds = {
                str(threshold): evaluate_labeled_candidate_pairs(
                    final_result["candidates"], labels, suggestion_threshold=threshold,
                ) for threshold in (0.55, 0.75, 0.9)
            }
            false_positives = []
            for candidate in final_result["candidates"]:
                identities = tuple(sorted((
                    (candidate["left"]["source_id"], candidate["left"]["record_key"]),
                    (candidate["right"]["source_id"], candidate["right"]["record_key"]),
                )))
                if (labels.get(identities) is False and candidate["status"] != "blocked"
                        and candidate["recommendation"] != "insufficient_key_data" and candidate["score"] >= 0.75):
                    false_positives.append({
                        "left_case": case_by_identity[identities[0]],
                        "right_case": case_by_identity[identities[1]],
                        "score": candidate["score"],
                        "blocking_evidence": candidate["blocking_evidence"],
                        "left_attributes": candidate["left"]["attributes"],
                        "right_attributes": candidate["right"]["attributes"],
                        "contradictions": candidate["contradictions"],
                    })
            report["strategies"].append({
                "name": strategy, "reference_comparison": comparison_mode,
                "median_blocking_and_scoring_ms": round(median(durations), 3),
                "candidate_pairs_scored": final_result["metrics"]["candidate_pairs_scored"],
                "oversized_blocks_skipped": final_result["metrics"]["oversized_blocks_skipped"],
                "candidate_search_complete": final_result["metrics"]["candidate_search_complete"],
                "threshold_metrics": thresholds,
                "false_positives_at_0_75": false_positives,
            })
    return report


if __name__ == "__main__":
    result = run_evaluation()
    print(f"Repeticiones={result['repetitions']}; positivos=5; negativos=226; etiquetas exhaustivas={result['labels_authored_independently_of_matcher']}")
    for strategy in result["strategies"]:
        metrics = strategy["threshold_metrics"]
        threshold_report = " | ".join(
            f"{threshold}:P={metrics[threshold]['suggestion_precision']},R={metrics[threshold]['suggestion_recall']},"
            f"F1={metrics[threshold]['suggestion_f1']},FP={metrics[threshold]['false_positive_count']}"
            for threshold in ("0.55", "0.75", "0.9")
        )
        print(
            f"{strategy['name']}: mediana={strategy['median_blocking_and_scoring_ms']}ms; "
            f"pares_scored={strategy['candidate_pairs_scored']}; "
            f"cobertura_completa={strategy['candidate_search_complete']}; "
            f"candidate_recall={metrics['0.75']['candidate_generation_recall']}; "
            f"FN={metrics['0.75']['false_negative_suggestion_count']}; {threshold_report}"
        )
        print(f"  Comparación de referencia: {strategy['reference_comparison']}")
        if strategy["name"] in {"exact", "union"}:
            for candidate in strategy["false_positives_at_0_75"]:
                print(
                    f"  FP {candidate['left_case']} <-> {candidate['right_case']}: score={candidate['score']}; "
                    f"blocking={candidate['blocking_evidence']}; contradictions={candidate['contradictions']}"
                )
    expanded = run_expanded_evaluation()
    print("Conjunto extendido manual; development y holdout fijados antes de medir, sin ajuste de parámetros:")
    for scenario in expanded:
        high = scenario["threshold_metrics"]["0.75"]
        print(
            f"  {scenario['domain']} {scenario['split']}: registros={scenario['records']}; "
            f"pares_etiquetados={scenario['labelled_pairs']}; ambiguos={scenario['ambiguous_pairs']}; "
            f"positivos={scenario['labelled_matches']}; "
            f"precision={high['suggestion_precision']}; recall={high['suggestion_recall']}; "
            f"F1={high['suggestion_f1']}; candidate_recall={scenario['candidate_generation_recall_at_0_75']}; "
            f"FP={high['false_positive_count']}; FN={high['false_negative_suggestion_count']}; "
            f"coverage_complete={scenario['candidate_search_complete']}; "
            f"critical_conflicts_unblocked={scenario['unblocked_critical_contradictions']}; "
            f"critical_detected/expected={len(scenario['critical_contradiction_cases_detected'])}/"
            f"{len(scenario['critical_contradiction_cases_expected'])}; "
            f"critical_missing={scenario['critical_contradiction_cases_not_detected']}; "
            f"ambiguous_pending_review={scenario['ambiguous_candidates_pending_human_review']}/"
            f"{scenario['ambiguous_pairs']}"
        )
        for false_negative in scenario["false_negatives_at_0_75"]:
            print(
                f"    FN {false_negative['left_case']} <-> {false_negative['right_case']}: "
                f"{false_negative['reason']}; score={false_negative['score']}; "
                f"missing={false_negative['missing_attributes']}"
            )
        for false_positive in scenario["false_positives_at_0_75"]:
            print(
                f"    FP {false_positive['left_case']} <-> {false_positive['right_case']}: "
                f"score={false_positive['score']}; contradictions={false_positive['contradictions']}"
            )
    rapidfuzz = run_rapidfuzz_evaluation()
    print(f"RapidFuzz aislado: {rapidfuzz}")