"""Contratos de la edición temporal de Datos lineal."""

from typing import Any, Literal

from pydantic import BaseModel, Field


EditOperation = Literal[
    "separar_por_delimitador",
    "convertir_tipo",
    "concatenar_columnas",
    "eliminar_duplicados",
    "limpiar_espacios",
    "eliminar_filas_vacias",
    "eliminar_columnas_vacias",
    "reemplazar_valores",
    "eliminar_columnas",
    "renombrar_columna",
    "gestionar_nulos",
]


class DataEditorRequest(BaseModel):
    operation: EditOperation
    parameters: dict[str, Any] = Field(default_factory=dict)
    expected_version: int = Field(ge=0)


class DataEditorResponse(BaseModel):
    dataset_id: str
    filename: str
    rows: list[dict[str, Any]]
    columns: list[str]
    total_rows: int
    page: int
    page_size: int
    total_pages: int
    search: str
    original_rows: int
    history: list[dict[str, Any]]
    can_undo: bool
    changes_pending: bool
    version: int
    last_summary: str | None = None


class DataEditorVersionRequest(BaseModel):
    expected_version: int = Field(ge=0)