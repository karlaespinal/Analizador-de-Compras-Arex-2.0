"""Esquemas de respuesta del Dashboard."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.carga import ROLES

DASHBOARD_MAPPING_ROLES = (*ROLES, "ventas_ultimo", "ventas_actual")


class DashboardAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=64)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    granularity: Literal["Diaria", "Mensual", "Anual"] = "Mensual"
    sales_months: int | None = Field(None, ge=1, le=120, strict=True)
    filters: dict[str, str | list[str]] = Field(default_factory=dict, max_length=10)
    include_transit: bool = False

    @field_validator("mapping")
    @classmethod
    def validate_mapping(cls, value: dict[str, str | None]) -> dict[str, str | None]:
        if len(value) > len(DASHBOARD_MAPPING_ROLES):
            raise ValueError("El mapeo contiene demasiados campos.")
        if set(value) - set(DASHBOARD_MAPPING_ROLES):
            raise ValueError("El mapeo contiene roles no reconocidos.")
        if any(column is not None and (not column.strip() or len(column) > 256) for column in value.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        return value


class DashboardSummaryResponse(BaseModel):
    filename: str
    rows: int
    columns: list[str]
    mapping: dict[str, str | None]
    summary: dict[str, int | float]
    stock_distribution: dict[str, int]
    sheets: list[str]
    selected_sheet: str | None
    header_row: int