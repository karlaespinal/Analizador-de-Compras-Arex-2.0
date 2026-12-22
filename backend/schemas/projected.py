"""Contratos de API para la planificación de compras Proyectado."""

from datetime import date
from typing import Literal
from uuid import UUID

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
    "fecha_snapshot",
    "almacen",
    "descripcion_en",
    "familia", "proveedor", "unidad", "moneda", "fisico", "reservado", "comprometido",
    "valor_inventario", "identidad", "maestro", "categoria",
)


class ProcurementFeed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    fields: dict[str, str] = Field(max_length=32)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.fields.values())) != len(self.fields) or any(
            not value.strip() or len(value) > 128 for value in self.fields.values()
        ):
            raise ValueError("Asigna una columna distinta a cada campo.")
        return self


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
    fecha_corte: date | None = None
    forecast_id: UUID | None = None
    factor_demanda: float = Field(default=1, ge=0.01, le=100)
    feeds: dict[Literal["articulos", "ventas", "ordenes", "envios", "proveedores"], ProcurementFeed] = Field(default_factory=dict)
    almacenes: list[str] = Field(default_factory=list, max_length=100)
    unidad: str | None = Field(None, min_length=1, max_length=24)
    moneda: str | None = Field(None, pattern="^[A-Z]{3}$")
    politica_snapshot: Literal[
        "as_published", "latest_per_item", "latest_per_item_warehouse", "exact_cutoff"
    ] = "as_published"
    confirmar_granularidad_aditiva: bool = False
    aceptar_ventas_nulas_como_cero: bool = False
    aceptar_stock_nulo_como_cero: bool = False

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

    confirmar_pronostico: bool = False
    confirmar_diagnostico: bool = False
    source_type: Literal["dataset", "sql", "published_model"]
    dataset_id: str | None = Field(default=None, max_length=64)
    company_id: str | None = Field(default=None, min_length=36, max_length=64)
    connection_id: str | None = Field(default=None, max_length=64)
    schema_name: str | None = Field(default=None, alias="schema", max_length=128)
    table: str | None = Field(default=None, max_length=128)
    model_id: UUID | None = None
    model_version: int | None = Field(default=None, ge=1)
    source_id: UUID | None = None
    expected_snapshot_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    mapping: dict[str, str | None] = Field(default_factory=dict)
    config: ProjectedConfig = Field(default_factory=ProjectedConfig)

    @model_validator(mode="after")
    def validate_source_and_mapping(self) -> "ProjectedCalculateRequest":
        model_reference = (self.model_id, self.model_version, self.source_id, self.expected_snapshot_sha256)
        if self.source_type != "published_model" and (self.config.feeds or self.config.factor_demanda != 1 or self.config.forecast_id):
            raise ValueError("Las fuentes auxiliares requieren una publicación.")
        has_model_reference = any(value is not None for value in model_reference)
        if self.source_type == "published_model":
            if not all(value is not None for value in model_reference):
                raise ValueError("El modelo publicado requiere modelo, versión, fuente y hash de snapshot.")
            if self.dataset_id or self.connection_id or self.table or self.schema_name:
                raise ValueError("Una fuente publicada no puede combinarse con datasets o conexiones SQL.")
        elif has_model_reference:
            raise ValueError("La referencia a modelo solo es válida para source_type=published_model.")
        elif self.source_type == "dataset":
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


class ProcurementAdjustment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    code: str = Field(min_length=1, max_length=256)
    quantity: float = Field(ge=0, le=1_000_000_000, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=300)
    confirmed: Literal[True]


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
    source_type: Literal["dataset", "published_model"] = "dataset"
    dataset_id: str | None = Field(default=None, max_length=64)
    model_id: UUID | None = None
    model_version: int | None = Field(default=None, ge=1)
    source_id: UUID | None = None
    expected_snapshot_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    mapping: dict[str, str | None] = Field(default_factory=dict)
    config: ProjectedConfig = Field(default_factory=ProjectedConfig)

    @model_validator(mode="after")
    def validate_mapping(self) -> "ProjectedSettingsUpdateRequest":
        model_reference = (self.model_id, self.model_version, self.source_id, self.expected_snapshot_sha256)
        if self.source_type == "published_model":
            if self.dataset_id or not all(value is not None for value in model_reference):
                raise ValueError("Los ajustes publicados requieren una referencia completa y no aceptan dataset_id.")
        elif any(value is not None for value in model_reference):
            raise ValueError("Los ajustes de dataset no aceptan referencias de modelo.")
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
