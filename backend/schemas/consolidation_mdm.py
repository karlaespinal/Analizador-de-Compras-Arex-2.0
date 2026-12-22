"""Contratos del módulo de gestión de datos maestros."""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MdmAttribute(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attribute_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=1, max_length=120)
    data_type: Literal["text", "reference", "number", "date", "boolean"] = "text"
    required: bool = False
    business_key: bool = False
    weight: float = Field(default=1, gt=0, le=100)
    comparison: Literal["exact", "normalized", "text_similarity", "reference_similarity", "numeric_tolerance"] = "normalized"
    threshold: float = Field(default=0.8, ge=0, le=1)
    blocking: bool = False
    blocking_strategies: list[Literal["exact", "prefix", "tokens", "ngrams"]] = Field(default_factory=list, max_length=4)
    block_if_different: bool = False
    normalization: list[Literal[
        "unicode_nfkc", "strip", "collapse_whitespace", "casefold", "accent_fold",
        "remove_spaces", "remove_hyphens", "remove_punctuation",
    ]] = Field(default_factory=lambda: ["unicode_nfkc", "strip", "collapse_whitespace", "casefold"], max_length=8)
    numeric_tolerance: float = Field(default=0, ge=0, le=1_000_000_000)
    survivorship: Literal["source_priority", "most_complete", "most_frequent", "latest", "manual"] = "source_priority"


class MdmSourceMapping(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    priority: int = Field(default=100, ge=0, le=100_000)
    record_key_columns: list[str] = Field(min_length=1, max_length=5)
    attributes: dict[str, str] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_keys(self) -> "MdmSourceMapping":
        if len(set(self.record_key_columns)) != len(self.record_key_columns):
            raise ValueError("Las columnas de clave de registro no pueden repetirse.")
        if any(not item.strip() for item in [*self.record_key_columns, *self.attributes.values()]):
            raise ValueError("Las columnas físicas y las claves de registro deben tener nombre.")
        return self


class MdmDomainWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    domain_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    domain_type: Literal[
        "products", "suppliers", "customers", "brands", "manufacturers", "families",
        "categories", "warehouses", "units", "custom",
    ]
    description: str = Field(default="", max_length=500)
    attributes: list[MdmAttribute] = Field(min_length=1, max_length=50)
    source_mappings: list[MdmSourceMapping] = Field(min_length=1, max_length=40)
    match_threshold: float = Field(default=0.9, ge=0, le=1)
    review_threshold: float = Field(default=0.55, ge=0, le=1)
    max_candidates: int = Field(default=5000, ge=1, le=10_000)
    max_block_size: int = Field(default=200, ge=2, le=2_000)
    max_comparisons: int = Field(default=100_000, ge=1, le=200_000)
    max_candidates_per_record: int = Field(default=1_000, ge=1, le=10_000)
    max_memory_bytes: int = Field(default=536_870_912, ge=33_554_432, le=2_147_483_648)
    max_runtime_seconds: int = Field(default=300, ge=10, le=3_600)

    @model_validator(mode="after")
    def valid_domain(self) -> "MdmDomainWrite":
        self.name = self.name.strip()
        self.description = self.description.strip()
        attribute_ids = [item.attribute_id for item in self.attributes]
        source_ids = [item.source_id for item in self.source_mappings]
        if not self.name:
            raise ValueError("El nombre del dominio es obligatorio.")
        if len(set(attribute_ids)) != len(attribute_ids):
            raise ValueError("Los identificadores de atributos deben ser únicos.")
        if len(set(source_ids)) != len(source_ids):
            raise ValueError("Una fuente solo puede mapearse una vez en el dominio.")
        allowed = set(attribute_ids)
        if any(set(mapping.attributes) - allowed for mapping in self.source_mappings):
            raise ValueError("Un mapeo hace referencia a un atributo inexistente.")
        if not any(item.business_key for item in self.attributes):
            raise ValueError("Define al menos un atributo como clave empresarial.")
        if self.review_threshold > self.match_threshold:
            raise ValueError("El umbral de revisión no puede superar el umbral de coincidencia fuerte.")
        return self


class MdmPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    attribute_id: str = Field(min_length=1, max_length=64)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=20, ge=1, le=100)


class MdmRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class MdmRunCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="Cancelación solicitada por el usuario.", min_length=1, max_length=300)


class MdmDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    decision: Literal["duplicate", "alias", "equivalent", "oem_reference", "substitution", "compatible", "not_match", "defer"]
    reason: str = Field(default="", max_length=500)
    conditions: dict[str, Any] = Field(default_factory=dict, max_length=20)


class MdmDictionaryWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    entry_id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=64)
    attribute_id: str = Field(min_length=1, max_length=64)
    original_value: str = Field(min_length=1, max_length=300)
    normalized_value: str = Field(min_length=1, max_length=300)
    equivalence_type: Literal["alias", "synonym", "unit", "abbreviation", "brand", "family", "reference"]
    evidence: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def trim_values(self) -> "MdmDictionaryWrite":
        self.original_value = self.original_value.strip()
        self.normalized_value = self.normalized_value.strip()
        if not self.original_value or not self.normalized_value:
            raise ValueError("Los valores del diccionario no pueden estar vacíos.")
        return self


class MdmPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    logical_name: str | None = Field(default=None, min_length=1, max_length=120)


class MdmRelationDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class MdmGoldenOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    attribute_id: str = Field(min_length=1, max_length=64)
    value: Any
    reason: str = Field(min_length=1, max_length=500)
