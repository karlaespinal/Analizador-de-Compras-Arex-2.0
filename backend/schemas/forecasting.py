"""Esquemas de solicitudes para pronóstico de ventas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.carga import ROLES

FORECAST_MAPPING_ROLES = (*ROLES, "ventas_ultimo", "ventas_actual")
ForecastLevel = Literal["codigo", "familia", "marca"]
ForecastMethod = Literal[
    "auto", "sma", "wma", "ses", "mean", "naive", "seasonal_naive", "holt", "holt_winters", "croston", "sba", "tsb",
]


class ForecastSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=64)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    level: ForecastLevel
    query: str = Field(default="", max_length=120)
    limit: int = Field(default=10, ge=1, le=20)

    @field_validator("mapping")
    @classmethod
    def validate_mapping(cls, value: dict[str, str | None]) -> dict[str, str | None]:
        if len(value) > len(FORECAST_MAPPING_ROLES) or set(value) - set(FORECAST_MAPPING_ROLES):
            raise ValueError("El mapeo contiene campos no reconocidos.")
        if any(column is not None and (not column.strip() or len(column) > 256) for column in value.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        return value


class ForecastAnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=64)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    level: ForecastLevel
    selection: str = Field(min_length=1, max_length=256)
    method: ForecastMethod = "auto"
    window: Literal[3, 6, 12] = 12
    horizon: Literal[1, 2, 3] = 3

    @field_validator("mapping")
    @classmethod
    def validate_mapping(cls, value: dict[str, str | None]) -> dict[str, str | None]:
        if len(value) > len(FORECAST_MAPPING_ROLES) or set(value) - set(FORECAST_MAPPING_ROLES):
            raise ValueError("El mapeo contiene campos no reconocidos.")
        if any(column is not None and (not column.strip() or len(column) > 256) for column in value.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        return value
