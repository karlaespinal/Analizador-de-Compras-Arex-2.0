"""Casos de uso web para editar una copia temporal con el motor heredado."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from backend.schemas.data_editor import DataEditorResponse, EditOperation
from backend.services.data_sessions import (
    DataSession,
    access_data_session,
    matching_row_positions,
    update_data_session_frames,
)
from core.edicion_datos import (
    ResultadoEdicion,
    concatenar_columnas,
    convertir_tipo,
    eliminar_columnas,
    eliminar_columnas_vacias,
    eliminar_duplicados,
    eliminar_filas_vacias,
    gestionar_nulos,
    limpiar_espacios,
    reemplazar_valores,
    renombrar_columna,
    separar_por_delimitador,
    MAX_HISTORIAL,
)


class DataEditorConflict(ValueError):
    """La versión temporal cambió desde que el navegador la consultó."""


def _columnas(parameters: dict[str, Any], key: str, *, required: bool = True) -> list[str] | None:
    values = parameters.get(key)
    if values is None and not required:
        return None
    if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
        raise ValueError(f"El parámetro «{key}» debe ser una lista de columnas.")
    return values


def _as_text(parameters: dict[str, Any], key: str, *, default: str | None = None) -> str:
    value = parameters.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"El parámetro «{key}» debe ser texto.")
    return value


def _as_bool(parameters: dict[str, Any], key: str, *, default: bool = False) -> bool:
    value = parameters.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"El parámetro «{key}» debe ser verdadero o falso.")
    return value


def _require_confirmation(parameters: dict[str, Any]) -> None:
    if not _as_bool(parameters, "confirmar"):
        raise ValueError("Confirma explícitamente esta operación antes de aplicarla.")


def _typed_value(series: pd.Series, value: Any) -> Any:
    """Interpreta las entradas del editor igual que la UI Streamlit heredada."""
    text = str(value)
    if pd.api.types.is_bool_dtype(series.dtype):
        accepted = {"true": True, "verdadero": True, "1": True, "false": False, "falso": False, "0": False}
        normalized = text.strip().casefold()
        if normalized not in accepted:
            raise ValueError("Para una columna lógica, indica true/false o verdadero/falso.")
        return accepted[normalized]
    if pd.api.types.is_integer_dtype(series.dtype) or pd.api.types.is_float_dtype(series.dtype):
        parsed = pd.to_numeric(text, errors="raise")
        if pd.api.types.is_integer_dtype(series.dtype):
            if not np.isfinite(float(parsed)) or not float(parsed).is_integer():
                raise ValueError("El valor debe ser un número entero para esa columna.")
            return int(parsed)
        return float(parsed)
    if pd.api.types.is_datetime64_any_dtype(series.dtype):
        return pd.to_datetime(text, errors="raise")
    return text


def _calculate_result(
    dataframe: pd.DataFrame,
    operation: EditOperation,
    parameters: dict[str, Any],
) -> ResultadoEdicion:
    if operation == "separar_por_delimitador":
        delimiter = _as_text(parameters, "delimitador")
        divisions = parameters.get("max_divisiones", 0)
        if isinstance(divisions, bool) or not isinstance(divisions, int) or not 0 <= divisions <= 100:
            raise ValueError("El máximo de divisiones debe estar entre 0 y 100.")
        keep_original = _as_bool(parameters, "conservar_original", default=True)
        if not keep_original:
            _require_confirmation(parameters)
        return separar_por_delimitador(
            dataframe,
            _as_text(parameters, "columna"),
            delimiter,
            divisions or None,
            _columnas(parameters, "nombres", required=False),
            keep_original,
            _as_bool(parameters, "vacios_como_nulos"),
        )

    if operation == "convertir_tipo":
        thousands = parameters.get("separador_miles", ",")
        if thousands is not None and not isinstance(thousands, str):
            raise ValueError("El separador de miles no es válido.")
        return convertir_tipo(
            dataframe,
            _as_text(parameters, "columna"),
            _as_text(parameters, "tipo_destino", default="Texto"),
            _as_text(parameters, "formato_fecha", default="") or None,
            _as_text(parameters, "separador_decimal", default="."),
            thousands,
        )

    if operation == "concatenar_columnas":
        name = _as_text(parameters, "nombre_nueva")
        overwrite = _as_bool(parameters, "sobrescribir")
        if overwrite and name in dataframe.columns:
            _require_confirmation(parameters)
        return concatenar_columnas(
            dataframe,
            _columnas(parameters, "columnas") or [],
            name,
            _as_text(parameters, "separador", default=" "),
            _as_bool(parameters, "omitir_vacios", default=True),
            overwrite,
        )

    if operation == "eliminar_duplicados":
        _require_confirmation(parameters)
        subset = _columnas(parameters, "columnas", required=False)
        keep = parameters.get("conservar", "first")
        if keep is not False and keep not in ("first", "last"):
            raise ValueError("Selecciona conservar primera, última o eliminar todas las repeticiones.")
        return eliminar_duplicados(dataframe, subset or None, keep)

    if operation == "limpiar_espacios":
        return limpiar_espacios(
            dataframe,
            _columnas(parameters, "columnas", required=False) or None,
            _as_bool(parameters, "normalizar_repetidos", default=True),
        )

    if operation == "eliminar_filas_vacias":
        _require_confirmation(parameters)
        return eliminar_filas_vacias(dataframe)

    if operation == "eliminar_columnas_vacias":
        _require_confirmation(parameters)
        return eliminar_columnas_vacias(dataframe)

    if operation == "reemplazar_valores":
        selected = _columnas(parameters, "columnas") or []
        old_text = _as_text(parameters, "valor_anterior")
        new_text = _as_text(parameters, "valor_nuevo")
        old_values = {column: _typed_value(dataframe[column], old_text) for column in selected}
        new_values = {column: _typed_value(dataframe[column], new_text) for column in selected}
        return reemplazar_valores(dataframe, selected, old_values, new_values)

    if operation == "eliminar_columnas":
        _require_confirmation(parameters)
        return eliminar_columnas(dataframe, _columnas(parameters, "columnas") or [])

    if operation == "renombrar_columna":
        name = _as_text(parameters, "nuevo_nombre")
        overwrite = _as_bool(parameters, "sobrescribir")
        if overwrite and name in dataframe.columns and name != parameters.get("columna"):
            _require_confirmation(parameters)
        return renombrar_columna(dataframe, _as_text(parameters, "columna"), name, overwrite)

    if operation == "gestionar_nulos":
        strategy = _as_text(parameters, "estrategia", default="eliminar_filas")
        selected = _columnas(parameters, "columnas") or []
        if strategy == "eliminar_filas":
            _require_confirmation(parameters)
        fill_values: Any = _as_text(parameters, "valor_relleno", default="")
        if strategy == "rellenar":
            fill_values = {column: _typed_value(dataframe[column], fill_values) for column in selected}
        return gestionar_nulos(dataframe, selected, strategy, fill_values)

    raise ValueError("La operación de edición no está disponible.")


def _response(
    session: DataSession,
    *,
    search: str = "",
    page: int = 1,
    page_size: int = 25,
) -> DataEditorResponse:
    positions = matching_row_positions(session.dataframe, search)
    total_rows = len(session.dataframe) if positions is None else len(positions)
    total_pages = (total_rows + page_size - 1) // page_size
    start = (page - 1) * page_size
    page_positions = slice(start, start + page_size) if positions is None else positions[start : start + page_size]
    rows = json.loads(
        session.dataframe.iloc[page_positions].to_json(
            orient="records", date_format="iso", force_ascii=False
        )
    )
    original = session.original_dataframe if session.original_dataframe is not None else session.dataframe
    history = list(session.edit_history)
    return DataEditorResponse(
        dataset_id=session.dataset_id,
        filename=session.filename,
        rows=rows,
        columns=[str(column) for column in session.dataframe.columns],
        total_rows=total_rows,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        search=search,
        original_rows=len(original),
        history=history,
        can_undo=session.undo_dataframe is not None and bool(history),
        changes_pending=bool(history),
        version=session.edit_version,
        last_summary=history[-1]["resultado"] if history else None,
    )


def get_editor_state(
    dataset_id: str,
    owner_id: str,
    *,
    search: str = "",
    page: int = 1,
    page_size: int = 25,
) -> DataEditorResponse:
    with access_data_session(dataset_id, owner_id) as session:
        return _response(session, search=search, page=page, page_size=page_size)


def apply_editor_operation(
    dataset_id: str,
    owner_id: str,
    operation: EditOperation,
    parameters: dict[str, Any],
    expected_version: int,
) -> DataEditorResponse:
    with access_data_session(dataset_id, owner_id) as session:
        if session.edit_version != expected_version:
            raise DataEditorConflict("Los datos cambiaron en otra acción. Actualiza la vista antes de continuar.")

        result = _calculate_result(session.dataframe, operation, parameters)
        return commit_editor_result(session, result)


def commit_editor_result(session, result):
    """El llamador mantiene access_data_session y verifica la versión."""
    if result.df.columns.empty:
        raise ValueError("La operación no puede dejar el conjunto sin columnas.")

    original = session.original_dataframe if session.original_dataframe is not None else session.dataframe
    previous = session.dataframe
    update_data_session_frames(session, result.df, original, previous)
    session.edit_history.append({
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "operacion": result.operacion,
        "columnas": list(result.columnas_afectadas),
        "filas_afectadas": result.filas_afectadas,
        "resultado": result.resumen,
    })
    if len(session.edit_history) > MAX_HISTORIAL:
        del session.edit_history[:-MAX_HISTORIAL]
    session.edit_version += 1
    return _response(session)


def undo_editor_operation(
    dataset_id: str,
    owner_id: str,
    expected_version: int,
) -> DataEditorResponse:
    with access_data_session(dataset_id, owner_id) as session:
        if session.edit_version != expected_version:
            raise DataEditorConflict("Los datos cambiaron en otra acción. Actualiza la vista antes de continuar.")
        if session.undo_dataframe is not None and session.edit_history:
            original = session.original_dataframe
            update_data_session_frames(session, session.undo_dataframe, original, None)
            session.edit_history.pop()
            session.edit_version += 1
        return _response(session)


def reset_editor(
    dataset_id: str,
    owner_id: str,
    expected_version: int,
) -> DataEditorResponse:
    with access_data_session(dataset_id, owner_id) as session:
        if session.edit_version != expected_version:
            raise DataEditorConflict("Los datos cambiaron en otra acción. Actualiza la vista antes de continuar.")
        original = session.original_dataframe if session.original_dataframe is not None else session.dataframe
        update_data_session_frames(session, original, original, None)
        session.edit_history.clear()
        session.edit_version += 1
        return _response(session)