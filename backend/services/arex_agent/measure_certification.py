"""Independent, deliberately narrow reconciliation for temporary AREX measures."""

from __future__ import annotations

import ast
from decimal import Decimal, InvalidOperation, localcontext
import json
from typing import Any

import numpy as np
import pandas as pd


MAX_CERTIFICATION_ROWS = 250_000
_ABS_TOLERANCE = Decimal("0.000000001")
_REL_TOLERANCE = Decimal("0.000000001")


class _CannotCertify(ValueError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if _is_missing(value) or isinstance(value, (bool, np.bool_)):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise _CannotCertify("Un valor del resultado no se puede conciliar como número decimal.") from None
    if not result.is_finite():
        raise _CannotCertify("La conciliación encontró un valor numérico no finito.")
    return result


def _is_missing(value: Any) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        return False
    return isinstance(missing, (bool, np.bool_)) and bool(missing)


def _column_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id.upper() == "COL" and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return node.args[0].value
    raise _CannotCertify("La conciliación independiente solo admite agregaciones sobre una columna directa.")


def _same_number(expected: Decimal | None, observed: Any) -> bool:
    actual = _decimal(observed)
    if expected is None or actual is None:
        return expected is None and actual is None
    tolerance = max(_ABS_TOLERANCE, max(abs(expected), abs(actual)) * _REL_TOLERANCE)
    return abs(expected - actual) <= tolerance


def _group_key(value: Any) -> str:
    if _is_missing(value):
        value = None
    elif isinstance(value, np.generic):
        value = value.item()
    elif isinstance(value, pd.Timestamp):
        value = value.isoformat()
    return json.dumps([value], ensure_ascii=True, separators=(",", ":"), default=str)


def _evaluate_expression(
    node: ast.AST,
    frame: pd.DataFrame,
    measures: dict[str, dict],
    computed: dict[str, Decimal | None],
    visiting: set[str],
    source_id: str,
    checks: set[str],
) -> Decimal | None:
    if isinstance(node, ast.Constant):
        if type(node.value) in (int, float):
            value = _decimal(node.value)
            if value is None:
                raise _CannotCertify("La fórmula contiene una constante no numérica.")
            return value
        raise _CannotCertify("La conciliación no admite constantes no numéricas.")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _evaluate_expression(node.operand, frame, measures, computed, visiting, source_id, checks)
        if value is None:
            return None
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult)):
        left = _evaluate_expression(node.left, frame, measures, computed, visiting, source_id, checks)
        right = _evaluate_expression(node.right, frame, measures, computed, visiting, source_id, checks)
        if left is None or right is None:
            return None
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        return left * right
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        function = node.func.id.upper()
        if function == "MEASURE" and len(node.args) == 1 and isinstance(node.args[0], ast.Constant):
            identifier = node.args[0].value
            if not isinstance(identifier, str) or identifier not in measures:
                raise _CannotCertify("Una dependencia de la medida no está disponible para conciliación.")
            return _evaluate_measure(identifier, frame, measures, computed, visiting, source_id, checks)
        if function == "COUNT_ROWS" and not node.args:
            checks.add("aggregate_row_count")
            return Decimal(len(frame))
        if function in {"SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_DISTINCT"} and len(node.args) == 1:
            column = _column_name(node.args[0])
            if column not in frame.columns:
                raise _CannotCertify("Una columna necesaria ya no está disponible en la fuente.")
            values = frame[column].tolist()
            non_null = [value for value in values if not _is_missing(value)]
            if function == "COUNT":
                checks.add("aggregate_non_null_count")
                return Decimal(len(non_null))
            if function == "COUNT_DISTINCT":
                try:
                    distinct = {value for value in non_null}
                except TypeError:
                    raise _CannotCertify("La conciliación de conteos distintos requiere valores escalares hashables.") from None
                checks.add("aggregate_distinct_count")
                return Decimal(len(distinct))
            numbers = [_decimal(value) for value in non_null]
            if not numbers:
                return None
            checks.add("aggregate_values_independently_recomputed")
            if function == "SUM":
                return sum(numbers, Decimal(0))
            if function == "AVG":
                return sum(numbers, Decimal(0)) / Decimal(len(numbers))
            return min(numbers) if function == "MIN" else max(numbers)
        if function == "DIVIDE" and 2 <= len(node.args) <= 3:
            numerator = _evaluate_expression(node.args[0], frame, measures, computed, visiting, source_id, checks)
            denominator = _evaluate_expression(node.args[1], frame, measures, computed, visiting, source_id, checks)
            alternate = (_evaluate_expression(node.args[2], frame, measures, computed, visiting, source_id, checks)
                         if len(node.args) == 3 else None)
            if denominator is None or denominator == 0:
                if len(node.args) != 3:
                    raise _CannotCertify("El denominador es nulo o cero; el resultado queda sin certificar.")
                checks.add("zero_denominator_explicitly_handled")
                return alternate
            checks.add("denominator_nonzero_independently_verified")
            return None if numerator is None else numerator / denominator
    raise _CannotCertify("La fórmula utiliza una operación fuera del subconjunto de conciliación independiente.")


def _evaluate_measure(
    identifier: str,
    frame: pd.DataFrame,
    measures: dict[str, dict],
    computed: dict[str, Decimal | None],
    visiting: set[str],
    source_id: str,
    checks: set[str],
) -> Decimal | None:
    if identifier in computed:
        return computed[identifier]
    if identifier in visiting:
        raise _CannotCertify("Se detectó una dependencia circular durante la conciliación.")
    measure = measures.get(identifier)
    if measure is None or measure.get("source_id") != source_id:
        raise _CannotCertify("La medida o una dependencia utiliza otra granularidad/fuente.")
    visiting.add(identifier)
    for dependency in measure.get("dependencies", []):
        _evaluate_measure(dependency, frame, measures, computed, visiting, source_id, checks)
    try:
        value = _evaluate_expression(
            ast.parse(measure["expression"], mode="eval").body,
            frame, measures, computed, visiting, source_id, checks,
        )
    except (SyntaxError, TypeError, ValueError, ArithmeticError, OverflowError) as exc:
        if isinstance(exc, _CannotCertify):
            raise
        raise _CannotCertify("La expresión no se pudo conciliar de forma independiente.") from exc
    visiting.remove(identifier)
    computed[identifier] = value
    return value


def reconcile_temporary_measures(
    *,
    catalog: dict,
    query: dict,
    result: dict,
    source_frame: pd.DataFrame | None,
    proposed_measure_ids: list[str],
) -> dict[str, dict]:
    """Reconcile supported single-source scalar plans without invoking the analytics evaluator."""
    if not proposed_measure_ids:
        return {}
    measure_by_id = {item["measure_id"]: item for item in catalog.get("measures", [])}

    def rejected(reason: str) -> dict[str, dict]:
        return {
            identifier: {
                "calculation_status": "not_reconciled", "certification_status": "not_certified",
                "checks": [], "independent_value": None, "reason": reason,
            }
            for identifier in proposed_measure_ids
        }

    proposals = [measure_by_id.get(identifier) for identifier in proposed_measure_ids]
    if any(item is None for item in proposals):
        return rejected("No se pudo resolver cada medida temporal en el catálogo validado.")
    source_ids = {item["source_id"] for item in proposals if item}
    if len(source_ids) != 1:
        return rejected("La conciliación automática solo admite medidas de una fuente y granularidad.")
    source_id = next(iter(source_ids))
    if (not isinstance(source_frame, pd.DataFrame) or not source_frame.columns.is_unique
            or len(source_frame) > MAX_CERTIFICATION_ROWS):
        return rejected("La fuente no se pudo conciliar dentro del límite independiente de filas.")
    dimension_ids = query.get("dimension_ids") or []
    dimension_by_id = {item["dimension_id"]: item for item in catalog.get("dimensions", [])}
    dimensions = [dimension_by_id.get(identifier) for identifier in dimension_ids]
    grouped_dimension = dimensions[0] if len(dimensions) == 1 else None
    grouped_query = bool(
        grouped_dimension
        and grouped_dimension.get("source_id") == source_id
        and grouped_dimension.get("column") == grouped_dimension.get("key_column", grouped_dimension.get("column"))
        and grouped_dimension.get("column") in source_frame.columns
        and result.get("offset", query.get("offset", 0)) == 0
        and result.get("total_rows", 0) <= query.get("limit", 100)
    )
    if (query.get("fact_source_id") != source_id or (dimension_ids and not grouped_query) or query.get("filters")
            or query.get("time_context") or query.get("rolling_window") or query.get("share_scope")
            or query.get("drill_context") or query.get("include_subtotals")
            or query.get("offset", 0) != 0):
        return rejected("La conciliación requiere un total escalar o una agrupación simple de la misma fuente, sin filtros, períodos, relaciones ni subtotales.")
    if any(item.get("source_id") != source_id for item in measure_by_id.values()
           if item["measure_id"] in query.get("measure_ids", [])):
        return rejected("La consulta combina medidas de varias fuentes o granularidades.")
    for identifier in proposed_measure_ids:
        item = measure_by_id[identifier]
        if not (item.get("unit") or item.get("currency")):
            return rejected(f"La unidad o moneda de «{item['name']}» no está definida.")
    if not isinstance(result.get("totals"), dict):
        return rejected("El motor no devolvió totales para conciliar.")
    if grouped_query:
        if (result.get("total_rows") != len(result.get("records", []))
                or not result.get("records") or not grouped_dimension):
            return rejected("El motor no devolvió todas las filas de grupos requeridas para conciliar.")
    elif result.get("total_rows") != 1 or len(result.get("records", [])) != 1:
        return rejected("El motor no devolvió un único total escalar para conciliar.")
    engine_input_rows = (result.get("performance") or {}).get("input_rows")
    if engine_input_rows != len(source_frame):
        return rejected("El conteo de filas de origen no coincide con la entrada observada por el motor.")

    computed: dict[str, Decimal | None] = {}
    visiting: set[str] = set()
    certificates: dict[str, dict] = {}
    for identifier in proposed_measure_ids:
        measure = measure_by_id[identifier]
        checks = {
            "single_source_scalar_grain",
            "source_row_count",
            "engine_input_row_count",
            "relationships_not_used",
            "row_multiplication_excluded",
            "unit_currency_validated",
        }
        try:
            with localcontext() as context:
                context.prec = 50
                expected = _evaluate_measure(
                    identifier, source_frame, measure_by_id, computed, visiting, source_id, checks,
                )
            observed_total = result["totals"].get(measure["name"])
            if not _same_number(expected, observed_total):
                raise _CannotCertify("El total del motor no coincide con la conciliación independiente de filas.")
            if grouped_query:
                column = grouped_dimension["column"]
                expected_groups = {}
                try:
                    grouped_frames = source_frame.groupby(column, sort=False, dropna=False)
                    for key, group_frame in grouped_frames:
                        key = key[0] if isinstance(key, tuple) and len(key) == 1 else key
                        with localcontext() as context:
                            context.prec = 50
                            group_expected = _evaluate_measure(
                                identifier, group_frame, measure_by_id, {}, set(), source_id, checks,
                            )
                        expected_groups[_group_key(key)] = group_expected
                except (TypeError, ValueError) as exc:
                    raise _CannotCertify("No se pudieron agrupar los valores para la conciliación independiente.") from exc
                observed_groups = {}
                for row in result["records"]:
                    if grouped_dimension["name"] not in row:
                        raise _CannotCertify("El resultado no contiene la etiqueta de grupo esperada.")
                    key = _group_key(row[grouped_dimension["name"]])
                    if key in observed_groups:
                        raise _CannotCertify("El motor devolvió grupos duplicados.")
                    observed_groups[key] = row.get(measure["name"])
                if set(expected_groups) != set(observed_groups):
                    raise _CannotCertify("Los grupos del motor no coinciden con los grupos de la fuente.")
                if any(not _same_number(expected_groups[key], observed_groups[key]) for key in expected_groups):
                    raise _CannotCertify("Un total agrupado no coincide con la conciliación independiente.")
                group_values = [value for value in expected_groups.values() if value is not None]
                grouped_total = sum(group_values, Decimal(0)) if group_values else None
                if not _same_number(grouped_total, expected):
                    raise _CannotCertify("La suma independiente de los grupos no coincide con el total general.")
                checks.update({"same_source_grouping", "group_count_match", "group_values_recomputed_independently",
                               "group_total_matches_general_total"})
            else:
                observed_record = result["records"][0].get(measure["name"])
                if not _same_number(expected, observed_record):
                    raise _CannotCertify("El total del motor no coincide con la conciliación independiente de filas.")
            checks.add("independent_value_reconciliation")
            certificates[identifier] = {
                "calculation_status": "reconciled",
                "certification_status": "not_certified",
                "checks": sorted(checks),
                "independent_value": None if expected is None else str(expected),
                "source_rows": len(source_frame),
                "reason": "La definición empresarial temporal no tiene aprobación; el cálculo reconciliado no certifica su significado.",
            }
        except (ArithmeticError, InvalidOperation, TypeError, ValueError, KeyError) as exc:
            reason = str(exc) if isinstance(exc, _CannotCertify) else "La conciliación independiente no pudo completarse."
            certificates[identifier] = {
                "calculation_status": "not_reconciled", "certification_status": "not_certified",
                "checks": sorted(checks),
                "independent_value": None, "source_rows": len(source_frame), "reason": reason,
            }
    return certificates