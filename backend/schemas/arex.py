"""Contratos del chat web de Arex."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ArexChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def content_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("El mensaje no puede estar vacío.")
        return value


class ProjectionView(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    search: str = Field("", max_length=200)
    marca: str = Field("", max_length=256)
    familia: str = Field("", max_length=256)
    categoria_abc: str = Field("", max_length=256)
    only_purchase: bool = False
    order: str | None = Field(None, min_length=1, max_length=256)
    descending: bool = True


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model_id: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    version: int = Field(ge=1)
    snapshot_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ProjectPreviewContext(BaseModel):
    """Referencias de lectura. Identidad, tipos y columnas se resuelven en servidor."""
    model_config = ConfigDict(extra="forbid", strict=True)

    project_id: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    storage_mode: Literal["temporary", "persistent"]
    revision: int = Field(ge=0)
    source_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(min_length=1, max_length=40)

    @field_validator("source_ids")
    @classmethod
    def unique_sources(cls, ids):
        if len(set(ids)) != len(ids):
            raise ValueError("No se permiten fuentes repetidas.")
        return ids


class ProjectDraftApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    company_id: str | None = Field(default=None, min_length=36, max_length=64)
    project: ProjectPreviewContext
    plan_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    approve_copy: Literal[True]


class SalesOptions(BaseModel):
    """Solo filtros del informe local. Una fecha explícita acota al mes hasta ese día."""
    model_config = ConfigDict(extra="forbid", strict=True)
    as_of: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    family: str | None = Field(None, min_length=1, max_length=100)
    articles: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def valid_selection(self):
        if self.as_of and not 1901 <= date.fromisoformat(self.as_of).year <= 2200:
            raise ValueError("Fecha de corte fuera de rango.")
        if len(set(self.articles)) != len(self.articles) or any(
            not value.strip() or value != value.strip() for value in [*self.articles, self.family or "-"]
        ):
            raise ValueError("Revisa espacios y códigos duplicados.")
        return self


class DashboardApproval(BaseModel):
    """Consentimiento para una proyección agregada concreta y un tablero nuevo."""
    model_config = ConfigDict(extra="forbid", strict=True)
    decision: str = Field(pattern=r"^[0-9a-f-]{36}$")
    plan_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    company_id: str | None = Field(min_length=36, max_length=36)
    audience: Literal["personal", "company"]
    model_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    version: Literal[1]
    revision: int = Field(ge=1)
    approve_model: bool
    approve_dashboard: bool

    @model_validator(mode="after")
    def explicit_decision(self):
        if not self.approve_model or not self.approve_dashboard:
            raise ValueError("Aprueba ambas acciones para continuar.")
        return self


class ProjectRunRequest(BaseModel):
    """Plan fijo de F4. Sin mensajes libres, datos de filas ni credenciales."""
    model_config = ConfigDict(extra="forbid", strict=True)
    project: ProjectPreviewContext
    request_id: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    company_id: str | None = Field(None, min_length=36, max_length=36)
    channel: Literal["texto", "voz"] = "texto"
    voice_provider: Literal["gemini", "openai"] | None = None
    sales_options: SalesOptions | None = None

    @model_validator(mode="after")
    def validate_run(self):
        if self.project.storage_mode != "persistent" or self.project.revision < 1:
            raise ValueError("Guarda el proyecto antes de iniciar una tarea recuperable.")
        if (self.channel == "voz") != bool(self.voice_provider):
            raise ValueError("El canal de voz requiere un proveedor personal explícito.")
        return self


class ArexChatRequest(BaseModel):
    sales_options: SalesOptions | None = None
    project: ProjectPreviewContext | None = None
    publication: Publication | None = None
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    channel: Literal["texto", "voz"] = "texto"
    final: Literal[True] = True
    history: list[ArexChatMessage] = Field(default_factory=list, max_length=8)
    dataset_id: str | None = Field(default=None, max_length=64)
    company_id: str | None = Field(default=None, min_length=36, max_length=64)
    result_id: str | None = Field(None, min_length=1, max_length=64)
    result_version: int | None = Field(None, ge=0)
    dataset_version: int | None = Field(None, ge=0)
    integration_id: str | None = Field(None, min_length=1, max_length=64)
    connection_id: str | None = Field(None, min_length=1, max_length=64)
    conversation_id: str | None = Field(None, min_length=1, max_length=64)
    lineal_id: str | None = Field(None, min_length=1, max_length=64)
    lineal_version: int | None = Field(None, ge=0)
    projection_view: ProjectionView | None = None
    tab: str = Field("", max_length=64)
    mapping: dict[str, str | None] = Field(default_factory=dict, max_length=150)
    sales_months: int | None = Field(None, ge=1, le=120, strict=True)
    filters: dict[str, str | list[str]] = Field(default_factory=dict, max_length=12)
    selected: list[str] = Field(default_factory=list, max_length=30)
    data_enabled: bool = True
    granularity: Literal["Diaria", "Mensual", "Anual"] = "Mensual"
    include_transit: bool = False

    @field_validator("mapping", "filters", "selected")
    @classmethod
    def bounded_context(cls, value):
        if len(str(value)) > 12000:
            raise ValueError("Contexto demasiado extenso.")
        return value

    section: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def isolated_project(self):
        if (self.section == "consolidacion-datos" and self.data_enabled
                and self.publication is None and self.project is None):
            raise ValueError("Selecciona un proyecto para consultar Consolidación.")
        if self.sales_options is not None and self.project is None:
            raise ValueError("Los filtros de ventas requieren un proyecto.")
        if self.project is not None:
            allowed = {"project", "sales_options", "message", "section", "company_id", "channel",
                       "data_enabled", "conversation_id", "final"}
            if (self.section != "consolidacion-datos" or not self.data_enabled
                    or self.model_fields_set - allowed):
                raise ValueError("La vista del proyecto requiere un contexto exclusivo de solo lectura.")
        return self

    @field_validator("message")
    @classmethod
    def message_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("El mensaje no puede estar vacío.")
        return value


Provider = Literal["gemini", "openai", "claude"]


class ArexPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Provider
    model: str | None = Field(None, min_length=1, max_length=120)
    fallback: Provider | None = None
    voice: Literal["gemini", "openai"] | None = None


class ArexAutonomyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    company_id: str = Field(pattern=r"^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$")
    enabled: bool
    explicit_consent: bool = False
    consent_version: Literal["arex-planning-v1"]

    @model_validator(mode="after")
    def requires_explicit_consent(self):
        if self.enabled and not self.explicit_consent:
            raise ValueError("La activación requiere aceptación explícita del alcance.")
        return self


class ArexKeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Provider | Literal["auto"] = "auto"
    api_key: str = Field(repr=False)


class ArexCompanyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company_id: str | None = Field(default=None, min_length=36, max_length=64)


class ApplyRequest(ArexCompanyRequest):
    confirmation: str | None = Field(None, max_length=64)
    challenge: str | None = Field(None, pattern=r"^[0-9]{4}$")
    automatic: bool = Field(False, strict=True)


class ProjectedTemplateRequest(ArexCompanyRequest):
    result_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=0)
    operaciones: list[dict] = Field(min_length=1, max_length=10)
    projection_view: ProjectionView | None = None


class ArexDataUndoRequest(ArexCompanyRequest):
    dataset_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


class ArexProjectedUndoRequest(BaseModel):
    selected: bool = Field(False, strict=True)
    model_config = ConfigDict(extra="forbid")

    company_id: str | None = Field(default=None, min_length=36, max_length=64)
    result_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


class AgentReportRequest(ArexCompanyRequest):
    target: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=0)
    topic: Literal["fuente", "ajustes", "ventas", "inventario"] = "fuente"
    company: str = Field(min_length=1, max_length=140)
    project: str = Field(min_length=1, max_length=140)
    objective: str = Field(min_length=1, max_length=1000)
    depth: Literal["Ejecutiva", "Analítica", "Detallada"] = "Ejecutiva"
