import ast
import numpy as np
import pandas as pd
from .selection import mask_for, resolve_filters

SUGGESTED = "Sugerido de compra"
ADJUSTED = "Cantidad ajustada"
MANUAL = "Cantidad manual"
REASON = "Motivo del ajuste"
DELTA = "Diferencia de compra"


def _is_json_scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, bool)) or (
        isinstance(value, (float, np.floating)) and bool(np.isfinite(value))
    )


class _FormulaEvaluator:
    """Evaluador de expresiones matemáticas sin eval, imports, código ni acceso de red."""

    def __init__(self, dataframe: pd.DataFrame):
        self.dataframe = dataframe
        self.nodes = 0

    def evaluate(self, expression: str):
        if len(expression) > 500:
            raise ValueError("La fórmula supera el límite permitido de 500 caracteres.")
        tree = ast.parse(expression, mode="eval")
        return self._node(tree.body)

    def _node(self, node):
        self.nodes += 1
        if self.nodes > 80:
            raise ValueError("La fórmula es demasiado compleja.")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value) if isinstance(node.value, int) and abs(node.value) > 1000000 else node.value
        if isinstance(node, ast.Call) and node.keywords:
            raise ValueError("No se permiten argumentos con nombre.")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "col" and len(node.args) == 1:
            name = node.args[0]
            if not isinstance(name, ast.Constant) or not isinstance(name.value, str) or name.value not in self.dataframe.columns:
                raise ValueError("La fórmula solicita una columna inexistente.")
            return pd.to_numeric(self.dataframe[name.value], errors="coerce")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"abs", "round"}:
            args = [self._node(arg) for arg in node.args]
            if node.func.id == "abs" and len(args) == 1:
                return abs(args[0])
            if node.func.id == "round" and len(args) in {1, 2} and (len(args) == 1 or isinstance(args[1], int) and -8 <= args[1] <= 8):
                return args[0].round(args[1] if len(args) == 2 else 0) if isinstance(args[0], pd.Series) else round(*args)
            raise ValueError("La función de redondeo tiene argumentos no válidos.")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = self._node(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod)):
            left, right = self._node(node.left), self._node(node.right)
            if isinstance(node.op, ast.Pow) and (not isinstance(right, (int, float)) or abs(right) > 8):
                raise ValueError("El exponente debe ser una constante entre -8 y 8.")
            if isinstance(node.op, ast.Add): return left + right
            if isinstance(node.op, ast.Sub): return left - right
            if isinstance(node.op, ast.Mult): return left * right
            if isinstance(node.op, ast.Div): return left / right
            if isinstance(node.op, ast.Pow): return left ** float(right)
            return left % right
        raise ValueError("Fórmula no permitida. Usa col(\"Nombre exacto\"), números, +, -, *, /, **, %, abs() o round().")


def _prepare_operations(dataframe: pd.DataFrame, operations: list[dict]) -> tuple[pd.DataFrame, list[dict], pd.Series]:
    if not isinstance(operations, list) or not operations or len(operations) > 10:
        raise ValueError("El plan debe incluir de 1 a 10 cambios explícitos.")
    updated = dataframe.copy(deep=True)
    summaries = []
    changed_rows = pd.Series(False, index=updated.index)
    for operation in operations:
        if not isinstance(operation, dict):
            raise ValueError("Cada cambio debe ser un objeto válido.")
        kind = operation.get("op")
        column = operation.get("column")
        if not isinstance(column, str) or not column.strip():
            raise ValueError("Cada cambio debe indicar una columna.")
        if kind == "add_value_column":
            if set(operation) != {"op", "column", "value"}:
                raise ValueError("La nueva columna de valor tiene argumentos no permitidos.")
            if column in updated.columns:
                raise ValueError(f"La columna {column!r} ya existe. Indica otro nombre para conservar el original.")
            value = operation["value"]
            if not _is_json_scalar(value):
                raise ValueError("El valor de la nueva columna debe ser texto, número, booleano o nulo.")
            updated[column] = value
            changed_rows[:] = True
            summaries.append({"op": kind, "column": column, "affected_rows": len(updated), "value": value})
            continue
        if kind == "add_formula_column":
            if set(operation) != {"op", "column", "formula"}:
                raise ValueError("El cambio de columna calculada tiene argumentos no permitidos.")
            if column in updated.columns:
                raise ValueError(f"La columna {column!r} ya existe. Indica otro nombre para conservar el original.")
            formula = operation["formula"]
            if not isinstance(formula, str):
                raise ValueError("La fórmula debe ser texto.")
            values = _FormulaEvaluator(updated).evaluate(formula)
            if isinstance(values, complex):
                raise ValueError("Resultado no real.")
            if not isinstance(values, pd.Series):
                values = pd.Series(values, index=updated.index)
            updated[column] = values.replace([np.inf, -np.inf], np.nan)
            changed_rows[:] = True
            summaries.append({"op": kind, "column": column, "affected_rows": len(updated), "formula": formula})
            continue
        raise ValueError("Operación de columna inválida.")
    if updated.empty or not len(updated.columns):
        raise ValueError("El resultado debe conservar filas y columnas.")
    memory = int(updated.memory_usage(index=True, deep=True).sum())
    if memory > 64 * 1024 * 1024:
        raise ValueError("El resultado propuesto supera el límite temporal de 64 MB.")
    return updated, summaries, changed_rows


def transform(df, operations, ctx, result=None):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 10:
        raise ValueError("Plan no válido.")
    original = df.reset_index(drop=True)
    frame = original.copy()
    touched = set()
    summaries = []
    reserved = {MANUAL, ADJUSTED, DELTA, REASON}
    for raw in operations:
        op = dict(raw)
        kind = op.pop("op")
        column = op.pop("column", None)
        if column is not None and (not isinstance(column, str) or not column.strip() or len(column) > 256):
            raise ValueError("Nombre inválido.")
        if kind in {"add_row", "delete_rows", "recalculate_rows"} and len(operations) != 1:
            raise ValueError("Separa las operaciones estructurales.")
        if kind == "add_row":
            key = op.pop("key", "Código")
            if key not in frame or column is not None:
                raise ValueError("Indica una clave existente.")
            row = op.get("values")
            if set(op) != {"values"} or not isinstance(row, dict) or set(row) != set(frame.columns):
                missing = sorted(set(frame.columns) - set(row or {})) if isinstance(row, dict) else list(frame.columns)
                raise ValueError("Revisa los campos. Faltan " + ", ".join(map(str, missing[:10])))
            if not all(_is_json_scalar(v) and not (isinstance(v, str) and v.startswith("="))
                       for v in row.values()):
                raise ValueError("Valores inválidos.")
            from backend.services.data_editor import _typed_value
            row = {k: _typed_value(frame[k], v) if v is not None and not pd.api.types.is_object_dtype(frame[k]) else v
                   for k, v in row.items()}
            if pd.isna(row[key]) or not str(row[key]).strip() or frame[key].astype(str).str.strip().eq(str(row[key]).strip()).any():
                raise ValueError("Clave vacía o duplicada.")
            frame = pd.concat([frame, pd.DataFrame([row])], ignore_index=True)
            mask = pd.Series(frame.index == len(frame)-1)
        elif kind == "recalculate_rows":
            raise ValueError("Solo se recalculan los indicadores en Proyectado.")
        elif kind in {"add_value_column", "add_formula_column"}:
            if column in reserved:
                raise ValueError("Nombre reservado.")
            frame, _, mask = _prepare_operations(frame, [raw])
        else:
            if result and kind not in {"delete_rows", "update_row"} and column == "Código":
                raise ValueError("No se puede modificar la clave del resultado.")
            if kind != "delete_rows" and column not in frame:
                raise ValueError("Columna desconocida.")
            if result and (column in reserved or (column in result.calculated_columns and column != SUGGESTED)):
                raise ValueError("Edita los insumos del detalle para recalcular este indicador.")
            filters = op.pop("filters", [])
            if not isinstance(filters, list) or len(filters) > 12:
                raise ValueError("Filtros inválidos.")
            previous = op.pop("previous", False)
            if not isinstance(previous, bool):
                raise ValueError("Selección inválida.")
            current_view = op.pop("current_view", False)
            selected_rows = op.pop("selected_rows", False)
            filters = resolve_filters(ctx, "proyectado" if result else "datos",
                                      dict(previous=previous, selected_rows=selected_rows, current_view=current_view, filters=filters))
            if previous or current_view or selected_rows:
                raw = {**raw, "resolved_filters": filters}
            if "where_column" in op:
                if "where_value" not in op:
                    raise ValueError("Falta el valor de la condición.")
                filters = filters + [dict(column=op.pop("where_column"), value=op.pop("where_value"))]
            if kind == "replace_value":
                if set(op) != {"old_value", "new_value"}:
                    raise ValueError("Reemplazo incompleto.")
                filters = filters + [dict(column=column, value=op.pop("old_value"))]
                op["value"] = op.pop("new_value")
            if not filters and (kind != "set_value" or previous):
                raise ValueError("Especifica un filtro explícito.")
            if any("projection_view" in f for f in filters):
                from .orchestrator import public_frame
                if len(public_frame(original).columns) != len(original.columns):
                    raise ValueError("Usa criterios explícitos en una fuente con columnas reservadas.")
            mask = mask_for(original, filters)
            if mask.sum() > 1 and any(str(f.get("column", "")).casefold() in {"sku", "codigo", "código"}
                                      and f.get("operator", "eq") == "eq" for f in filters):
                raise ValueError("Código duplicado. Añade otro criterio para identificar la fila.")
            if not mask.any() or (kind == "update_row" and mask.sum() != 1):
                raise ValueError("Selección vacía o ambigua.")
            if kind == "delete_rows":
                if op or column or mask.all():
                    raise ValueError("Eliminación inválida.")
                frame = frame.loc[~mask]
            else:
                adjusted = result and column == SUGGESTED
                reason = op.pop("reason", "Ajuste manual confirmado") if adjusted else None
                target = ADJUSTED if adjusted else column
                if adjusted and target not in frame:
                    frame[target] = frame[column].astype(float)
                if set(op) != {"value"} or not _is_json_scalar(op["value"]):
                    raise ValueError("Valor o argumentos no válidos.")
                value = op["value"]
                if kind in {"increase_percentage", "decrease_percentage", "multiply_values"}:
                    if type(value) not in (float, int) or not 0 <= value <= 10000 or (kind == "decrease_percentage" and value > 100):
                        raise ValueError("Factor inválido.")
                    factor = value if kind == "multiply_values" else 1 + (1 if kind == "increase_percentage" else -1)*value/100
                    value = pd.to_numeric(frame.loc[mask, target], errors="raise").astype(float) * factor
                    if not np.isfinite(value).all():
                        raise ValueError("Resultado no finito.")
                    if pd.api.types.is_integer_dtype(frame[target]):
                        frame[target] = frame[target].astype(float)
                elif kind not in {"update_row", "update_rows", "set_value", "replace_value", "conditional_update"}:
                    raise ValueError("Operación desconocida.")
                if (not result and not isinstance(value, pd.Series) and value is not None
                        and not pd.api.types.is_object_dtype(frame[target])):
                    from backend.services.data_editor import _typed_value
                    value = _typed_value(frame[target], value)
                if adjusted:
                    if not isinstance(reason, str) or not reason.strip() or not isinstance(value, (int, float, pd.Series)) or isinstance(value, bool):
                        raise ValueError("Cantidad o motivo inválido.")
                    if np.any(value < 0):
                        raise ValueError("Cantidad negativa.")
                    if MANUAL not in frame:
                        frame[MANUAL] = np.nan
                    frame.loc[mask, MANUAL] = value
                    if result.config:
                        from core.proyectado import ajustar_lote_pedido
                        selected = frame.loc[mask]
                        value = ajustar_lote_pedido(selected, result.config, pd.Series(value, index=selected.index))
                    else:
                        value = np.ceil(value)
                    frame.loc[mask, REASON] = reason[:250]
                frame.loc[mask, target] = value
        touched.update(mask[mask].index)
        summaries.append({**raw, "affected_rows": int(mask.sum())})
    if result and ADJUSTED in frame:
        frame[ADJUSTED] = frame[ADJUSTED].fillna(frame[SUGGESTED])
        frame[DELTA] = frame[ADJUSTED] - frame[SUGGESTED]
    if frame.columns.has_duplicates:
        raise ValueError("Columnas duplicadas. Revisa el origen.")
    return frame, summaries, sorted(touched)
