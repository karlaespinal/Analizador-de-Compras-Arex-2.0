"""Contratos del consumo predictivo de publicaciones."""
from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PredictiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model_id: UUID
    version: int = Field(ge=1)
    snapshot: str = Field(pattern="^[0-9a-f]{64}$")
    source_id: UUID
    mapping: dict[str, str] = Field(max_length=20)
    dimension_id: UUID | None = None
    dimension_column: str | None = Field(None, max_length=128)
    level: Literal["codigo", "familia", "marca", "categoria", "proveedor", "almacen"] = "codigo"
    unit: str = Field(min_length=1, max_length=24)
    warehouses: list[str] = Field(default_factory=list, max_length=20)
    selections: list[str] = Field(default_factory=list, max_length=20)
    cutoff: date
    frequency: Literal["D", "W-SUN", "M"] = "M"
    layout: Literal["transactions", "periods", "wide"] = "transactions"
    days: Literal[30, 60, 90] = 60
    window: Literal[3, 6, 12] = 3
    metric: Literal["mae", "rmse", "wape"] = "mae"
    confirmed: bool = False

    @model_validator(mode="after")
    def mapping_contract(self):
        required = {"codigo"} | (set() if self.layout == "wide" else {"fecha", "cantidad"})
        if self.dimension_id:
            if not self.dimension_column or self.level in self.mapping or self.level == "codigo":
                raise ValueError("Selecciona una única dimensión vinculada.")
        else:
            required.add(self.level)
        if self.warehouses:
            required.add("almacen")
        if not required <= self.mapping.keys():
            raise ValueError(f"Faltan campos obligatorios: {sorted(required - self.mapping.keys())}")
        if len(set(self.mapping.values())) != len(self.mapping):
            raise ValueError("Cada rol necesita una columna distinta.")
        if self.layout == "wide" and (self.frequency != "M" or {"fecha", "cantidad", "devolucion"} & self.mapping.keys()):
            raise ValueError("M12 a M1 requiere frecuencia mensual y cantidades netas.")
        if not self.unit.strip() or any(not v.strip() or len(v) > 256 for v in
                                      [*self.mapping.values(), *self.warehouses, *self.selections]):
            raise ValueError("Revisa los identificadores y la unidad.")
        return self
