"""Edición transaccional del detalle ya calculado para archivos y resultados SQL."""
import ast
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter

import numpy as np
import pandas as pd

from core.proyectado import recalcular_detalle, ajustar_lote_pedido
from .changes import MANUAL, ADJUSTED, DELTA, REASON, SUGGESTED, _FormulaEvaluator, _is_json_scalar, transform

# Las columnas normalizadas contienen las cantidades consolidadas del artículo.
NUMERIC = {
    "stock": "Stock actual", "transito": "Stock en tránsito", "compra": "Compras abiertas",
    "pendiente_despacho": "Pendiente de despacho", "minimo": "Stock mínimo", "maximo": "Stock máximo",
    "costo": "Costo unitario", "precio_venta": "Precio de venta", "leadtime": "Lead time (días)",
    "venta_prom": "Venta promedio origen", "prediccion": "Predicción origen",
    "min_pedido_proveedor": "Mínimo proveedor origen", "multiplo_proveedor": "Múltiplo proveedor origen",
}
INPUTS = {**NUMERIC, "codigo": "Código", "descripcion": "Descripción", "marca": "Marca",
          "numero_interno": "Número interno", "descripcion_en": "Descripción en inglés",
          "fecha_llegada": "Fecha prev. de llegada"}
RESERVED = {MANUAL, ADJUSTED, REASON, DELTA, SUGGESTED}
STRUCTURE = {"rename_column", "delete_column", "hide_column", "show_column", "move_column"}


def _formula(expression, aliases):
    if not isinstance(expression, str) or not 0 < len(expression) <= 500:
        raise ValueError("Indica una fórmula de hasta 500 caracteres.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError("Sintaxis de fórmula inválida.") from exc
    refs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = aliases.get(node.value, node.value)
            refs.add(node.value)
    return ast.unparse(tree), refs


def _refresh_formulas(frame, detail):
    if len(detail.formulas) > 50:
        raise ValueError("Se permiten hasta 50 columnas con fórmula.")
    graph = {}
    for name, expression in detail.formulas.items():
        _, refs = _formula(expression, {})
        if refs - set(frame) or refs & detail.removed:
            raise ValueError(f"Revisa las columnas de las que depende {name}.")
        graph[name] = refs & detail.formulas.keys()
    try:
        for name in TopologicalSorter(graph).static_order():
            value = _FormulaEvaluator(frame).evaluate(detail.formulas[name])
            if np.iscomplexobj(value):
                raise ValueError("Resultado no real.")
            frame[name] = pd.Series(value, index=frame.index).replace([np.inf, -np.inf], np.nan)
    except CycleError as exc:
        raise ValueError("Hay una dependencia circular entre fórmulas.") from exc
    except (ArithmeticError, TypeError, SyntaxError) as exc:
        raise ValueError("La fórmula no se puede calcular.") from exc


def _layout(frame, detail, op, retained):
    kind, name = op["op"], op.get("column")
    extra = {"rename_column": {"new_name"}, "move_column": {"position"}}.get(kind, set())
    if set(op) != {"op", "column"} | extra or name not in frame or name in detail.removed:
        raise ValueError("Columna o parámetros de presentación no válidos.")
    if kind == "rename_column":
        label = (op["new_name"] or "").strip()
        if not label or label in (set(frame) - {name}) or label in detail.labels.values():
            raise ValueError("El nuevo nombre está vacío o ya existe.")
        detail.labels[name] = label
    elif kind == "move_column":
        columns = list(frame)
        columns.remove(name)
        position = op["position"]
        visible = [c for c in columns if c not in detail.hidden | detail.removed]
        if not position or position > len(visible) + 1:
            raise ValueError("La posición debe estar dentro del detalle visible.")
        columns.insert(columns.index(visible[position - 1]) if position <= len(visible) else len(columns), name)
        frame = frame.loc[:, columns].copy()
    elif kind == "show_column":
        detail.hidden.discard(name)
    elif kind == "hide_column":
        detail.hidden.add(name)
    else:
        if name == "Código":
            raise ValueError("Conserva el identificador de artículo. Puedes ocultarlo.")
        detail.hidden.discard(name)
        detail.labels.pop(name, None)
        if name in retained:
            detail.removed.add(name)
        else:
            detail.formulas.pop(name, None)
            frame = frame.drop(columns=name)
            if detail.deleted is not None:
                detail.deleted = detail.deleted.drop(columns=name, errors="ignore")
    if not (set(frame) - detail.hidden - detail.removed):
        raise ValueError("Conserva al menos una columna visible.")
    return frame


def _validate_code(frame):
    codes = frame["Código"].astype("string").str.strip()
    if codes.isna().any() or codes.eq("").any() or codes.duplicated().any():
        raise ValueError("El código debe ser único y no puede estar vacío.")


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(float(value)) or value < 0:
        raise ValueError("Indica una cantidad numérica no negativa.")
    return float(value)


def _add(frame, detail, op, result, aliases, mirrors, numeric, protected):
    if "Código" not in frame:
        raise ValueError("El resultado no tiene Código.")
    if set(op) == {"op", "filters"} and op["filters"]:
        from .selection import mask_for
        deleted = detail.deleted
        if deleted is None:
            raise ValueError("No hay artículos retirados para recuperar.")
        selected = mask_for(deleted, op["filters"])
        if not selected.any():
            raise ValueError("Ningún artículo retirado coincide.")
        row = deleted.loc[selected].reindex(columns=frame.columns)
        detail.deleted = deleted.loc[~selected].copy() if not selected.all() else None
    elif set(op) == {"op", "code"} and op["code"]:
        deleted = detail.deleted
        if deleted is None or deleted["Código"].eq(op["code"]).sum() != 1:
            raise ValueError("El código no está entre los artículos retirados. Para uno nuevo indica values.")
        selected = deleted["Código"].eq(op["code"])
        row = deleted.loc[selected].reindex(columns=frame.columns)
        detail.deleted = deleted.loc[~selected].copy() if not selected.all() else None
    elif set(op) == {"op", "values"} and isinstance(op["values"], dict):
        values = {}
        for label, value in op["values"].items():
            name = aliases.get(label, label)
            if name not in frame or name in protected | detail.removed or not _is_json_scalar(value):
                raise ValueError(f"Campo no editable o desconocido: {label}.")
            if name in values:
                raise ValueError("Campos duplicados en el nuevo artículo.")
            for key in mirrors.get(name, {name}):
                values[key] = _number(value) if name in numeric else value
        if not isinstance(values.get("Código"), str) or not values["Código"].strip():
            raise ValueError("Incluye Código como texto en values.")
        row = pd.DataFrame([values])
    else:
        raise ValueError("Usa values para crear un artículo o code para recuperar uno retirado.")
    # No incorporar columnas completamente vacías al inferir tipos para la fila añadida.
    row = row.dropna(axis=1, how="all")
    frame = pd.concat([frame, row], ignore_index=True)
    _validate_code(frame)
    return frame


def _recalculate(frame, result):
    if result.config and result.input_columns:
        # Los insumos vacíos se muestran vacíos; solo el cálculo utiliza los valores por defecto.
        missing = {}
        for column in NUMERIC.values():
            empty = frame[column].isna()
            if empty.any():
                missing[column] = empty
                frame.loc[empty, column] = result.config["leadtime"] if column == "Lead time (días)" else 0
        frame = recalcular_detalle(frame, result.mapping or {}, result.config, list(result.sales_columns))
        for column, empty in missing.items():
            frame.loc[empty, column] = np.nan
    if ADJUSTED in frame:
        manual = frame[REASON].notna() if REASON in frame else frame[ADJUSTED].notna()
        requested = frame[MANUAL].fillna(frame[ADJUSTED]) if MANUAL in frame else frame[ADJUSTED]
        adjusted = requested.where(manual, frame[SUGGESTED]).fillna(frame[SUGGESTED])
        if result.config and manual.any():
            adjusted.loc[manual] = ajustar_lote_pedido(frame.loc[manual], result.config, adjusted.loc[manual])
        frame[ADJUSTED] = adjusted
        frame[DELTA] = adjusted - frame[SUGGESTED]
    return frame


def edit_detail(result, operations, ctx, *, imported=None):
    frame = result.dataframe.reset_index(drop=True).copy()
    state = result.detail
    detail = replace(state, labels=dict(state.labels), formulas=dict(state.formulas),
                     hidden=set(state.hidden), removed=set(state.removed))
    mirrors = {}
    numeric = (set(NUMERIC.values()) | set(result.sales_columns)) & set(frame)
    for role, column in INPUTS.items():
        source = (result.mapping or {}).get(role)
        if source in frame and column in frame and source != column:
            mirrors[column] = mirrors[source] = {column, source}
            if column in numeric:
                numeric.add(source)
    protected = (set(result.calculated_columns) - set(result.input_columns) - set(INPUTS.values())) | RESERVED
    if result.config and result.input_columns:
        protected.update({"Stock considerado", "Disponibilidad proyectada", "Inventario comprometido",
                          "Necesidad antes de múltiplos", "Venta promedio mensual", "Desviación estándar",
                          "Efectividad de ventas (%)", "Meses con ventas", "Unidades vendidas histórico",
                          "Tendencia", "Tendencia (%)", "Comentario de tendencia", "Estado de compra",
                          "Comentario de Arex", "ABC calculada", "Rentabilidad estimada", "Aviso ABC"})
        if result.config.get("usar_abc") and (result.mapping or {}).get("abc_sistema") != "Categoría ABC":
            protected.add("Categoría ABC")
    if (result.config or {}).get("demanda_publicada"):
        protected.update({"Pronóstico central", "Método predictivo", "Demanda predictiva mensual", "maestro",
                          "codigo", "Código", "almacen", "unidad", "fecha_snapshot", "leadtime", "Lead time (días)"})
        if any(op.get("op") in {"add_row", "delete_rows"} for op in operations):
            raise ValueError("Recalcula el escenario para modificar los artículos vinculados al pronóstico.")
    retained = protected | set(INPUTS.values()) | set(result.sales_columns) | set((result.mapping or {}).values())
    summaries, touched = [], set()
    for raw in operations:
        aliases = {v: k for k, v in detail.labels.items()}
        op = dict(raw)
        kind = op["op"]
        if kind in {"add_row", "delete_rows", "recalculate_rows"} and len(operations) != 1:
            raise ValueError("Confirma los cambios de filas por separado.")
        name = op.get("column")
        if name is not None:
            if not name.strip() or name != name.strip():
                raise ValueError("Usa un nombre de columna sin espacios en los extremos.")
            name = op["column"] = aliases.get(name, name)
            if name in detail.removed:
                raise ValueError("La columna ya se eliminó del detalle.")
        if "where_column" in op:
            op["where_column"] = aliases.get(op["where_column"], op["where_column"])
        if "filters" in op:
            op["filters"] = [dict(f, column=aliases.get(f["column"], f["column"])) for f in op["filters"]]
        ids = range(len(frame))
        recalc = False
        if kind in {"add_value_column", "add_formula_column"} and name in protected:
            raise ValueError("Nombre reservado para los indicadores de compra.")
        if kind in STRUCTURE:
            frame = _layout(frame, detail, op, retained)
        elif kind in {"add_formula_column", "update_formula"}:
            if set(op) != {"op", "column", "formula"} or not name or name in RESERVED:
                raise ValueError("Revisa el nombre y la fórmula.")
            if (kind == "add_formula_column" and name in frame) or (kind == "update_formula" and name not in detail.formulas):
                raise ValueError("Solo puedes reemplazar una fórmula personalizada existente.")
            detail.formulas[name] = _formula(op["formula"], aliases)[0]
            if name not in frame:
                frame[name] = np.nan
        elif kind == "add_row":
            first = len(frame)
            quantity = op.pop("quantity", None)
            if "values" in op and isinstance(op["values"], dict):
                code = op["values"].get("Código")
                if code and detail.deleted is not None and detail.deleted["Código"].eq(code).any():
                    if len(op["values"]) != 1:
                        raise ValueError("Recupera primero el artículo retirado por code para conservar sus datos.")
                    op = dict(op="add_row", code=code)
            if imported is None:
                frame = _add(frame, detail, op, result, aliases, mirrors, numeric, protected | detail.formulas.keys())
            else:
                rows = imported.reindex(columns=frame.columns)
                frame = pd.concat([frame, rows], ignore_index=True)
                _validate_code(frame)
                if detail.deleted is not None:
                    remaining = detail.deleted.loc[~detail.deleted["Código"].isin(rows["Código"])]
                    detail.deleted = None if remaining.empty else remaining.copy()
            ids = list(range(first, len(frame)))
            if quantity is not None:
                if len(ids) != 1 or SUGGESTED not in frame:
                    raise ValueError("Indica una cantidad para un solo artículo con sugerido.")
                if ADJUSTED not in frame:
                    frame[ADJUSTED] = frame[SUGGESTED].astype(float)
                frame.loc[ids, MANUAL] = _number(quantity)
                frame.loc[ids, ADJUSTED] = quantity
                frame.loc[ids, REASON] = "Ajuste al agregar el artículo"
            recalc = True
        elif kind == "recalculate_rows":
            if set(op) != {"op"}:
                raise ValueError("El recálculo se aplica a todo el detalle.")
            recalc = True
        else:
            if name in detail.formulas:
                raise ValueError("Usa update_formula para cambiar una columna calculada.")
            if kind == "clear_value":
                if "value" in op or not any(op.get(k) for k in ("where_column", "filters", "previous", "current_view", "selected_rows")):
                    raise ValueError("Indica qué celdas vaciar.")
                op.update(op="update_rows", value=None)
            if name in numeric and kind == "clear_value":
                frame[name] = frame[name].astype(float)
            elif name in numeric and kind in {"set_value", "replace_value", "update_row", "update_rows", "conditional_update"}:
                field = "new_value" if kind == "replace_value" else "value"
                if field not in op:
                    raise ValueError("Indica el valor numérico.")
                op[field] = _number(op[field])
                if not op[field].is_integer():
                    frame[name] = frame[name].astype(float)
            if name in mirrors.get("Código", {"Código"}) and (kind != "update_row" or not isinstance(op.get("value"), str)):
                raise ValueError("Cambia el código de un solo artículo con update_row y un texto único.")
            if name in mirrors.get("Código", set()):
                frame[name] = frame[name].astype(object)
            before = frame
            frame, summary, ids = transform(frame, [op], ctx, replace(result, calculated_columns=tuple(protected)))
            if "resolved_filters" in summary[0]:
                raw = {**raw, "resolved_filters": summary[0]["resolved_filters"]}
            if kind == "delete_rows":
                deleted = before.loc[ids]
                detail.deleted = pd.concat([detail.deleted, deleted], ignore_index=True)
                frame = frame.reset_index(drop=True)
                recalc = True
            elif name in frame and kind != "add_value_column":
                for other in mirrors.get(name, set()) - {name}:
                    if name in numeric and pd.api.types.is_float_dtype(frame[name]):
                        frame[other] = pd.to_numeric(frame[other], errors="coerce").astype(float)
                    if name in mirrors.get("Código", set()):
                        frame[other] = frame[other].astype(object)
                    frame.loc[ids, other] = frame.loc[ids, name]
                if name in mirrors.get("Código", {"Código"}):
                    _validate_code(frame)
                recalc = name in numeric or name == (result.mapping or {}).get("abc_sistema")
        if recalc:
            frame = _recalculate(frame, result)
        _refresh_formulas(frame, detail)
        touched.update(ids)
        summaries.append({**raw, "affected_rows": len(ids)})
    labels = {
        "add_row": "Agregar artículo", "delete_rows": "Eliminar artículos", "recalculate_rows": "Recalcular",
        "rename_column": "Renombrar", "move_column": "Mover", "delete_column": "Eliminar columna",
        "hide_column": "Ocultar", "show_column": "Mostrar", "add_value_column": "Crear columna",
        "update_formula": "Modificar fórmula", "add_formula_column": "Crear fórmula", "clear_value": "Vaciar",
    }
    detail.description = " · ".join(
        f"{labels.get(s['op'], 'Editar')} {s.get('column', '')} ({s['affected_rows']})" for s in summaries
    )
    return frame, detail, summaries, sorted(touched)
