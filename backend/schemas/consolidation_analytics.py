"""Contratos públicos de la capa semántica y las consultas analíticas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AnalyticsTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    classification: Literal["fact", "dimension", "bridge", "reference", "transactional", "unclassified"] = "unclassified"
    grain: str = Field(default="", max_length=240)


class AnalyticsDimension(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    source_id: str = Field(min_length=1, max_length=64)
    column: str = Field(min_length=1, max_length=200)
    key_column: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=500)
    data_type: str = Field(default="", max_length=32)
    unit: str = Field(default="", max_length=80)


class AnalyticsSemiAdditiveConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temporal_dimension_id: str = Field(min_length=1, max_length=64)
    entity_dimension_ids: list[str] = Field(min_length=1, max_length=12)
    policy: Literal["first_non_null", "last_non_null", "opening_balance", "closing_balance", "as_of", "snapshot_average"]
    snapshot_scope: Literal["within_period", "until_cutoff", "exact_date", "global_common_date"]
    additive_dimension_ids: list[str] = Field(default_factory=list, max_length=10)
    missing_date_policy: Literal["exclude", "error"] = "exclude"
    missing_entity_policy: Literal["exclude", "error"] = "error"
    carry_forward: bool = False


class AnalyticsMeasureVersionSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    business_definition: str = Field(min_length=5, max_length=1000)
    expression: str = Field(min_length=1, max_length=2_000)
    source_id: str = Field(min_length=1, max_length=64)
    unit: str = Field(default="", max_length=80)
    currency: str = Field(default="", max_length=8)
    aggregation_type: Literal["additive", "semi_additive", "non_additive"]
    semi_additive: AnalyticsSemiAdditiveConfig | None = None
    approved_by: str = Field(min_length=1, max_length=128)
    approved_at: str = Field(min_length=20, max_length=40)
    model_revision: int = Field(ge=0)
    source_versions: dict[str, str] = Field(default_factory=dict, max_length=40)


class AnalyticsMeasureGovernance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_status: Literal["approved"]
    lifecycle_status: Literal["active", "archived"] = "active"
    archived_by: str | None = Field(default=None, min_length=1, max_length=128)
    archived_at: str | None = Field(default=None, min_length=20, max_length=40)
    version: int = Field(ge=1)
    business_definition: str = Field(min_length=5, max_length=1000)
    approved_by: str = Field(min_length=1, max_length=128)
    approved_at: str = Field(min_length=20, max_length=40)
    model_revision: int = Field(ge=0)
    source_versions: dict[str, str] = Field(default_factory=dict, max_length=40)
    reconciliation_status: Literal["not_reconciled", "reconciled"] = "not_reconciled"
    certification_status: Literal["not_certified"] = "not_certified"
    history: list[AnalyticsMeasureVersionSnapshot] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def archive_metadata_matches_lifecycle(self) -> "AnalyticsMeasureGovernance":
        archived = self.lifecycle_status == "archived"
        has_archive_metadata = self.archived_by is not None and self.archived_at is not None
        has_partial_archive_metadata = self.archived_by is not None or self.archived_at is not None
        if (archived and not has_archive_metadata) or (not archived and has_partial_archive_metadata):
            raise ValueError("El estado de archivo requiere la identidad y fecha de archivo correspondientes.")
        return self


class AnalyticsMeasure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    measure_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    category: str = Field(default="General", max_length=80)
    expression: str = Field(min_length=1, max_length=2_000)
    source_id: str = Field(min_length=1, max_length=64)
    result_type: str = Field(default="number", max_length=32)
    aggregation_type: Literal["additive", "semi_additive", "non_additive"] = "additive"
    unit: str = Field(default="", max_length=80)
    currency: str = Field(default="", max_length=8)
    format: str = Field(default="number", max_length=24)
    decimals: int = Field(default=2, ge=0, le=12)
    null_policy: Literal["ignore", "zero", "error"] = "ignore"
    active: bool = True
    semi_additive: AnalyticsSemiAdditiveConfig | None = None
    system_template_id: str | None = Field(default=None, max_length=80)
    system_template_version: int | None = Field(default=None, ge=1)
    template_inputs: dict[str, str] = Field(default_factory=dict)
    formula_documentation: str = Field(default="", max_length=500)
    template_limitations: list[str] = Field(default_factory=list, max_length=20)
    governance: AnalyticsMeasureGovernance | None = None


class AnalyticsMeasureApprovalItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temporary_measure_id: str | None = Field(default=None, pattern=r"^arex_ephemeral_[A-Za-z0-9_-]{1,60}$")
    measure_id: str | None = Field(default=None, min_length=1, max_length=64)
    expected_measure_version: int | None = Field(default=None, ge=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    business_definition: str = Field(min_length=5, max_length=1000)
    source_id: str = Field(min_length=1, max_length=64)
    expression: str = Field(min_length=1, max_length=2_000)
    unit: str = Field(default="", max_length=80)
    currency: str = Field(default="", max_length=8)
    aggregation_type: Literal["additive", "semi_additive", "non_additive"] = "additive"
    semi_additive: AnalyticsSemiAdditiveConfig | None = None

    @model_validator(mode="after")
    def correct_identifier(self) -> "AnalyticsMeasureApprovalItem":
        if (self.temporary_measure_id is None) == (self.measure_id is None):
            raise ValueError("La aprobación requiere exactamente un alias temporal o un identificador de medida.")
        if self.measure_id is not None and self.expected_measure_version is None:
            raise ValueError("La actualización de una medida requiere su versión esperada.")
        if self.temporary_measure_id is not None and self.expected_measure_version is not None:
            raise ValueError("Una medida nueva no admite versión esperada.")
        return self


class AnalyticsMeasureApprovalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    approve_business_definition: Literal[True]
    measures: list[AnalyticsMeasureApprovalItem] = Field(min_length=1, max_length=5)


class AnalyticsMeasureArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    expected_measure_version: int = Field(ge=1)


class AnalyticsHierarchy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hierarchy_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    levels: list[str] = Field(min_length=2, max_length=12)


class AnalyticsCalendar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    column: str = Field(min_length=1, max_length=200)
    fiscal_start_month: int = Field(default=1, ge=1, le=12)


class AnalyticsSavedQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    query: dict[str, Any] = Field(default_factory=dict)


class AnalyticsCatalogUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    tables: list[AnalyticsTable] = Field(default_factory=list, max_length=40)
    dimensions: list[AnalyticsDimension] = Field(default_factory=list, max_length=500)
    hierarchies: list[AnalyticsHierarchy] = Field(default_factory=list, max_length=100)
    measures: list[AnalyticsMeasure] = Field(default_factory=list, max_length=200)
    calendar: AnalyticsCalendar | None = None
    saved_queries: list[AnalyticsSavedQuery] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def unique_ids(self) -> "AnalyticsCatalogUpdateRequest":
        for values, key in (
            (self.tables, "source_id"), (self.dimensions, "dimension_id"),
            (self.hierarchies, "hierarchy_id"), (self.measures, "measure_id"),
            (self.saved_queries, "query_id"),
        ):
            ids = [getattr(item, key) for item in values]
            if len(ids) != len(set(ids)):
                raise ValueError(f"Los valores {key} deben ser únicos.")
        return self


class AnalyticsFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension_id: str = Field(min_length=1, max_length=64)
    operator: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "contains", "between", "is_null", "not_null"]
    value: Any = None

    @model_validator(mode="after")
    def check_value(self) -> "AnalyticsFilter":
        if self.operator == "in" and (not isinstance(self.value, list) or len(self.value) > 500):
            raise ValueError("El filtro «in» requiere una lista de hasta 500 valores.")
        if self.operator == "between" and (not isinstance(self.value, list) or len(self.value) != 2):
            raise ValueError("El filtro «between» requiere dos límites.")
        return self


class AnalyticsTimeContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension_id: str = Field(min_length=1, max_length=64)
    operation: Literal["mtd", "qtd", "fiscal_qtd", "ytd", "fiscal_ytd", "previous_month", "previous_quarter", "same_period_last_year", "last_n_days", "last_n_months"]
    as_of: str = Field(min_length=10, max_length=40)
    count: int = Field(default=1, ge=1, le=366)
    comparison: Literal["previous_period", "previous_month", "previous_quarter", "same_period_last_year"] | None = None
    comparison_mode: Literal["equivalent_to_date", "full_period"] = "equivalent_to_date"


class AnalyticsRollingWindow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dimension_id: str = Field(min_length=1, max_length=64)
    operation: Literal["rolling_sum", "rolling_average", "rolling_min", "rolling_max", "cumulative_sum", "trailing_twelve_months"]
    unit: Literal["day", "month"] = "month"
    window_size: int = Field(default=3, ge=1, le=366)
    as_of: str = Field(min_length=10, max_length=40)
    include_current_period: bool = True
    allow_partial_history: bool = True
    missing_period_policy: Literal["ignore", "error"] = "ignore"
    null_policy: Literal["ignore", "error"] = "ignore"

    @model_validator(mode="after")
    def valid_window(self) -> "AnalyticsRollingWindow":
        if self.unit == "month" and self.window_size > 120:
            raise ValueError("Las ventanas mensuales admiten hasta 120 meses.")
        if self.operation == "trailing_twelve_months" and self.unit != "month":
            raise ValueError("Trailing Twelve Months requiere una unidad mensual.")
        return self


class AnalyticsSortField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=120)
    direction: Literal["asc", "desc"] = "asc"


class AnalyticsMatrixConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    column_dimension_id: str | None = Field(default=None, max_length=64)
    measure_id: str | None = Field(default=None, max_length=64)


class AnalyticsDrillContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hierarchy_id: str = Field(min_length=1, max_length=64)
    level_index: int = Field(ge=0, le=11)
    path: list[Any] = Field(default_factory=list, max_length=11)


class AnalyticsVisualizationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["table", "kpi", "bar_horizontal", "column", "line", "area", "grouped_bar", "stacked_bar", "matrix"] = "table"
    dimension_id: str | None = Field(default=None, min_length=1, max_length=64)
    measure_id: str | None = Field(default=None, max_length=64)
    trend_direction: Literal["neutral", "higher_better", "lower_better"] = "neutral"


class AnalyticsQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_source_id: str | None = Field(default=None, max_length=64)
    dimension_ids: list[str] = Field(default_factory=list, max_length=10)
    measure_ids: list[str] = Field(min_length=1, max_length=20)
    filters: list[AnalyticsFilter] = Field(default_factory=list, max_length=20)
    time_context: AnalyticsTimeContext | None = None
    rolling_window: AnalyticsRollingWindow | None = None
    sort_by: list[AnalyticsSortField] = Field(default_factory=list, max_length=5)
    matrix: AnalyticsMatrixConfig | None = None
    visualization: AnalyticsVisualizationConfig = Field(default_factory=AnalyticsVisualizationConfig)
    include_subtotals: bool = False
    share_scope: Literal["general", "filtered", "parent"] | None = None
    share_measure_id: str | None = Field(default=None, max_length=64)
    drill_context: AnalyticsDrillContext | None = None
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=200)


class AnalyticsIndicatorConfigureRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    template_id: str = Field(min_length=1, max_length=80)
    mappings: dict[str, str] = Field(min_length=1, max_length=20)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    currency: str | None = Field(default=None, max_length=8)
    unit: str | None = Field(default=None, max_length=80)
    query: AnalyticsQueryRequest | None = None


class AnalyticsIndicatorAvailabilityResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    revision: int = Field(ge=0)
    categories: list[str]
    evaluation: dict[str, Any]
    dimensions: list[dict[str, Any]]
    templates: list[dict[str, Any]]


class AnalyticsIndicatorExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    candidate_id: str = Field(min_length=1, max_length=64)
    dimension_id: str | None = Field(default=None, max_length=64)
    visualization: Literal["kpi", "table", "bar_horizontal", "column", "line", "area"] = "table"


class AnalyticsIndicatorExecuteResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    revision: int = Field(ge=0)
    candidate_id: str = Field(min_length=1, max_length=64)
    template: dict[str, Any]
    source_id: str = Field(min_length=1, max_length=64)
    measure: dict[str, Any]
    dimension: dict[str, Any] | None = None
    query: AnalyticsQueryRequest
    plan: dict[str, Any]
    result: dict[str, Any]
    relationships_used: list[str]
    reconciliation: dict[str, Any]
    status: Literal["calculated_not_certified"]
    warnings: list[str]
    catalog: dict[str, Any]


class AnalyticsIndicatorDraftItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_id: str = Field(min_length=1, max_length=64)
    dimension_id: str | None = Field(default=None, min_length=1, max_length=64)
    visualization: Literal["kpi", "table", "bar_horizontal", "column", "line", "area"] = "table"


class AnalyticsIndicatorDraftCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_project_revision: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=120)
    items: list[AnalyticsIndicatorDraftItem] = Field(min_length=1, max_length=12)

    @field_validator("name")
    @classmethod
    def clean_draft_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("El nombre del borrador es obligatorio.")
        return value


class AnalyticsIndicatorDraftUpdateRequest(AnalyticsIndicatorDraftCreateRequest):
    expected_draft_revision: int = Field(ge=1)


class AnalyticsDrillThroughRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    measure_id: str = Field(min_length=1, max_length=64)
    query: AnalyticsQueryRequest
    dimension_keys: dict[str, Any] = Field(default_factory=dict, max_length=10)
    columns: list[str] = Field(default_factory=list, max_length=25)
    columns_by_source: dict[str, list[str]] = Field(default_factory=dict, max_length=12)
    search: str = Field(default="", max_length=100)
    sort_by: list[AnalyticsSortField] = Field(default_factory=list, max_length=5)
    sort_by_by_source: dict[str, list[AnalyticsSortField]] = Field(default_factory=dict, max_length=12)
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)

    @model_validator(mode="after")
    def valid_columns(self) -> "AnalyticsDrillThroughRequest":
        if any(len(values) > 25 or len(set(values)) != len(values) for values in self.columns_by_source.values()):
            raise ValueError("El detalle admite hasta 25 columnas distintas por tabla de origen.")
        if self.columns and self.columns_by_source:
            raise ValueError("Utiliza columns o columns_by_source, no ambas opciones.")
        if self.sort_by and self.sort_by_by_source:
            raise ValueError("Utiliza sort_by o sort_by_by_source, no ambas opciones.")
        if any(len(values) > 5 for values in self.sort_by_by_source.values()):
            raise ValueError("El detalle admite hasta cinco criterios de ordenamiento por tabla.")
        return self


class AnalyticsSavedQueryWriteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=120)
    query_id: str | None = Field(default=None, max_length=64)
    query: AnalyticsQueryRequest


class AnalyticsSavedQueryDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=0)


class AnalyticsQueryResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str
    revision: int
    columns: list[str]
    records: list[dict[str, Any]]
    total_rows: int
    offset: int
    limit: int
    plan: dict[str, Any]
    performance: dict[str, Any]
    cache: Literal["hit", "miss"]