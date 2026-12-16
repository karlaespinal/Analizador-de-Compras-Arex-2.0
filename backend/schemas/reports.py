"""Contratos de API para presentaciones y reportes ejecutivos."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExecutiveReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=64)
    company: str = Field(min_length=1, max_length=140)
    project: str = Field(min_length=1, max_length=140)
    responsible: str = Field(default="", max_length=140)
    objective: str = Field(min_length=1, max_length=1000)
    depth: Literal["Ejecutiva", "Analítica", "Detallada"] = "Analítica"
    template_id: Literal[
        "executive_board",
        "bi_study",
        "procurement_strategy",
        "inventory_intelligence",
        "strategic_research",
    ] = "executive_board"
    include_annexes: bool = False

    @field_validator("company", "project", "objective")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El campo no puede estar vacío.")
        return value

    @field_validator("responsible")
    @classmethod
    def strip_optional_responsible(cls, value: str) -> str:
        return value.strip()