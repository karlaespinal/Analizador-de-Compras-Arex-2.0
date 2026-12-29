"""Ejecución segura de pipelines declarativos para Consolidación."""

from __future__ import annotations

import ast
import operator
import re
from datetime import date, datetime
from typing import Any, Callable

import numpy as np
import pandas as pd

MAX_PIPELINE_STEPS = 100
MAX_RESULT_ROWS = 1_000_000
MAX_RESULT_COLUMNS = 1_000
MAX_RESULT_CELLS = 5_000_000
MAX_RESULT_MEMORY_BYTES = 96 * 1024 * 1024
MAX_PIPELINE_GRAPH_MEMORY_BYTES = 128 * 1024 * 1024
MAX_PREVIEW_ROWS = 200
MAX_QUALITY_SAMPLE_ROWS = 100

SUPPORTED_OPERATIONS = {
    "filter", "sort", "select_columns", "rename_column", "drop_columns", "duplicate_column",
    "cast_column", "split_column", "concat_columns", "trim", "lower", "upper", "replace_values",
    "fill_null", "drop_duplicates", "drop_empty_rows", "round", "date_part", "calculated_column",
    "group_by", "append", "join",
}

_BINARY_OPERATORS: dict[type[ast.operator], Callable] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}
_COMPARE_OPERATORS: dict[type[ast.cmpop], Callable] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_FILTER_OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte", "contains", "starts_with", "ends_with", "in", "not_in", "is_null", "not_null", "between"}
_JOIN_TYPES = {"inner", "left", "right", "full", "left_semi", "left_anti"}


class TransformationError(ValueError):
    """Error de definición, validación o ejecución controlado."""


class PipelineCancelled(TransformationError):
    """Cancelación cooperativa observada entre pasos del pipeline."""


def _column(frame: pd.DataFrame, name: Any) -> str:
    value = str(name)
    if value not in frame.columns or list(frame.columns).count(value) != 1:
        raise TransformationError(f"La columna «{value}» no existe o no es única.")
    return value


def _ensure_frame_limits(frame: pd.DataFrame) -> None:
    if len(frame) > MAX_RESULT_ROWS:
        raise TransformationError(f"El resultado supera el límite de {MAX_RESULT_ROWS:,} filas.")
    if frame.size > MAX_RESULT_CELLS:
        raise TransformationError(f"El resultado supera el límite de {MAX_RESULT_CELLS:,} celdas.")
    if len(frame.columns) > MAX_RESULT_COLUMNS:
        raise TransformationError(f"El resultado supera el límite de {MAX_RESULT_COLUMNS:,} columnas.")
    if int(frame.memory_usage(index=True, deep=True).sum()) > MAX_RESULT_MEMORY_BYTES:
        raise TransformationError("El resultado supera el límite de memoria de 96 MiB.")
    if not frame.columns.is_unique:
        raise TransformationError("La operación produciría nombres de columnas duplicados.")


def _mask_for_condition(frame: pd.DataFrame, condition: dict[str, Any]) -> pd.Series:
    if not isinstance(condition, dict):
        raise TransformationError("Cada condición debe ser un objeto.")
    column = _column(frame, condition.get("column"))
    operation = condition.get("operator")
    series = frame[column]
    if operation == "is_null":
        return series.isna()
    if operation == "not_null":
        return series.notna()
    if operation == "contains":
        return series.astype("string").str.contains(str(condition.get("value", "")), regex=False, na=False)
    if operation == "starts_with":
        return series.astype("string").str.startswith(str(condition.get("value", "")), na=False)
    if operation == "ends_with":
        return series.astype("string").str.endswith(str(condition.get("value", "")), na=False)
    if operation == "in":
        values = condition.get("value")
        if not isinstance(values, list):
            raise TransformationError("El operador «in» requiere una lista de valores.")
        return series.isin(values) & series.notna()
    if operation == "not_in":
        values = condition.get("value")
        if not isinstance(values, list):
            raise TransformationError("El operador «not_in» requiere una lista de valores.")
        return ~series.isin(values) & series.notna()
    if operation == "between":
        value = condition.get("value")
        if not isinstance(value, list) or len(value) != 2:
            raise TransformationError("El operador «between» requiere un límite inferior y uno superior.")
        return series.ge(value[0]).fillna(False) & series.le(value[1]).fillna(False)
    if operation not in _FILTER_OPERATORS:
        raise TransformationError(f"Operador de filtro no permitido: {operation}.")
    try:
        result = {
            "eq": series.eq,
            "ne": series.ne,
            "gt": series.gt,
            "gte": series.ge,
            "lt": series.lt,
            "lte": series.le,
        }[operation](condition.get("value"))
    except (TypeError, ValueError) as exc:
        raise TransformationError(f"El valor no es compatible con la columna «{column}».") from exc
    return result.fillna(False)


def _evaluate_expression(node: ast.AST, frame: pd.DataFrame) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float, bool, type(None))):
        return node.value
    if isinstance(node, ast.Name):
        return frame[_column(frame, node.id)]
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left = _evaluate_expression(node.left, frame)
        right = _evaluate_expression(node.right, frame)
        try:
            result = _BINARY_OPERATORS[type(node.op)](left, right)
        except (TypeError, ValueError, ZeroDivisionError) as exc:
            raise TransformationError("La expresión contiene operandos incompatibles.") from exc
        if isinstance(result, pd.Series) and pd.api.types.is_numeric_dtype(result.dtype):
            result = result.replace([np.inf, -np.inf], np.nan)
        return result
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
        value = _evaluate_expression(node.operand, frame)
        return {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.invert}[type(node.op)](value)
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in _COMPARE_OPERATORS:
        left = _evaluate_expression(node.left, frame)
        right = _evaluate_expression(node.comparators[0], frame)
        try:
            result = _COMPARE_OPERATORS[type(node.ops[0])](left, right)
        except (TypeError, ValueError) as exc:
            raise TransformationError("La comparación contiene tipos incompatibles.") from exc
        return result.fillna(False) if isinstance(result, pd.Series) else result
    if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
        values = [_evaluate_expression(value, frame) for value in node.values]
        function = operator.and_ if isinstance(node.op, ast.And) else operator.or_
        result = values[0]
        for value in values[1:]:
            result = function(result, value)
        return result
    if isinstance(node, ast.IfExp):
        condition = _evaluate_expression(node.test, frame)
        yes = _evaluate_expression(node.body, frame)
        no = _evaluate_expression(node.orelse, frame)
        return pd.Series(np.where(condition, yes, no), index=frame.index) if isinstance(condition, pd.Series) else yes if condition else no
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        args = [_evaluate_expression(argument, frame) for argument in node.args]
        function = node.func.id
        if function == "abs" and len(args) == 1:
            return abs(args[0])
        if function == "round" and len(args) in {1, 2}:
            return args[0].round(int(args[1])) if isinstance(args[0], pd.Series) else round(args[0], int(args[1]) if len(args) == 2 else 0)
        if function in {"lower", "upper", "trim"} and len(args) == 1 and isinstance(args[0], pd.Series):
            text = args[0].astype("string")
            return {"lower": text.str.lower, "upper": text.str.upper, "trim": text.str.strip}[function]()
        if function == "coalesce" and len(args) == 2:
            return args[0].where(args[0].notna(), args[1]) if isinstance(args[0], pd.Series) else args[1] if args[0] is None or pd.isna(args[0]) else args[0]
        if function in {"year", "month", "day"} and len(args) == 1 and isinstance(args[0], pd.Series):
            parsed = pd.to_datetime(args[0], errors="coerce")
            return getattr(parsed.dt, function)
        raise TransformationError(f"Función no permitida o argumentos inválidos: {function}.")
    raise TransformationError("La expresión usa una construcción no permitida.")


def evaluate_expression(expression: str, frame: pd.DataFrame) -> pd.Series:
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 500:
        raise TransformationError("La expresión debe contener entre 1 y 500 caracteres.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise TransformationError("La expresión no tiene una sintaxis válida.") from exc
    result = _evaluate_expression(tree.body, frame)
    if isinstance(result, pd.Series):
        if len(result) != len(frame):
            raise TransformationError("La expresión debe producir un valor por cada fila.")
        return result
    return pd.Series([result] * len(frame), index=frame.index)


def _key_counts(frame: pd.DataFrame, columns: list[str]) -> dict[tuple[Any, ...], int]:
    for column in columns:
        _column(frame, column)
    valid = frame[columns].notna().all(axis=1)
    if not bool(valid.any()):
        return {}
    grouped = frame.loc[valid, columns].groupby(columns, dropna=False, sort=False).size()
    result: dict[tuple[Any, ...], int] = {}
    for key, count in grouped.items():
        result[key if isinstance(key, tuple) else (key,)] = int(count)
    return result


def _join_columns(right: pd.DataFrame, right_keys: list[str], selected: Any) -> list[str]:
    if selected is None:
        return list(right.columns)
    if not isinstance(selected, list):
        raise TransformationError("La selección de columnas del lado secundario debe ser una lista.")
    missing = [name for name in selected if name not in right.columns]
    if missing:
        raise TransformationError("Una columna seleccionada del lado secundario no existe.")
    return list(dict.fromkeys([*right_keys, *selected]))


def _internal_column(frame: pd.DataFrame, name: str) -> str:
    candidate = name
    while candidate in frame.columns:
        candidate = f"_{candidate}"
    return candidate


def diagnose_join(left: pd.DataFrame, right: pd.DataFrame, params: dict[str, Any]) -> dict[str, Any]:
    left_keys = params.get("left_columns")
    right_keys = params.get("right_columns")
    how = params.get("how")
    if not isinstance(left_keys, list) or not left_keys or not isinstance(right_keys, list) or len(left_keys) != len(right_keys):
        raise TransformationError("El join requiere claves simples o compuestas de igual longitud.")
    if how not in _JOIN_TYPES:
        raise TransformationError("Tipo de combinación no permitido.")
    for left_key, right_key in zip(left_keys, right_keys):
        left_series, right_series = left[_column(left, left_key)], right[_column(right, right_key)]
        left_type, right_type = left_series.dtype, right_series.dtype
        left_inferred = pd.api.types.infer_dtype(left_series.dropna(), skipna=True)
        right_inferred = pd.api.types.infer_dtype(right_series.dropna(), skipna=True)
        numeric_kinds = {"integer", "floating", "mixed-integer-float", "decimal"}
        text_kinds = {"string", "unicode", "bytes"}
        if (
            pd.api.types.is_numeric_dtype(left_type) != pd.api.types.is_numeric_dtype(right_type)
            or (left_inferred in numeric_kinds and right_inferred in text_kinds)
            or (right_inferred in numeric_kinds and left_inferred in text_kinds)
        ):
            raise TransformationError(f"Las claves «{left_key}» y «{right_key}» tienen tipos incompatibles.")
        if pd.api.types.is_datetime64_any_dtype(left_type) != pd.api.types.is_datetime64_any_dtype(right_type):
            raise TransformationError(f"Las claves «{left_key}» y «{right_key}» tienen tipos incompatibles.")
    left_counts = _key_counts(left, left_keys)
    right_counts = _key_counts(right, right_keys)
    duplicated_left = sum(count for count in left_counts.values() if count > 1)
    duplicated_right = sum(count for count in right_counts.values() if count > 1)
    matched = sum(left_count * right_counts.get(key, 0) for key, left_count in left_counts.items())
    matched_left = sum(count for key, count in left_counts.items() if key in right_counts)
    matched_right = sum(count for key, count in right_counts.items() if key in left_counts)
    if how == "inner":
        result_rows = matched
    elif how == "left":
        result_rows = matched + len(left) - matched_left
    elif how == "right":
        result_rows = matched + len(right) - matched_right
    elif how == "full":
        result_rows = matched + len(left) - matched_left + len(right) - matched_right
    elif how == "left_semi":
        result_rows = matched_left
    else:
        result_rows = len(left) - matched_left
    many_to_many = duplicated_left > 0 and duplicated_right > 0
    right_columns = _join_columns(right, right_keys, params.get("columns"))
    shared_key_columns = sum(left_key == right_key for left_key, right_key in zip(left_keys, right_keys))
    output_columns = len(left.columns) + len(right_columns) - shared_key_columns
    if output_columns > MAX_RESULT_COLUMNS:
        estimated_memory = MAX_RESULT_MEMORY_BYTES + 1
    else:
        estimated_memory = 0
    left_bytes_per_row = float(left.memory_usage(index=False, deep=True).sum()) / max(len(left), 1)
    if how in {"left_semi", "left_anti"}:
        estimated_memory = max(estimated_memory, int(result_rows * (left_bytes_per_row + 8) * 1.25))
    else:
        shared_right_keys = {right_key for left_key, right_key in zip(left_keys, right_keys) if left_key == right_key}
        right_output_columns = [column for column in right_columns if column not in shared_right_keys]
        right_bytes_per_row = sum(
            int(right[column].memory_usage(index=False, deep=True)) for column in right_output_columns
        ) / max(len(right), 1)
        estimated_memory = max(estimated_memory, int(result_rows * (left_bytes_per_row + right_bytes_per_row + 8) * 1.35))
    return {
        "left_rows": len(left), "right_rows": len(right),
        "left_null_key_rows": int((~left[left_keys].notna().all(axis=1)).sum()),
        "right_null_key_rows": int((~right[right_keys].notna().all(axis=1)).sum()),
        "left_duplicate_key_rows": duplicated_left, "right_duplicate_key_rows": duplicated_right,
        "matched_rows": matched, "left_unmatched_rows": len(left) - matched_left,
        "right_unmatched_rows": len(right) - matched_right,
        "estimated_output_rows": result_rows, "estimate_exact": True,
        "risk_of_multiplication": many_to_many or result_rows > max(len(left), len(right)),
        "many_to_many": many_to_many, "output_columns": output_columns,
        "estimated_output_memory_bytes": estimated_memory,
        "null_keys_match": False,
        "blocked": (
            many_to_many or result_rows > MAX_RESULT_ROWS
            or result_rows * output_columns > MAX_RESULT_CELLS
            or estimated_memory > MAX_RESULT_MEMORY_BYTES
        ),
    }


def _run_join(left: pd.DataFrame, right: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    diagnosis = diagnose_join(left, right, params)
    if diagnosis["many_to_many"]:
        raise TransformationError("La combinación N:N está bloqueada para materialización directa; agrega/agrega primero una tabla puente.")
    if diagnosis["blocked"]:
        raise TransformationError("La combinación excede los límites de filas o celdas configurados.")
    left_keys, right_keys, how = list(params["left_columns"]), list(params["right_columns"]), params["how"]
    if how in {"left_semi", "left_anti"}:
        right_key_set = set(_key_counts(right, right_keys))
        left_tuples = list(left[left_keys].itertuples(index=False, name=None))
        matched = pd.Series([
            all(pd.notna(value) for value in key) and key in right_key_set for key in left_tuples
        ], index=left.index)
        return left.loc[matched if how == "left_semi" else ~matched].copy()

    right = right[_join_columns(right, right_keys, params.get("columns"))].copy()
    left_work, right_work = left.copy(), right.copy()
    left_join_keys = [_internal_column(left_work, f"__arex_join_left_{index}") for index in range(len(left_keys))]
    right_join_keys = [_internal_column(right_work, f"__arex_join_right_{index}") for index in range(len(right_keys))]
    left_counts, right_counts = _key_counts(left_work, left_keys), _key_counts(right_work, right_keys)
    key_ids = {key: index for index, key in enumerate(dict.fromkeys([*left_counts, *right_counts]))}
    for frame, keys, internal, null_offset in (
        (left_work, left_keys, left_join_keys[0], 0),
        (right_work, right_keys, right_join_keys[0], len(left_work)),
    ):
        encoded = []
        for row_index, key_values in enumerate(frame[keys].itertuples(index=False, name=None)):
            key = tuple(key_values)
            if all(pd.notna(value) for value in key):
                encoded.append(key_ids[key])
            else:
                # Cada clave incompleta recibe un identificador distinto y nunca coincide entre lados.
                encoded.append(-(null_offset + row_index + 1))
        frame[internal] = encoded
        for key, extra in zip(keys, left_join_keys[1:] if frame is left_work else right_join_keys[1:]):
            frame[extra] = frame[key]

    right_duplicate = diagnosis["right_duplicate_key_rows"] > 0
    left_duplicate = diagnosis["left_duplicate_key_rows"] > 0
    validate = "one_to_one" if not left_duplicate and not right_duplicate else "many_to_one" if not right_duplicate else "one_to_many"
    result = left_work.merge(
        right_work,
        how={"inner": "inner", "left": "left", "right": "right", "full": "outer"}[how],
        left_on=left_join_keys[0],
        right_on=right_join_keys[0],
        suffixes=(str(params.get("left_suffix", "_left")), str(params.get("right_suffix", "_right"))),
        sort=False,
        validate=validate,
    )
    left_suffix, right_suffix = str(params.get("left_suffix", "_left")), str(params.get("right_suffix", "_right"))
    for left_key, right_key in zip(left_keys, right_keys):
        if left_key != right_key:
            continue
        left_output = f"{left_key}{left_suffix}" if f"{left_key}{left_suffix}" in result.columns else left_key
        right_output = f"{right_key}{right_suffix}" if f"{right_key}{right_suffix}" in result.columns else right_key
        if left_output != right_output and left_output in result.columns and right_output in result.columns:
            result[left_key] = result[left_output].combine_first(result[right_output])
            result = result.drop(columns=[left_output, right_output])
    return result.drop(columns=[*left_join_keys, *right_join_keys], errors="ignore").reset_index(drop=True)


def _apply_operation(frame: pd.DataFrame, step: dict[str, Any], source_loader: Callable[[str], pd.DataFrame]) -> pd.DataFrame:
    operation = step.get("type")
    params = step.get("parameters", {})
    if operation not in SUPPORTED_OPERATIONS or not isinstance(params, dict):
        raise TransformationError(f"Tipo o parámetros de operación inválidos: {operation}.")
    result = frame.copy()

    if operation == "filter":
        conditions = params.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            raise TransformationError("El filtro requiere al menos una condición.")
        masks = [_mask_for_condition(result, condition) for condition in conditions]
        combine = params.get("combine", "and")
        if combine not in {"and", "or"}:
            raise TransformationError("La combinación del filtro debe ser AND u OR.")
        mask = masks[0]
        for next_mask in masks[1:]:
            mask = mask & next_mask if combine == "and" else mask | next_mask
        result = result.loc[mask].copy()
    elif operation == "sort":
        columns, ascending = params.get("columns"), params.get("ascending", True)
        if not isinstance(columns, list) or not columns:
            raise TransformationError("El ordenamiento requiere columnas.")
        for name in columns:
            _column(result, name)
        if isinstance(ascending, list) and len(ascending) != len(columns):
            raise TransformationError("Indica un sentido de orden por cada columna.")
        if params.get("nulls", "last") not in {"first", "last"}:
            raise TransformationError("El orden de valores nulos debe ser first o last.")
        result = result.sort_values(columns, ascending=ascending, na_position=params.get("nulls", "last"), kind="stable")
    elif operation == "select_columns":
        columns = params.get("columns")
        if not isinstance(columns, list) or not columns or len(columns) != len(set(columns)):
            raise TransformationError("Selecciona una o más columnas únicas.")
        result = result[[_column(result, name) for name in columns]].copy()
    elif operation == "rename_column":
        source, target = _column(result, params.get("column")), str(params.get("new_name", "")).strip()
        if not target or (target in result.columns and target != source):
            raise TransformationError("El nuevo nombre está vacío o ya existe.")
        result = result.rename(columns={source: target})
    elif operation == "drop_columns":
        columns = params.get("columns")
        if not isinstance(columns, list) or not columns:
            raise TransformationError("Indica las columnas que deseas quitar.")
        result = result.drop(columns=[_column(result, name) for name in columns])
    elif operation == "duplicate_column":
        source, target = _column(result, params.get("column")), str(params.get("new_name", "")).strip()
        if not target or target in result.columns:
            raise TransformationError("El nombre de la columna duplicada está vacío o ya existe.")
        result[target] = result[source].copy()
    elif operation == "cast_column":
        name, target_type = _column(result, params.get("column")), params.get("target_type")
        values = result[name]
        try:
            if target_type == "string":
                result[name] = values.astype("string")
            elif target_type in {"integer", "number"}:
                decimal = params.get("decimal_separator", ".")
                thousands = params.get("thousands_separator")
                if decimal not in {".", ","} or (thousands is not None and (not isinstance(thousands, str) or len(thousands) > 3 or thousands == decimal)):
                    raise TransformationError("Los separadores regionales configurados no son compatibles.")
                numeric_values = values
                if isinstance(values.dtype, pd.StringDtype) or values.dtype == object:
                    numeric_values = values.astype("string")
                    if thousands:
                        numeric_values = numeric_values.str.replace(thousands, "", regex=False)
                    if decimal != ".":
                        numeric_values = numeric_values.str.replace(decimal, ".", regex=False)
                numbers = pd.to_numeric(numeric_values, errors="coerce")
                result[name] = numbers.astype("Int64" if target_type == "integer" else "Float64")
            elif target_type == "boolean":
                mapping = {"true": True, "false": False, "1": True, "0": False, "yes": True, "no": False}
                result[name] = values.astype("string").str.strip().str.lower().map(mapping).astype("boolean")
            elif target_type == "date":
                result[name] = pd.to_datetime(values, errors="coerce", format=params.get("format"), dayfirst=bool(params.get("day_first", False)))
            else:
                raise TransformationError("Tipo de conversión no permitido.")
        except (TypeError, ValueError, OverflowError) as exc:
            raise TransformationError(f"No se pudo convertir «{name}» al tipo solicitado.") from exc
    elif operation in {"trim", "lower", "upper"}:
        name = _column(result, params.get("column"))
        values = result[name].astype("string")
        result[name] = {"trim": values.str.strip, "lower": values.str.lower, "upper": values.str.upper}[operation]()
    elif operation == "replace_values":
        name = _column(result, params.get("column"))
        result[name] = result[name].replace(params.get("value"), params.get("replacement"))
    elif operation == "fill_null":
        name = _column(result, params.get("column"))
        result[name] = result[name].fillna(params.get("value"))
    elif operation == "split_column":
        name, delimiter = _column(result, params.get("column")), params.get("delimiter")
        if not isinstance(delimiter, str) or not delimiter or len(delimiter) > 20:
            raise TransformationError("El delimitador debe contener entre 1 y 20 caracteres.")
        expanded = result[name].astype("string").str.split(delimiter, n=4, expand=True, regex=False)
        names = params.get("new_columns") or [f"{name}_{index + 1}" for index in range(expanded.shape[1])]
        if len(names) != expanded.shape[1] or any(not str(item).strip() for item in names):
            raise TransformationError("Indica un nombre válido para cada columna separada.")
        if set(names) & set(result.columns) and not params.get("replace_existing", False):
            raise TransformationError("Una columna de salida ya existe; habilita su reemplazo explícito o cambia el nombre.")
        for index, target in enumerate(names):
            result[str(target)] = expanded.iloc[:, index]
    elif operation == "concat_columns":
        columns, target = params.get("columns"), str(params.get("new_name", "")).strip()
        if not isinstance(columns, list) or len(columns) < 2 or not target or target in result.columns:
            raise TransformationError("Concatenar requiere dos columnas y un nombre de salida nuevo.")
        values = [result[_column(result, name)].astype("string") for name in columns]
        separator = str(params.get("separator", ""))
        output = values[0]
        for value in values[1:]:
            output = output.fillna("") + separator + value.fillna("")
        result[target] = output
    elif operation == "drop_duplicates":
        columns = params.get("columns")
        if columns:
            for name in columns:
                _column(result, name)
        keep = params.get("keep", "first")
        if keep not in {"first", "last", False}:
            raise TransformationError("La opción de conservación debe ser first, last o false.")
        result = result.drop_duplicates(subset=columns, keep=keep)
    elif operation == "drop_empty_rows":
        empty = result.isna()
        for name in result.columns:
            if pd.api.types.is_string_dtype(result[name].dtype) or result[name].dtype == object:
                empty[name] |= result[name].astype("string").str.strip().eq("").fillna(False)
        result = result.loc[~empty.all(axis=1)]
    elif operation == "round":
        name, decimals = _column(result, params.get("column")), params.get("decimals", 0)
        if not isinstance(decimals, int) or not -10 <= decimals <= 10:
            raise TransformationError("La precisión debe ser un entero entre -10 y 10.")
        result[name] = pd.to_numeric(result[name], errors="coerce").round(decimals)
    elif operation == "date_part":
        name, part = _column(result, params.get("column")), params.get("part")
        if part not in {"year", "quarter", "month", "day", "weekday"}:
            raise TransformationError("Componente de fecha no permitido.")
        target = str(params.get("new_name") or f"{name}_{part}")
        if target in result.columns:
            raise TransformationError("La columna de salida para el componente de fecha ya existe.")
        parsed = pd.to_datetime(result[name], errors="coerce")
        result[target] = {
            "year": parsed.dt.year, "quarter": parsed.dt.quarter, "month": parsed.dt.month,
            "day": parsed.dt.day, "weekday": parsed.dt.dayofweek,
        }[part]
    elif operation == "calculated_column":
        target = str(params.get("new_name", "")).strip()
        if not target or target in result.columns:
            raise TransformationError("La columna calculada necesita un nombre nuevo.")
        result[target] = evaluate_expression(params.get("expression", ""), result)
    elif operation == "group_by":
        keys, aggregations = params.get("columns"), params.get("aggregations")
        if not isinstance(keys, list) or not isinstance(aggregations, list) or not aggregations:
            raise TransformationError("Agrupar requiere claves y al menos una agregación.")
        for key in keys:
            _column(result, key)
        if len(set(keys)) != len(keys):
            raise TransformationError("Las columnas de agrupación no pueden repetirse.")
        output_names = [str(definition.get("name", "")).strip() for definition in aggregations]
        if (
            len(set(output_names)) != len(output_names)
            or set(output_names).intersection(keys)
            or len(keys) + len(output_names) > MAX_RESULT_COLUMNS
        ):
            raise TransformationError("Los nombres o la cantidad de columnas agregadas no son válidos.")
        grouped = result.groupby(keys, dropna=False, sort=False) if keys else None
        pieces = []
        for definition in aggregations:
            function, name = definition.get("function"), str(definition.get("name", "")).strip()
            if not name or function not in {"sum", "count", "count_distinct", "avg", "min", "max", "median", "std"}:
                raise TransformationError("Agregación no permitida o nombre de salida vacío.")
            if function == "count" and definition.get("column") is None:
                values = grouped.size() if grouped is not None else pd.Series([len(result)])
            else:
                column = _column(result, definition.get("column"))
                series = grouped[column] if grouped is not None else result[column]
                values = {
                    "sum": lambda: series.sum(min_count=1), "count": series.count,
                    "count_distinct": lambda: series.nunique(dropna=True), "avg": series.mean,
                    "min": series.min, "max": series.max, "median": series.median, "std": series.std,
                }[function]()
            pieces.append(values.rename(name) if hasattr(values, "rename") else pd.Series([values], name=name))
        if grouped is not None:
            result = pd.concat(pieces, axis=1).reset_index()
        else:
            result = pd.DataFrame([{piece.name: piece.iloc[0] for piece in pieces}])
    elif operation == "append":
        source_ids = params.get("source_ids")
        if not isinstance(source_ids, list) or not source_ids:
            raise TransformationError("Anexar requiere al menos otra fuente.")
        frames = [result, *(source_loader(str(source_id)).copy() for source_id in source_ids)]
        append_rows = sum(len(item) for item in frames)
        append_columns = len(set().union(*(set(item.columns) for item in frames)))
        if append_columns > MAX_RESULT_COLUMNS:
            raise TransformationError(f"El anexo supera el límite de {MAX_RESULT_COLUMNS:,} columnas.")
        estimated_memory = int(sum(int(item.memory_usage(index=True, deep=True).sum()) for item in frames) * 1.25)
        if append_rows > MAX_RESULT_ROWS or append_rows * append_columns > MAX_RESULT_CELLS:
            raise TransformationError("El anexo superaría los límites de filas o celdas configurados.")
        if estimated_memory > MAX_RESULT_MEMORY_BYTES:
            raise TransformationError("El anexo superaría el límite de memoria de 96 MiB.")
        mode = params.get("mode", "by_name")
        if mode == "by_position":
            if params.get("confirm_by_position") is not True:
                raise TransformationError("El anexo por posición requiere confirmación explícita.")
            base_columns = list(frames[0].columns)
            if any(len(frame.columns) != len(base_columns) for frame in frames):
                raise TransformationError("El anexo por posición requiere igual cantidad de columnas.")
            frames = [frame.set_axis(base_columns, axis=1) for frame in frames]
        elif mode != "by_name":
            raise TransformationError("Modo de anexo no permitido.")
        if params.get("provenance_column"):
            target = str(params["provenance_column"])
            if any(target in item.columns for item in frames):
                raise TransformationError("La columna de procedencia ya existe en una fuente.")
            labels = [params.get("current_label", "Actual"), *params.get("source_labels", [])]
            if len(labels) != len(frames):
                raise TransformationError("Indica la procedencia de la fuente actual y de cada fuente anexada.")
            for frame_item, source_name in zip(frames, labels):
                frame_item[target] = source_name
        result = pd.concat(frames, ignore_index=True, sort=False)
    elif operation == "join":
        right_id = str(params.get("right_source_id", ""))
        if not right_id:
            raise TransformationError("El join debe referenciar una fuente secundaria.")
        result = _run_join(result, source_loader(right_id), params)

    result = result.reset_index(drop=True)
    _ensure_frame_limits(result)
    return result


def execute_pipeline(
    pipeline_id: str,
    pipelines: dict[str, dict[str, Any]],
    source_loader: Callable[[str], pd.DataFrame],
    *,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[str, int, int, str, bool], None] | None = None,
    pipeline_start_callback: Callable[[str], Any] | None = None,
    on_pipeline_result: Callable[[str, pd.DataFrame, Any], None] | None = None,
    reuse_completed_dependencies: bool = True,
) -> pd.DataFrame:
    order = topological_pipeline_order(pipelines, pipeline_id)
    results: dict[str, pd.DataFrame] = {}
    run_states: dict[str, Any] = {}
    recomputed: list[str] = []
    estimated_graph_bytes = 0
    output_sources = {
        str(item.get("last_run_source_id")): identifier
        for identifier, item in pipelines.items() if item.get("last_run_source_id")
    }

    def check_cancelled() -> None:
        if cancel_check and cancel_check():
            raise PipelineCancelled("La ejecución se canceló entre pasos; no se publicó un resultado parcial.")

    def load_for(current_id: str, source_id: str) -> pd.DataFrame:
        dependency_id = output_sources.get(str(source_id))
        if dependency_id in results:
            return results[dependency_id].copy(deep=True)
        return source_loader(str(source_id))

    for current_id in order:
        check_cancelled()
        pipeline = pipelines[current_id]
        is_target = current_id == pipeline_id
        previous_output = pipeline.get("last_run_source_id")
        if (
            not is_target and reuse_completed_dependencies
            and pipeline.get("status") == "completed" and previous_output
        ):
            reused = source_loader(str(previous_output)).copy(deep=True)
            estimated_graph_bytes += int(reused.memory_usage(index=True, deep=True).sum())
            if estimated_graph_bytes > MAX_PIPELINE_GRAPH_MEMORY_BYTES:
                raise TransformationError("Los resultados retenidos del grafo exceden el límite estimado de memoria (128 MiB).")
            results[current_id] = reused
            continue

        run_state = pipeline_start_callback(current_id) if pipeline_start_callback else None
        run_states[current_id] = run_state

        for dependency in pipeline.get("depends_on", []):
            if dependency not in results:
                raise TransformationError("Una dependencia no se pudo resolver en orden topológico.")
        source_ids = pipeline.get("source_ids", [])
        if source_ids:
            base = load_for(current_id, str(source_ids[0])).copy(deep=True)
        elif pipeline.get("depends_on"):
            base = results[str(pipeline["depends_on"][0])].copy(deep=True)
        else:
            raise TransformationError("El pipeline requiere al menos una fuente de entrada.")
        _ensure_frame_limits(base)
        operations = pipeline.get("operations", [])
        if len(operations) > MAX_PIPELINE_STEPS:
            raise TransformationError(f"Cada pipeline admite hasta {MAX_PIPELINE_STEPS} pasos.")
        result = base
        for index, step in enumerate(operations, start=1):
            if not isinstance(step, dict):
                raise TransformationError("Cada paso debe ser un objeto declarativo.")
            if step.get("enabled", True) is False:
                continue
            check_cancelled()
            step_name = str(step.get("name") or step.get("type") or "Paso")
            if progress_callback:
                progress_callback(current_id, index, len(operations), step_name, False)
            result = _apply_operation(result, step, lambda source_id: load_for(current_id, source_id))
            if progress_callback:
                progress_callback(current_id, index, len(operations), step_name, True)
        check_cancelled()
        estimated_graph_bytes += int(result.memory_usage(index=True, deep=True).sum())
        if estimated_graph_bytes > MAX_PIPELINE_GRAPH_MEMORY_BYTES:
            raise TransformationError("Los resultados retenidos del grafo exceden el límite estimado de memoria (128 MiB).")
        results[current_id] = result
        recomputed.append(current_id)
    check_cancelled()
    if on_pipeline_result:
        for current_id in recomputed:
            check_cancelled()
            on_pipeline_result(current_id, results[current_id], run_states[current_id])
    return results[pipeline_id]


def topological_pipeline_order(pipelines: dict[str, dict[str, Any]], target_id: str | None = None) -> list[str]:
    validate_pipeline_graph(pipelines)
    ordered: list[str] = []
    visited: set[str] = set()

    def visit(identifier: str) -> None:
        if identifier in visited:
            return
        for dependency in pipelines[identifier].get("depends_on", []):
            visit(str(dependency))
        visited.add(identifier)
        ordered.append(identifier)

    if target_id is None:
        for identifier in pipelines:
            visit(identifier)
    elif target_id in pipelines:
        visit(target_id)
    else:
        raise TransformationError("Pipeline dependiente no disponible.")
    return ordered


def validate_pipeline_graph(pipelines: dict[str, dict[str, Any]]) -> None:
    if len(pipelines) > 50:
        raise TransformationError("Cada proyecto admite hasta 50 pipelines.")
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(identifier: str) -> None:
        if identifier in visiting:
            raise TransformationError("La dependencia crearía una referencia circular entre pipelines.")
        if identifier in visited:
            return
        if identifier not in pipelines:
            raise TransformationError("Una dependencia hace referencia a un pipeline inexistente.")
        visiting.add(identifier)
        dependencies = pipelines[identifier].get("depends_on", [])
        if not isinstance(dependencies, list) or len(dependencies) > 50:
            raise TransformationError("Cada pipeline admite hasta 50 dependencias directas.")
        if len(set(dependencies)) != len(dependencies):
            raise TransformationError("Las dependencias no pueden repetirse.")
        for dependency in dependencies:
            visit(str(dependency))
        visiting.remove(identifier)
        visited.add(identifier)

    for identifier in pipelines:
        visit(identifier)


def _rule_failure(frame: pd.DataFrame, rule: dict[str, Any], source_loader: Callable[[str], pd.DataFrame]) -> pd.Series:
    rule_type = rule.get("type")
    columns = rule.get("columns", [])
    if not isinstance(columns, list):
        raise TransformationError("Las columnas de una regla deben ser una lista.")
    series = frame[_column(frame, columns[0])] if columns else None
    if rule_type == "required" and series is not None:
        invalid = series.isna()
        if pd.api.types.is_string_dtype(series.dtype) or series.dtype == object:
            invalid |= series.astype("string").str.strip().eq("").fillna(False)
        return invalid
    if rule_type == "unique" and series is not None:
        return frame[columns].notna().all(axis=1) & frame.duplicated(subset=columns, keep=False)
    if rule_type == "range" and series is not None:
        numeric = pd.to_numeric(series, errors="coerce")
        invalid = series.notna() & numeric.isna()
        if rule.get("minimum") is not None:
            invalid |= numeric.lt(rule["minimum"]).fillna(False)
        if rule.get("maximum") is not None:
            invalid |= numeric.gt(rule["maximum"]).fillna(False)
        return invalid
    if rule_type == "allowed_values" and series is not None:
        values = rule.get("values")
        if not isinstance(values, list) or not values:
            raise TransformationError("Una regla de valores permitidos requiere una lista no vacía.")
        return series.notna() & ~series.isin(values)
    if rule_type == "length" and series is not None:
        lengths = series.astype("string").str.len()
        invalid = pd.Series(False, index=frame.index)
        if rule.get("minimum") is not None:
            invalid |= lengths.lt(rule["minimum"]).fillna(False)
        if rule.get("maximum") is not None:
            invalid |= lengths.gt(rule["maximum"]).fillna(False)
        return series.notna() & invalid
    if rule_type == "regex" and series is not None:
        pattern = rule.get("pattern")
        if (
            not isinstance(pattern, str) or len(pattern) > 128
            or re.search(r"(?<!\\)[()|*+]", pattern)
            or re.search(r"(?<!\\)\{\d{1,5},\}", pattern)
            or re.search(r"\\[1-9]", pattern)
        ):
            raise TransformationError("La expresión de formato no es segura o supera 128 caracteres.")
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise TransformationError("La expresión de formato no es válida.") from exc
        return series.notna() & ~series.astype("string").str.fullmatch(compiled).fillna(False)
    if rule_type == "date_valid" and series is not None:
        invalid_dates = pd.to_datetime(series, errors="coerce", format=rule.get("format"), dayfirst=bool(rule.get("day_first", False)))
        return series.notna() & invalid_dates.isna()
    if rule_type == "compare_columns" and len(columns) == 2:
        left, right = frame[_column(frame, columns[0])], frame[_column(frame, columns[1])]
        op = rule.get("operator")
        if op not in {"eq", "ne", "gt", "gte", "lt", "lte"}:
            raise TransformationError("Operador de comparación de columnas no permitido.")
        matched = {"eq": left.eq, "ne": left.ne, "gt": left.gt, "gte": left.ge, "lt": left.lt, "lte": left.le}[op](right)
        return left.notna() & right.notna() & ~matched.fillna(False)
    if rule_type == "exists_in_table" and series is not None:
        target_id, target_column = rule.get("target_source_id"), rule.get("target_column")
        if len(columns) > 1:
            targets = rule.get("target_columns")
            if not target_id or not targets or len(targets) != len(columns):
                raise TransformationError("Faltan columnas de la clave de destino.")
            target = source_loader(str(target_id))
            lookup = pd.MultiIndex.from_frame(target[targets].dropna())
            keys = pd.MultiIndex.from_frame(frame[columns])
            return frame[columns].notna().all(axis=1) & ~keys.isin(lookup)
        if not target_id or not target_column:
            raise TransformationError("La regla referencial requiere fuente y columna de destino.")
        target = source_loader(str(target_id))
        target_values = target[_column(target, target_column)].dropna()
        return series.notna() & ~series.isin(target_values)
    raise TransformationError(f"Tipo de regla de calidad inválido: {rule_type}.")


def analyze_quality(
    frame: pd.DataFrame,
    rules: list[dict[str, Any]],
    source_loader: Callable[[str], pd.DataFrame],
    *,
    offset: int = 0,
    limit: int = 50,
) -> dict[str, Any]:
    if offset < 0 or limit < 1 or limit > MAX_QUALITY_SAMPLE_ROWS:
        raise TransformationError(f"La página debe tener entre 1 y {MAX_QUALITY_SAMPLE_ROWS} registros.")
    if len(rules) > 200:
        raise TransformationError("Cada proyecto admite hasta 200 reglas de calidad.")
    total_cells = int(frame.size)
    total_nulls = int(frame.isna().sum().sum())
    columns = []
    for name in frame.columns:
        values = frame[name]
        columns.append({
            "name": str(name), "dtype": str(values.dtype), "rows": len(frame),
            "null_count": int(values.isna().sum()), "distinct_count": int(values.nunique(dropna=True)),
            "completeness_percent": None if len(frame) == 0 else round((1 - float(values.isna().mean())) * 100, 2),
        })
    duplicate_rows = int(frame.duplicated(keep=False).sum()) if len(frame.columns) else 0
    results = []
    failed_row_indexes: set[Any] = set()
    failed_cells: set[tuple[Any, str]] = set()
    consistency_violations = 0
    referential_violations = 0
    for rule in rules:
        if rule.get("active", True) is False:
            continue
        failures = _rule_failure(frame, rule, source_loader).fillna(False)
        invalid_indexes = list(frame.index[failures])
        failed_row_indexes.update(invalid_indexes)
        for column in rule.get("columns", []):
            failed_cells.update((index, column) for index in invalid_indexes)
        if rule.get("type") == "compare_columns":
            consistency_violations += len(invalid_indexes)
        if rule.get("type") == "exists_in_table":
            referential_violations += len(invalid_indexes)
        sample_indexes = invalid_indexes[offset:offset + limit]
        examples = frame.loc[sample_indexes].head(limit).reset_index().rename(columns={"index": "_row_index"}).to_dict(orient="records")
        results.append({
            "rule_id": rule.get("rule_id"), "name": rule.get("name", "Regla"),
            "type": rule.get("type"), "severity": rule.get("severity", "warning"),
            "failed_rows": len(invalid_indexes), "passed": not invalid_indexes,
            "offset": offset, "limit": limit, "examples": _json_safe(examples),
        })
    freshness = []
    for name in frame.columns:
        series = frame[name]
        if pd.api.types.is_datetime64_any_dtype(series.dtype):
            latest = series.max()
            if pd.notna(latest):
                latest_date = latest.date() if isinstance(latest, (datetime, pd.Timestamp)) else latest
                freshness.append({"column": str(name), "latest_value": latest.isoformat(), "age_days": max(0, (date.today() - latest_date).days)})
    invalid_values = len(failed_cells)
    return {
        "analysis_mode": "complete", "rows": len(frame), "columns_count": len(frame.columns),
        "null_values": total_nulls, "duplicate_rows": duplicate_rows,
        "invalid_values": invalid_values, "invalid_rows": len(failed_row_indexes),
        "rule_violations": sum(result["failed_rows"] for result in results),
        "rules_total": len([rule for rule in rules if rule.get("active", True)]),
        "rules_passed": sum(1 for result in results if result["passed"]),
        "rules_failed": sum(1 for result in results if not result["passed"]),
        "cells": total_cells, "columns": columns, "rules": results, "freshness": freshness,
        "dimensions": {
            "completeness": {"null_values": total_nulls, "cells": total_cells},
            "uniqueness": {"duplicate_rows": duplicate_rows},
            "validity": {"invalid_values": invalid_values, "invalid_rows": len(failed_row_indexes)},
            "consistency": {"rule_violations": consistency_violations},
            "referential_integrity": {"rule_violations": referential_violations},
            "freshness": freshness,
        },
        "limitations": ["Exactitud respecto a la realidad requiere una fuente de referencia autorizada.", "La actualidad solo se calcula para columnas datetime ya tipadas."],
    }


def _json_safe(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def convert(value: Any) -> Any:
        if value is None or value is pd.NA or value is pd.NaT:
            return None
        if isinstance(value, (pd.Timestamp, datetime, date)):
            return value.isoformat()
        if isinstance(value, np.generic):
            value = value.item()
        if isinstance(value, float) and not np.isfinite(value):
            return None
        try:
            if pd.isna(value):
                return None
        except (TypeError, ValueError):
            pass
        return value
    return [{str(key): convert(value) for key, value in row.items()} for row in records]


def preview_payload(frame: pd.DataFrame, *, offset: int = 0, limit: int = 50) -> dict[str, Any]:
    if offset < 0 or limit < 1 or limit > MAX_PREVIEW_ROWS:
        raise TransformationError(f"La vista previa debe tener entre 1 y {MAX_PREVIEW_ROWS} filas.")
    records = frame.iloc[offset:offset + limit].to_dict(orient="records")
    return {
        "rows": len(frame), "columns": [str(name) for name in frame.columns],
        "dtypes": {str(name): str(frame[name].dtype) for name in frame.columns},
        "offset": offset, "limit": limit, "records": _json_safe(records),
        "truncated": offset + limit < len(frame),
    }