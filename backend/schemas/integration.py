"""Contratos del flujo web de integración de archivos."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class IntegrationSourceResponse(BaseModel):
    source_id: str
    filename: str
    sheets: list[str]
    sheet: str | None
    header_row: int
    rows: int
    columns: list[str]
    preview: list[dict[str, Any]]


class IntegrationSessionResponse(BaseModel):
    integration_id: str
    sources: list[IntegrationSourceResponse]


class IntegrationSourceReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet: str | None = None
    header_row: int = Field(default=1, ge=1, le=50)


class IntegrationConnector(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal_column: str = Field(min_length=1, max_length=256)
    source_column: str = Field(min_length=1, max_length=256)


class IntegrationSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    connectors: list[IntegrationConnector] = Field(min_length=1, max_length=20)
    columns: list[str] = Field(min_length=1, max_length=500)
    duplicate_policy: Literal["all", "first", "last"] = "all"

    @model_validator(mode="after")
    def unique_source_columns(self) -> "IntegrationSourceConfig":
        principal_columns = [item.principal_column for item in self.connectors]
        source_columns = [item.source_column for item in self.connectors]
        if len(set(principal_columns)) != len(principal_columns) or len(set(source_columns)) != len(source_columns):
            raise ValueError("Cada conector debe usar columnas distintas en ambos archivos.")
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("No repitas columnas de salida.")
        return self


class IntegrationOperationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    principal_source_id: str = Field(min_length=1, max_length=64)
    method: Literal["left", "inner", "outer"] = "left"
    normalize: bool = False
    sources: list[IntegrationSourceConfig] = Field(min_length=1, max_length=9)

    @model_validator(mode="after")
    def unique_sources(self) -> "IntegrationOperationRequest":
        source_ids = [item.source_id for item in self.sources]
        if self.principal_source_id in source_ids or len(set(source_ids)) != len(source_ids):
            raise ValueError("Cada fuente secundaria debe aparecer una sola vez y ser distinta de la principal.")
        return self


class IntegrationAnalysisResponse(BaseModel):
    diagnostics: list[dict[str, Any]]


class IntegrationResultResponse(BaseModel):
    rows: int
    columns: list[str]
    page: int
    page_size: int
    total_pages: int
    records: list[dict[str, Any]]
    filename: str
    method: Literal["left", "inner", "outer"]