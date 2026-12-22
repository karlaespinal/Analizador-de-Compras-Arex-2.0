"""Contratos Dashboard para consumo de versiones publicadas."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.schemas.consolidation_analytics import AnalyticsFilter, AnalyticsQueryRequest


class PublishedDashboardQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    query: AnalyticsQueryRequest


class PublishedDashboardDrillthroughRequest(PublishedDashboardQueryRequest):
    measure_id: str = Field(min_length=1, max_length=64)
    dimension_keys: dict[str, Any] = Field(default_factory=dict, max_length=10)
    columns: list[str] = Field(default_factory=list, max_length=25)
    offset: int = Field(default=0, ge=0, le=1_000_000)
    limit: int = Field(default=50, ge=1, le=100)
    search: str = Field(default="", max_length=120)

    @field_validator("columns")
    @classmethod
    def unique_columns(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value) or any(not item.strip() or len(item) > 200 for item in value):
            raise ValueError("Las columnas del detalle deben ser únicas y válidas.")
        return value


class DashboardWidgetDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=120)
    query: AnalyticsQueryRequest

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Cada visualización requiere un título.")
        return value


class DashboardLayoutItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widget_id: str = Field(min_length=1, max_length=64)
    x: int = Field(default=0, ge=0, le=11)
    y: int = Field(default=0, ge=0, le=100)
    width: int = Field(default=6, ge=1, le=12)
    height: int = Field(default=3, ge=1, le=12)


class DashboardDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    widgets: list[DashboardWidgetDefinition] = Field(min_length=1, max_length=12)
    layout: list[DashboardLayoutItem] = Field(default_factory=list, max_length=12)
    shared_filters: list[AnalyticsFilter] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unique_widget_ids(self) -> "DashboardDefinition":
        widget_ids = [item.widget_id for item in self.widgets]
        layout_ids = [item.widget_id for item in self.layout]
        if len(widget_ids) != len(set(widget_ids)) or len(layout_ids) != len(set(layout_ids)):
            raise ValueError("Los identificadores de visualización deben ser únicos.")
        if set(layout_ids) - set(widget_ids):
            raise ValueError("La distribución referencia una visualización inexistente.")
        return self


class SavedDashboardCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_id: UUID
    version: int = Field(ge=1)
    expected_snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(min_length=1, max_length=120)
    definition: DashboardDefinition

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre del dashboard es obligatorio.")
        return value


class SavedDashboardUpdateRequest(SavedDashboardCreateRequest):
    expected_revision: int = Field(ge=1)