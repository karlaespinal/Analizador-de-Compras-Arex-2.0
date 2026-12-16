"""Contratos de API para la planificación de compras Proyectado."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROJECTED_MAPPING_ROLES = (
    "codigo",
    "descripcion",
    "similar",
    "stock",
    "transito",
    "compra",
    "pendiente_despacho",
    "min_pedido_proveedor",
    "multiplo_proveedor",
    "minimo",
    "maximo",
    "leadtime",
    "venta_prom",
    "prediccion",
    "costo",
    "precio_venta",
    "abc_sistema",
    "marca",
    "numero_interno",
    "fecha_llegada",
    "descripcion_en",
)


class ProjectedConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agrupar: bool = True
    consolidar_equivalentes: bool = False
    usar_efectividad: bool = True
    efectividad_min: float = Field(default=50, ge=0, le=100)
    usar_pendiente: bool = True
    usar_abc: bool = True
    abc_base: Literal["Unidades vendidas", "Rentabilidad"] = "Unidades vendidas"
    abc_origen: Literal["Calculada por Arex", "Sistema"] = "Calculada por Arex"
    hist: Literal[3, 6, 12, 18, 24] = 12
    ventas_ultimo: str | None = Field(default=None, max_length=128)
    ventas_actual: str | None = Field(default=None, max_length=128)
    seguridad: float = Field(default=20, ge=0, le=100)
    servicio: float = Field(default=95, ge=80, le=99)
    leadtime: float = Field(default=7, ge=0, le=365)
    min_pedido: float = Field(default=0, ge=0, le=1_000_000_000)
    multiplo: float = Field(default=1, ge=1, le=1_000_000_000)
    usar_maximo: bool = True
    transito_en_stock: bool = False

    @model_validator(mode="after")
    def validate_sales_periods(self) -> "ProjectedConfig":
        if self.ventas_ultimo and self.ventas_actual and self.ventas_ultimo == self.ventas_actual:
            raise ValueError("El primer y último mes del histórico deben ser columnas distintas.")
        return self


class ProjectedSqlInspectRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    connection_id: str = Field(min_length=1, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str = Field(min_length=1, max_length=128)


class ProjectedCalculateRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    source_type: Literal["dataset", "sql"]
    dataset_id: str | None = Field(default=None, max_length=64)
    company_id: str | None = Field(default=None, min_length=36, max_length=64)
    connection_id: str | None = Field(default=None, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str | None = Field(default=None, max_length=128)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    config: ProjectedConfig = Field(default_factory=ProjectedConfig)

    @model_validator(mode="after")
    def validate_source_and_mapping(self) -> "ProjectedCalculateRequest":
        if self.source_type == "dataset":
            if not self.dataset_id or self.connection_id or self.table:
                raise ValueError("Selecciona una única carga temporal para calcular Proyectado.")
        elif not self.connection_id or not self.table or self.dataset_id:
            raise ValueError("Selecciona una conexión SQL activa y una tabla o vista.")

        unknown_roles = set(self.mapping) - set(PROJECTED_MAPPING_ROLES)
        if unknown_roles:
            raise ValueError("El mapeo contiene roles no reconocidos.")
        if any(value is not None and (not value.strip() or len(value) > 128) for value in self.mapping.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        assigned_columns = [value for value in self.mapping.values() if value]
        if len(assigned_columns) != len(set(assigned_columns)):
            raise ValueError("Una columna no puede asignarse a varios campos de Proyectado.")
        sales_columns = [column for column in (self.config.ventas_ultimo, self.config.ventas_actual) if column]
        if len(sales_columns) != len(set(sales_columns)):
            raise ValueError("Los extremos del histórico deben ser columnas distintas.")
        if set(sales_columns) & set(assigned_columns):
            raise ValueError("Una columna histórica no puede asignarse a otro rol de Proyectado.")
        return self


class ProjectedQueryRequest(BaseModel):
    order: str | None = Field(None, min_length=1, max_length=256)
    descending: bool = True
    search: str = Field(default="", max_length=200)
    only_purchase: bool = False
    marca: str | None = Field(default=None, max_length=256)
    categoria_abc: str | None = Field(default=None, max_length=256)
    familia: str | None = Field(default=None, max_length=256)
    page: int = Field(default=1, ge=1)
    # Cero representa la opción explícita «Todas» en el detalle paginado.
    page_size: int = Field(default=100, ge=0, le=500)


class ProjectedExportRequest(BaseModel):
    expected_version: int | None = Field(None, ge=0)
    format: Literal["csv", "xlsx"] = "csv"
    search: str = Field(default="", max_length=200)
    only_purchase: bool = False
    marca: str | None = Field(default=None, max_length=256)
    categoria_abc: str | None = Field(default=None, max_length=256)
    familia: str | None = Field(default=None, max_length=256)


class ProjectedSettingsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str = Field(min_length=36, max_length=64)
    dataset_id: str | None = Field(default=None, max_length=64)
    mapping: dict[str, str | None] = Field(default_factory=dict)
    config: ProjectedConfig = Field(default_factory=ProjectedConfig)

    @model_validator(mode="after")
    def validate_mapping(self) -> "ProjectedSettingsUpdateRequest":
        unknown_roles = set(self.mapping) - set(PROJECTED_MAPPING_ROLES)
        if unknown_roles:
            raise ValueError("El mapeo contiene roles no reconocidos.")
        if any(value is not None and (not value.strip() or len(value) > 128) for value in self.mapping.values()):
            raise ValueError("Los nombres de columna del mapeo no son válidos.")
        assigned_columns = [value for value in self.mapping.values() if value]
        if len(assigned_columns) != len(set(assigned_columns)):
            raise ValueError("Una columna no puede asignarse a varios campos de Proyectado.")
        sales_columns = [column for column in (self.config.ventas_ultimo, self.config.ventas_actual) if column]
        if len(sales_columns) != len(set(sales_columns)) or set(sales_columns) & set(assigned_columns):
            raise ValueError("Los extremos del histórico deben ser distintos de otros roles de Proyectado.")
        return self
