"""Contratos de conexiones y operaciones de Tablas relacionadas."""

from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


DatabaseMotor = Literal["PostgreSQL", "SQL Server", "MySQL", "Oracle"]


class RelatedConnectionCreate(BaseModel):
    company_id: str | None = Field(default=None, max_length=64)
    motor: DatabaseMotor
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(ge=1, le=65535)
    database: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(default=SecretStr(""), max_length=512)
    extra: str = Field(default="", max_length=128)

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str) -> str:
        value = value.strip()
        if not value or any(char.isspace() for char in value) or any(char in value for char in "/\\@?#"):
            raise ValueError("Indica un nombre de servidor o una dirección IP válida.")
        return value

    @field_validator("database", "username", "extra")
    @classmethod
    def strip_connection_fields(cls, value: str) -> str:
        return value.strip()


class ManualRelationCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    source_table: str = Field(min_length=1, max_length=128)
    source_columns: list[str] = Field(min_length=1, max_length=8)
    target_table: str = Field(min_length=1, max_length=128)
    target_columns: list[str] = Field(min_length=1, max_length=8)
    cardinality: Literal["N:1", "1:1", "N:N"] = "N:1"
    name: str = Field(default="", max_length=128)


class RelatedRowsRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str = Field(min_length=1, max_length=128)
    columns: list[str] | None = Field(default=None, min_length=1, max_length=100)
    search: str = Field(default="", max_length=200)
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=25, ge=1, le=100)

    @field_validator("columns")
    @classmethod
    def unique_columns(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError("No repitas columnas en la selección.")
        return value


class RelatedNavigationRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str = Field(min_length=1, max_length=128)
    filters: dict[str, Any] = Field(default_factory=dict, max_length=8)

    @field_validator("filters")
    @classmethod
    def validate_scalar_filters(cls, values: dict[str, Any]) -> dict[str, Any]:
        for column, value in values.items():
            if not column or len(column) > 128:
                raise ValueError("Los nombres de columna de los filtros deben tener entre 1 y 128 caracteres.")
            if isinstance(value, str) and len(value) > 512:
                raise ValueError("Cada valor de filtro admite hasta 512 caracteres.")
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise ValueError("Los filtros solo admiten valores escalares.")
            if isinstance(value, float) and not isfinite(value):
                raise ValueError("Los filtros numéricos deben ser finitos.")
        return values


class RelatedJoinSelection(BaseModel):
    relation_id: str = Field(min_length=1, max_length=64)
    join_type: Literal["left", "inner"] = "left"
    columns: list[str] = Field(min_length=1, max_length=30)
    aggregations: dict[str, str] = Field(default_factory=dict, max_length=30)


class RelatedJoinPreviewRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str = Field(min_length=1, max_length=128)
    columns: list[str] = Field(min_length=1, max_length=50)
    joins: list[RelatedJoinSelection] = Field(min_length=1, max_length=5)
