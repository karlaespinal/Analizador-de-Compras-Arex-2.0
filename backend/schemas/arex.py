"""Contratos del chat web de Arex."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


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


class ArexChatRequest(BaseModel):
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
