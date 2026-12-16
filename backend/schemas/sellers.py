"""Contratos de API para el análisis de vendedores y proveedores."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.vendedores.mapeo import CAMPOS


class SellersMappingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block: Literal["comercial", "proveedores"]
    columns: list[str] = Field(min_length=1, max_length=500)


class SellersAnalyzeRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    block: Literal["comercial", "proveedores"]
    source_type: Literal["dataset", "sql"]
    dataset_id: str | None = Field(default=None, max_length=64)
    connection_id: str | None = Field(default=None, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str | None = Field(default=None, max_length=128)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    historical_units_m12: str | None = Field(default=None, max_length=128)
    historical_units_m1: str | None = Field(default=None, max_length=128)
    historical_sales_m12: str | None = Field(default=None, max_length=128)
    historical_sales_m1: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def validate_source_and_mapping(self) -> "SellersAnalyzeRequest":
        if self.source_type == "dataset":
            if not self.dataset_id or self.connection_id or self.table or self.schema_name:
                raise ValueError("Selecciona una única carga temporal para analizar Vendedores.")
        elif not self.connection_id or not self.table or self.dataset_id:
            raise ValueError("Selecciona una conexión SQL activa y una tabla o vista.")

        unknown_roles = set(self.mapping) - set(CAMPOS[self.block])
        if unknown_roles:
            raise ValueError("El mapeo contiene campos no reconocidos para este análisis.")
        if any(value is not None and (not value.strip() or len(value) > 128) for value in self.mapping.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        return self
