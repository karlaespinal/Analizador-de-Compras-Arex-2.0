"""Contratos de API para Consolidación de Datos."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ConsolidationProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre del proyecto es obligatorio.")
        return value


class ConsolidationProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_a_change(self) -> "ConsolidationProjectUpdate":
        if self.name is None and self.description is None:
            raise ValueError("Indica al menos un campo para actualizar.")
        return self

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("El nombre del proyecto es obligatorio.")
        return value


class ConsolidationProjectResponse(BaseModel):
    project_id: str
    name: str
    description: str
    company_id: str | None
    state: Literal["draft"] = "draft"
    storage_mode: Literal["temporary", "persistent"] = "temporary"
    version: int = 0
    source_count: int
    total_rows: int
    total_columns: int
    created_at: str
    updated_at: str
    expires_in_seconds: int


class ConsolidationProjectListResponse(BaseModel):
    projects: list[ConsolidationProjectResponse]


class DataLinealSourceResponse(BaseModel):
    dataset_id: str
    filename: str
    rows: int
    columns: list[str]
    version: int
    has_original: bool
    memory_bytes: int


class DataLinealSourceListResponse(BaseModel):
    sources: list[DataLinealSourceResponse]


class DataLinealSourceImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_id: str = Field(min_length=1, max_length=64)
    logical_name: str = Field(min_length=1, max_length=120)
    version: Literal["original", "transformed"] = "transformed"

    @field_validator("logical_name")
    @classmethod
    def clean_logical_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre lógico es obligatorio.")
        return value


class SourceInspectionFile(BaseModel):
    file_index: int
    filename: str
    format: Literal["xlsx", "xlsm", "csv"]
    size_bytes: int
    sheets: list[str]


class SourceInspectionResponse(BaseModel):
    files: list[SourceInspectionFile]


class SourceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_index: int = Field(ge=0, le=9)
    sheet: str | None = Field(default=None, max_length=128)
    logical_name: str = Field(min_length=1, max_length=120)
    header_row: int = Field(default=1, ge=1, le=50)
    skip_footer: int = Field(default=0, ge=0, le=10_000)
    delimiter: str | None = Field(default=None, max_length=1)
    encoding: Literal["utf-8-sig", "utf-8", "latin-1", "cp1252"] = "utf-8-sig"

    @field_validator("logical_name")
    @classmethod
    def clean_logical_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre lógico es obligatorio.")
        return value


class ConsolidationSourceResponse(BaseModel):
    source_id: str
    logical_name: str
    filename: str
    sheet: str | None
    source_kind: Literal["upload", "data-lineal", "derived"]
    version: Literal["original", "transformed"] | None
    rows: int
    columns: list[str]
    memory_bytes: int
    loaded_at: str
    derived_pipeline_id: str | None = None
    snapshot_format: Literal["xlsx", "parquet"] | None = None
    durable: bool = False


class ConsolidationSourceListResponse(BaseModel):
    sources: list[ConsolidationSourceResponse]


class ConsolidationSourceAddResponse(BaseModel):
    sources: list[ConsolidationSourceResponse]


class SourcePreviewResponse(BaseModel):
    source_id: str
    rows: int
    columns: list[str]
    page: int
    page_size: int
    records: list[dict[str, Any]]


class FrequentValue(BaseModel):
    value: Any
    count: int


class ColumnProfile(BaseModel):
    name: str
    normalized_name: str
    data_type: str
    suggested_type: str
    semantic_type: str
    row_count: int
    non_null_count: int
    null_count: int
    null_percentage: float
    unique_values: int
    duplicate_values: int
    cardinality: Literal["low", "medium", "high", "empty"]
    min_length: int | None
    max_length: int | None
    common_patterns: list[str]
    frequent_values: list[FrequentValue]
    minimum: Any | None
    maximum: Any | None
    mean: float | None
    median: float | None
    standard_deviation: float | None
    outlier_count: int | None
    primary_key_candidate: bool
    foreign_key_candidate: bool


class SourceProfileResponse(BaseModel):
    source_id: str
    logical_name: str
    row_count: int
    column_count: int
    columns: list[ColumnProfile]


class ProjectProfilesResponse(BaseModel):
    project_id: str
    sources: list[SourceProfileResponse]


class RelationshipSuggestionResponse(BaseModel):
    relationship_id: str
    source_id: str
    source_table: str
    source_columns: list[str]
    target_id: str
    target_table: str
    target_columns: list[str]
    cardinality: Literal["1:1", "1:N", "N:1", "N:N"]
    filter_direction: Literal["single", "both", "none"]
    confidence: int | None = Field(default=None, ge=0, le=100)
    confidence_band: Literal["very_high", "high", "review", "low", "not_recommended", "manual"]
    evidence: dict[str, float]
    matched_unique_values: int
    matched_records: int
    unmatched_records: int
    unique_value_coverage: float
    row_coverage: float
    source_unique_values: int
    target_unique_values: int
    source_duplicates: int
    target_duplicates: int
    source_nulls: int
    target_nulls: int
    risk_of_multiplication: bool
    sample_matches: list[dict[str, Any]]
    sample_unmatched: list[dict[str, Any]]
    warnings: list[str]
    explanation: str
    status: Literal["proposed", "confirmed", "rejected", "inactive"]
    validation_state: Literal["full", "sampled"]
    candidate_discovery_sampled: bool = False
    created_by: Literal["automatic", "manual"]

    @model_validator(mode="after")
    def hide_legacy_manual_placeholders(self) -> "RelationshipSuggestionResponse":
        # Solo adaptar la respuesta. No modificar snapshots ni ceros realmente evaluados.
        legacy = {"value_match", "referential_integrity", "uniqueness", "semantic_compatibility",
                  "header_similarity", "type_compatibility", "pattern_compatibility"}
        if self.created_by == "manual" and self.evidence.keys() == legacy and not any(self.evidence.values()):
            self.evidence = {}
        return self


class RelationshipListResponse(BaseModel):
    project_id: str
    relationships: list[RelationshipSuggestionResponse]


class ModelTableLayout(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    x: float = Field(ge=-50000, le=50000)
    y: float = Field(ge=-50000, le=50000)
    expanded: bool = True
    classification: Literal["unclassified", "fact", "dimension", "bridge", "reference", "transactional"] = "unclassified"


class ModelViewport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(default=0, ge=-50000, le=50000)
    y: float = Field(default=0, ge=-50000, le=50000)
    zoom: float = Field(default=1, ge=0.25, le=2.5)


class DataModelUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    tables: list[ModelTableLayout] = Field(max_length=40)
    viewport: ModelViewport = Field(default_factory=ModelViewport)
    auto_generated: bool = False

    @model_validator(mode="after")
    def unique_source_ids(self) -> "DataModelUpdateRequest":
        source_ids = [table.source_id for table in self.tables]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("Una fuente no puede aparecer más de una vez en el modelo.")
        return self


class DataModelSaveResponse(BaseModel):
    project_id: str
    revision: int
    model: dict[str, Any]


class RelationshipDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirm", "reject"]


class RelationshipUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filter_direction: Literal["single", "both", "none"]
    source_columns: list[str] | None = Field(default=None, min_length=1, max_length=5)
    target_columns: list[str] | None = Field(default=None, min_length=1, max_length=5)
    cardinality: Literal["1:1", "1:N", "N:1", "N:N"] | None = None

    @model_validator(mode="after")
    def require_both_key_sides(self) -> "RelationshipUpdateRequest":
        if (self.source_columns is None) != (self.target_columns is None):
            raise ValueError("Para editar claves compuestas indica columnas de origen y destino.")
        if self.source_columns is not None and len(self.source_columns) != len(self.target_columns or []):
            raise ValueError("Las claves de origen y destino deben tener la misma cantidad de columnas.")
        return self


class ManualRelationshipCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    source_columns: list[str] = Field(min_length=1, max_length=5)
    target_id: str = Field(min_length=1, max_length=64)
    target_columns: list[str] = Field(min_length=1, max_length=5)
    cardinality: Literal["1:1", "1:N", "N:1", "N:N"]
    filter_direction: Literal["single", "both", "none"] = "single"

    @model_validator(mode="after")
    def validate_key_pair(self) -> "ManualRelationshipCreate":
        if self.source_id == self.target_id:
            raise ValueError("Una relación debe conectar dos fuentes distintas.")
        if len(self.source_columns) != len(self.target_columns):
            raise ValueError("Las claves de origen y destino deben tener la misma cantidad de columnas.")
        if any(not column.strip() for column in self.source_columns + self.target_columns):
            raise ValueError("Los nombres de columna no pueden estar vacíos.")
        if len(set(self.source_columns)) != len(self.source_columns):
            raise ValueError("Una columna de origen no puede repetirse.")
        if len(set(self.target_columns)) != len(self.target_columns):
            raise ValueError("Una columna de destino no puede repetirse.")
        return self


class RelationshipValidationResponse(BaseModel):
    relationship_id: str
    valid: bool
    cardinality: Literal["1:1", "1:N", "N:1", "N:N"]
    confidence: int | None = Field(default=None, ge=0, le=100)
    confidence_band: Literal["very_high", "high", "review", "low", "not_recommended", "manual"] | None = None
    evidence: dict[str, float] = Field(default_factory=dict)
    source_rows: int
    target_rows: int
    source_unique_values: int
    target_unique_values: int
    matched_unique_values: int
    matched_records: int
    unmatched_records: int
    unique_value_coverage: float
    row_coverage: float
    source_duplicates: int
    target_duplicates: int
    source_nulls: int
    target_nulls: int
    risk_of_multiplication: bool
    warnings: list[str]
    sample_matches: list[dict[str, Any]]
    sample_unmatched: list[dict[str, Any]]