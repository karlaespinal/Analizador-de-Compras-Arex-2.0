"""Esquemas de respuesta del módulo Datos lineal."""

from typing import Any

from pydantic import BaseModel


class DataPreviewResponse(BaseModel):
    version: int = 0
    dataset_id: str
    filename: str
    rows: int
    columns: list[str]
    mapping: dict[str, str | None]
    preview: list[dict[str, Any]]
    sheets: list[str]
    selected_sheet: str | None
    header_row: int
    preview_limit: int
    provenance: dict[str, Any] | None = None