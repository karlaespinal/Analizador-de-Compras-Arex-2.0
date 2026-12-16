"""Esquemas de consulta paginada y exportación para Datos lineal."""

from typing import Any

from pydantic import BaseModel, Field


class DataQueryRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=64)
    search: str = Field(default="", max_length=200)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=100)


class DataExportRequest(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=64)
    search: str = Field(default="", max_length=200)


class DataQueryResponse(BaseModel):
    records: list[dict[str, Any]]
    total_rows: int
    page: int
    page_size: int
    total_pages: int
    search: str