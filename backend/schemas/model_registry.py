"""Contratos públicos para el catálogo versionado de modelos empresariales."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ModelRegistryDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_project_revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    category: str = Field(min_length=1, max_length=80)

    @field_validator("name", "category")
    @classmethod
    def clean_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre y la categoría son obligatorios.")
        return value


class ModelRegistryValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class ModelRegistryPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    accept_warnings: bool = False


class ModelRegistryArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
