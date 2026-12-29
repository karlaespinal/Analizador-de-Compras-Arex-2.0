"""Compilador/evaluador de expresiones analíticas declarativas sin código arbitrario."""

from __future__ import annotations

import ast
import operator
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re
from typing import Any

import numpy as np
import pandas as pd


class AnalyticsExpressionError(ValueError):
    """La expresión no pertenece al subconjunto analítico seguro."""


_AGGREGATES = {"SUM", "AVG", "MIN", "MAX", "COUNT", "COUNT_ROWS", "COUNT_DISTINCT", "MEDIAN"}
_SCALAR_FUNCTIONS = {"DIVIDE", "IF", "COALESCE", "ABS", "ROUND", "COL", "MEASURE"}
_BINARY: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}
_COMPARE: dict[type[ast.cmpop], Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def operation_capabilities() -> dict[str, list[str]]:
    """Return the operators that the validator and evaluator actually implement."""
    binary_names = {
        ast.Add: "add", ast.Sub: "subtract", ast.Mult: "multiply", ast.Div: "divide", ast.Mod: "modulo",
    }
    return {
        "aggregates": sorted(_AGGREGATES),
        "scalar_functions": sorted(_SCALAR_FUNCTIONS),
        "binary_operators": sorted(binary_names[operator] for operator in _BINARY),
    }


@lru_cache(maxsize=256)
def _parse_expression(expression: str) -> ast.Expression:
    return ast.parse(expression, mode="eval")


def _column_reference(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.upper() == "COL"
            and len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)):
        return node.args[0].value
    return None


def validate_expression(
    expression: str,
    columns: Iterable[str],
    measure_ids: Iterable[str] = (),
) -> dict[str, list[str]]:
    """Parse and validate the safe expression grammar; never evaluate Python source."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 2_000:
        raise AnalyticsExpressionError("La expresión es obligatoria y no puede superar 2.000 caracteres.")
    try:
        tree = _parse_expression(expression)
    except (SyntaxError, ValueError) as exc:
        raise AnalyticsExpressionError("La expresión no tiene una sintaxis válida.") from exc

    available_columns = set(map(str, columns))
    available_measures = set(map(str, measure_ids))
    used_columns: set[str] = set()
    dependencies: set[str] = set()
    has_aggregate = False

    def visit(node: ast.AST, inside_aggregate: bool = False) -> None:
        nonlocal has_aggregate
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (str, int, float, bool, type(None))):
                raise AnalyticsExpressionError("La expresión contiene una constante no permitida.")
            return
        if isinstance(node, ast.Name):
            if node.id.upper() in {"TRUE", "FALSE", "NULL"}:
                return
            if node.id not in available_columns:
                raise AnalyticsExpressionError(f"La columna «{node.id}» no existe en la tabla de origen; usa COL(\"nombre\") para nombres con espacios.")
            used_columns.add(node.id)
            return
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            visit(node.left, inside_aggregate)
            visit(node.right, inside_aggregate)
            return
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            visit(node.operand, inside_aggregate)
            return
        if isinstance(node, ast.Compare):
            if any(type(operation) not in _COMPARE for operation in node.ops):
                raise AnalyticsExpressionError("El operador de comparación no está permitido.")
            visit(node.left, inside_aggregate)
            for comparator in node.comparators:
                visit(comparator, inside_aggregate)
            return
        if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
            for value in node.values:
                visit(value, inside_aggregate)
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            function = node.func.id.upper()
            if function not in _AGGREGATES | _SCALAR_FUNCTIONS:
                raise AnalyticsExpressionError(f"La función «{node.func.id}» no está permitida.")
            if function in _AGGREGATES:
                if inside_aggregate:
                    raise AnalyticsExpressionError("No se permiten agregaciones anidadas.")
                if function == "COUNT_ROWS":
                    if node.args:
                        raise AnalyticsExpressionError("COUNT_ROWS no recibe argumentos.")
                elif len(node.args) != 1:
                    raise AnalyticsExpressionError(f"{function} requiere exactamente un argumento.")
                has_aggregate = True
                for argument in node.args:
                    visit(argument, True)
                return
            if function == "COL":
                column = _column_reference(node)
                if column is None or column not in available_columns:
                    raise AnalyticsExpressionError("COL requiere el nombre literal de una columna existente.")
                used_columns.add(column)
                return
            if function == "MEASURE":
                if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
                    raise AnalyticsExpressionError("MEASURE requiere el identificador literal de una medida.")
                identifier = node.args[0].value
                if identifier not in available_measures:
                    raise AnalyticsExpressionError("La expresión referencia una medida que no existe.")
                dependencies.add(identifier)
                return
            minimum, maximum = {
                "DIVIDE": (2, 3), "IF": (3, 3), "COALESCE": (1, 8), "ABS": (1, 1), "ROUND": (1, 2),
            }[function]
            if not minimum <= len(node.args) <= maximum:
                raise AnalyticsExpressionError(f"La cantidad de argumentos de {function} no es válida.")
            for argument in node.args:
                visit(argument, inside_aggregate)
            return
        raise AnalyticsExpressionError(f"La expresión contiene una construcción no permitida: {type(node).__name__}.")

    visit(tree.body)
    if not has_aggregate and not dependencies:
        raise AnalyticsExpressionError("La medida debe contener una agregación o una referencia a otra medida.")
    return {"columns": sorted(used_columns), "dependencies": sorted(dependencies)}


def numeric_aggregate_columns(expression: str) -> dict[str, set[str]]:
    """Direct numeric aggregate references that may require exact text-to-Decimal coercion."""
    tree = _parse_expression(expression)
    result: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id.upper() in {"SUM", "AVG", "MEDIAN"} and len(node.args) == 1):
            column = _column_reference(node.args[0])
            if column:
                result.setdefault(column, set()).add(node.func.id.upper())
    return result


def _missing(value: Any) -> bool:
    try:
        result = pd.isna(value)
        return bool(result) if isinstance(result, (bool, np.bool_)) else False
    except (TypeError, ValueError):
        return False


def _is_identifier_column(name: Any) -> bool:
    raw_name = str(name)
    normalized = re.sub(r"[^a-z0-9]+", "_", raw_name.casefold()).strip("_")
    tokens = set(normalized.split("_"))
    return bool(tokens.intersection({"id", "sku", "codigo", "cod", "ref", "referencia", "nro", "numero"})) or normalized.endswith(
        ("_id", "sku", "_code", "codigo", "_ref"),
    ) or bool(re.search(r"(?:ID|Id)$", raw_name))


def _decimal_or_missing(value: Any) -> Any:
    if _missing(value):
        return pd.NA
    decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
    if not decimal_value.is_finite():
        raise InvalidOperation
    return decimal_value


def _numeric_values(series: pd.Series, function: str) -> pd.Series:
    if _is_identifier_column(series.name):
        raise AnalyticsExpressionError(f"{function} no permite sumar identificadores ({series.name}).")
    if pd.api.types.is_numeric_dtype(series.dtype) and not pd.api.types.is_bool_dtype(series.dtype):
        return series
    if series.dtype == object:
        non_null = series.dropna()
        if non_null.empty or isinstance(non_null.iloc[0], Decimal):
            return series
        try:
            converted = series.map(_decimal_or_missing)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise AnalyticsExpressionError(f"{function} solo admite valores numéricos; transforma explícitamente la columna de origen.") from exc
        if any(isinstance(value, Decimal) and not value.is_finite() for value in converted.dropna()):
            raise AnalyticsExpressionError(f"{function} no admite valores numéricos no finitos.")
        return converted
    raise AnalyticsExpressionError(f"{function} solo admite columnas numéricas o Decimal.")


def coerce_numeric_series(series: pd.Series, function: str = "SUM") -> pd.Series:
    """Coerce an explicitly aggregated numeric text column to exact Decimal values."""
    return _numeric_values(series, function)


def _aggregate(function: str, argument: Any, frame: pd.DataFrame) -> Any:
    if function == "COUNT_ROWS":
        return len(frame)
    if not isinstance(argument, pd.Series):
        raise AnalyticsExpressionError(f"{function} debe operar sobre una expresión de filas.")
    if function in {"SUM", "AVG", "MEDIAN"}:
        argument = _numeric_values(argument, function)
    valid = argument.dropna()
    if function == "SUM":
        return valid.sum(min_count=1)
    if function == "AVG":
        if valid.empty:
            return pd.NA
        total = valid.sum()
        return total / len(valid)
    if function == "MIN":
        return valid.min() if not valid.empty else pd.NA
    if function == "MAX":
        return valid.max() if not valid.empty else pd.NA
    if function == "COUNT":
        return int(valid.count())
    if function == "COUNT_DISTINCT":
        return int(valid.nunique(dropna=True))
    if function == "MEDIAN":
        if argument.dtype == object and all(isinstance(value, Decimal) for value in valid):
            ordered = sorted(valid.tolist())
            if not ordered:
                return pd.NA
            middle = len(ordered) // 2
            return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / Decimal(2)
        return valid.median() if not valid.empty else pd.NA
    raise AnalyticsExpressionError(f"Agregación no implementada: {function}.")


def evaluate_expression(expression: str, frame: pd.DataFrame, measures: dict[str, Any] | None = None) -> Any:
    """Evalúa un AST previamente validado con operadores y funciones explícitamente autorizados."""
    tree = _parse_expression(expression)
    resolved_measures = measures or {}

    def evaluate(node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            name = node.id.upper()
            if name == "TRUE":
                return True
            if name == "FALSE":
                return False
            if name == "NULL":
                return pd.NA
            return frame[node.id]
        if isinstance(node, ast.BinOp):
            try:
                return _BINARY[type(node.op)](evaluate(node.left), evaluate(node.right))
            except (ArithmeticError, TypeError, ValueError, KeyError) as exc:
                raise AnalyticsExpressionError("No se pudo evaluar la operación aritmética de la medida.") from exc
        if isinstance(node, ast.UnaryOp):
            value = evaluate(node.operand)
            if isinstance(node.op, ast.UAdd):
                return value
            if isinstance(node.op, ast.USub):
                return -value
            if isinstance(node.op, ast.Not):
                return ~value if isinstance(value, pd.Series) else not value
        if isinstance(node, ast.Compare):
            left = evaluate(node.left)
            results = []
            for operation, comparator in zip(node.ops, node.comparators, strict=True):
                right = evaluate(comparator)
                results.append(_COMPARE[type(operation)](left, right))
                left = right
            combined = results[0]
            for result in results[1:]:
                combined = combined & result
            return combined
        if isinstance(node, ast.BoolOp):
            values = [evaluate(value) for value in node.values]
            combined = values[0]
            for value in values[1:]:
                combined = combined & value if isinstance(node.op, ast.And) else combined | value
            return combined
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            function = node.func.id.upper()
            if function == "COL":
                return frame[node.args[0].value]
            if function == "MEASURE":
                identifier = node.args[0].value
                if identifier not in resolved_measures:
                    raise AnalyticsExpressionError("Una medida dependiente no fue calculada.")
                return resolved_measures[identifier]
            if function in _AGGREGATES:
                value = evaluate(node.args[0]) if node.args else None
                return _aggregate(function, value, frame)
            args = [evaluate(argument) for argument in node.args]
            if function == "DIVIDE":
                numerator, denominator = args[:2]
                alternate = args[2] if len(args) == 3 else pd.NA
                if isinstance(denominator, pd.Series):
                    safe = denominator.ne(0) & denominator.notna()
                    quotient = numerator.div(denominator) if isinstance(numerator, pd.Series) else numerator / denominator
                    return quotient.where(safe, alternate)
                if _missing(denominator) or denominator == 0:
                    return alternate
                return numerator / denominator
            if function == "IF":
                condition, when_true, when_false = args
                if isinstance(condition, pd.Series):
                    return when_true.where(condition.fillna(False), when_false) if isinstance(when_true, pd.Series) else pd.Series(
                        np.where(condition.fillna(False), when_true, when_false), index=condition.index,
                    )
                return when_true if bool(condition) else when_false
            if function == "COALESCE":
                result = args[0]
                for value in args[1:]:
                    if isinstance(result, pd.Series):
                        result = result.where(result.notna(), value)
                    elif _missing(result):
                        result = value
                    else:
                        break
                return result
            if function == "ABS":
                return abs(args[0])
            if function == "ROUND":
                digits = int(args[1]) if len(args) == 2 else 0
                return args[0].round(digits) if isinstance(args[0], pd.Series) else round(args[0], digits)
        raise AnalyticsExpressionError("La expresión contiene un nodo que no se puede ejecutar.")

    try:
        return evaluate(tree.body)
    except AnalyticsExpressionError:
        raise
    except (ArithmeticError, TypeError, ValueError, KeyError, OverflowError) as exc:
        raise AnalyticsExpressionError("La expresión no se pudo evaluar con los tipos de datos disponibles.") from exc