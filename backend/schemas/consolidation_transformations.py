"""Contratos de pipelines declarativos y reglas de calidad."""

from __future__ import annotations

import json
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PipelineStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=64)
    name: str = Field(default="", max_length=100)
    type: Literal[
        "filter", "sort", "select_columns", "rename_column", "drop_columns", "duplicate_column",
        "cast_column", "split_column", "concat_columns", "trim", "lower", "upper", "replace_values",
        "fill_null", "drop_duplicates", "drop_empty_rows", "round", "date_part", "calculated_column",
        "group_by", "append", "join",
    ]
    parameters: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True

    @model_validator(mode="after")
    def limit_parameters(self) -> "PipelineStep":
        try:
            encoded = json.dumps(self.parameters, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("Los parámetros del paso deben ser JSON válido.") from exc
        if len(encoded) > 16_384:
            raise ValueError("Los parámetros de cada paso no pueden superar 16 KiB.")
        return self


class PipelineUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=120)
    source_ids: list[str] = Field(default_factory=list, max_length=40)
    depends_on: list[str] = Field(default_factory=list, max_length=50)
    operations: list[PipelineStep] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_definition(self) -> "PipelineUpsertRequest":
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("El nombre del pipeline es obligatorio.")
        if not self.source_ids and not self.depends_on:
            raise ValueError("El pipeline requiere una fuente de entrada o una dependencia.")
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError("Las fuentes de entrada no pueden repetirse.")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError("Las dependencias no pueden repetirse.")
        if len(set(step.step_id for step in self.operations)) != len(self.operations):
            raise ValueError("Los identificadores de los pasos deben ser únicos.")
        return self


class PipelineDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)


class PipelinePreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)


class JoinDiagnosticRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_source_id: str = Field(min_length=1, max_length=64)
    right_source_id: str = Field(min_length=1, max_length=64)
    left_columns: list[str] = Field(min_length=1, max_length=5)
    right_columns: list[str] = Field(min_length=1, max_length=5)
    how: Literal["inner", "left", "right", "full", "left_semi", "left_anti"]
    columns: list[str] | None = Field(default=None, max_length=200)
    left_suffix: str = Field(default="_left", max_length=32)
    right_suffix: str = Field(default="_right", max_length=32)

    @model_validator(mode="after")
    def validate_keys(self) -> "JoinDiagnosticRequest":
        if self.left_source_id == self.right_source_id:
            raise ValueError("El join requiere dos fuentes distintas.")
        if len(self.left_columns) != len(self.right_columns):
            raise ValueError("Las claves de origen y destino deben tener la misma longitud.")
        if any(not item.strip() for item in [*self.left_columns, *self.right_columns]):
            raise ValueError("Las claves del join no pueden estar vacías.")
        if len(set(self.left_columns)) != len(self.left_columns) or len(set(self.right_columns)) != len(self.right_columns):
            raise ValueError("Las claves compuestas no pueden repetir columnas.")
        if not self.left_suffix and not self.right_suffix:
            raise ValueError("Al menos uno de los sufijos de columnas debe ser distinto de vacío.")
        return self


class QualityRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    source_id: str = Field(min_length=1, max_length=64)
    type: Literal["required", "unique", "range", "allowed_values", "length", "regex", "date_valid", "compare_columns", "exists_in_table"]
    columns: list[str] = Field(min_length=1, max_length=5)
    severity: Literal["info", "warning", "blocking"] = "warning"
    active: bool = True
    minimum: int | float | None = None
    maximum: int | float | None = None
    values: list[Any] | None = Field(default=None, max_length=500)
    pattern: str | None = Field(default=None, max_length=128)
    format: str | None = Field(default=None, max_length=80)
    day_first: bool = False
    operator: Literal["eq", "ne", "gt", "gte", "lt", "lte"] | None = None
    target_source_id: str | None = Field(default=None, max_length=64)
    target_column: str | None = Field(default=None, max_length=200)
    target_columns: list[str] | None = Field(default=None, min_length=2, max_length=5)

    @model_validator(mode="after")
    def validate_rule(self) -> "QualityRule":
        self.name = self.name.strip()
        if not self.name or any(not item.strip() for item in self.columns):
            raise ValueError("Cada regla necesita nombre y columnas válidas.")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("El límite mínimo no puede superar al máximo.")
        if self.type == "compare_columns" and (len(self.columns) != 2 or self.operator is None):
            raise ValueError("La comparación entre columnas requiere dos columnas y un operador.")
        if self.type in {"unique", "exists_in_table"} and len(set(self.columns)) != len(self.columns):
            raise ValueError("La clave contiene columnas repetidas.")
        if self.type == "exists_in_table" and len(self.columns) > 1:
            if (not self.target_source_id or self.target_column or not self.target_columns
                    or len(self.target_columns) != len(self.columns)
                    or len(set(self.target_columns)) != len(self.columns)):
                raise ValueError("Cada componente de la clave requiere una columna de destino distinta.")
        elif self.target_columns is not None:
            raise ValueError("Las columnas de destino solo se admiten para una referencia compuesta.")
        elif self.type == "exists_in_table" and (self.target_source_id is None or self.target_column is None):
            raise ValueError("La regla referencial requiere una fuente y una columna de destino.")
        if self.type == "allowed_values" and not self.values:
            raise ValueError("La regla de valores permitidos requiere al menos un valor.")
        if self.type == "regex" and not self.pattern:
            raise ValueError("La regla de formato requiere un patrón.")
        return self


class QualityRulesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    rules: list[QualityRule] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def unique_rules(self) -> "QualityRulesUpdateRequest":
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("Los identificadores de reglas deben ser únicos.")
        return self


class QualityRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


class PipelineDefinitionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    pipeline_id: str
    name: str
    schema_version: int
    revision: int
    source_ids: list[str]
    depends_on: list[str]
    operations: list[PipelineStep]
    status: Literal["pending", "running", "cancellation_requested", "completed", "failed", "cancelled", "stale"]
    updated_at: str
    last_execution: dict[str, Any] | None = None


class ProcessingConfigurationResponse(BaseModel):
    project_id: str
    revision: int
    pipelines: list[PipelineDefinitionResponse]
    quality_rules: list[QualityRule]


class PipelineWriteResponse(BaseModel):
    pipeline: PipelineDefinitionResponse
    revision: int


class PipelinePreviewResponse(BaseModel):
    pipeline_id: str
    revision: int
    rows: int
    columns: list[str]
    dtypes: dict[str, str]
    offset: int
    limit: int
    records: list[dict[str, Any]]
    truncated: bool


class PipelineExecutionResponse(BaseModel):
    execution_id: str
    status: Literal["pending", "running", "cancellation_requested", "completed", "failed", "cancelled"]
    user_id: str
    company_id: str | None
    project_id: str
    pipeline_id: str
    pipeline_revision: int
    submitted_at: str
    started_at: str | None
    finished_at: str | None
    current_pipeline_id: str | None
    current_step: str | None
    steps_completed: int
    steps_total: int
    elapsed_seconds: float
    result_source_id: str | None
    error: dict[str, Any] | None


class JoinDiagnosticResponse(BaseModel):
    left_rows: int
    right_rows: int
    left_null_key_rows: int
    right_null_key_rows: int
    left_duplicate_key_rows: int
    right_duplicate_key_rows: int
    matched_rows: int
    left_unmatched_rows: int
    right_unmatched_rows: int
    estimated_output_rows: int
    estimate_exact: bool
    risk_of_multiplication: bool
    many_to_many: bool
    output_columns: int
    estimated_output_memory_bytes: int
    null_keys_match: Literal[False]
    blocked: bool


class QualityRuleResultResponse(BaseModel):
    rule_id: str
    name: str
    type: str
    severity: Literal["info", "warning", "blocking"]
    failed_rows: int
    passed: bool
    offset: int
    limit: int
    examples: list[dict[str, Any]]


class QualityRunResponse(BaseModel):
    project_id: str
    source_id: str
    revision: int
    analysis_mode: Literal["complete"]
    rows: int
    columns_count: int
    null_values: int
    duplicate_rows: int
    invalid_values: int
    invalid_rows: int
    rule_violations: int
    rules_total: int
    rules_passed: int
    rules_failed: int
    cells: int
    columns: list[dict[str, Any]]
    rules: list[QualityRuleResultResponse]
    freshness: list[dict[str, Any]]
    dimensions: dict[str, Any]
    limitations: list[str]