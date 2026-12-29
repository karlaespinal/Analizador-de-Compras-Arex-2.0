"""Enrutamiento acotado entre herramientas de Consolidación y el planificador F6."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from backend.schemas.arex import ProjectPreviewContext, SalesOptions
from . import project_preview, semantic_planner


class ProjectTask(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    project: ProjectPreviewContext
    message: str = Field(min_length=1, max_length=4_000)
    owner_id: str = Field(min_length=1, max_length=128)
    company_id: str | None = Field(default=None, min_length=1, max_length=64)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)
    sales_options: SalesOptions | None = None


@dataclass(frozen=True)
class ProjectTool:
    name: str
    description: str
    intent: str | None
    availability: Literal["available", "partial", "pending"]
    requires_provider_authorization: bool = False
    risk: Literal["read", "reversible_draft", "write"] = "read"


_TOOLS = (
    ProjectTool("inspect_sources", "Listar fuentes, columnas y perfiles locales.", "sources", "available"),
    ProjectTool("profile_sources", "Perfilar filas, tipos, nulos y duplicados.", "profile", "available"),
    ProjectTool("discover_semantics", "Proponer conceptos con evidencia local; no los confirma.", "discovery", "partial"),
    ProjectTool("inspect_relationships", "Detectar candidatos y evidencia de cardinalidad sin aplicarlos.",
                "relationships", "partial"),
    ProjectTool("review_data_quality", "Informar calidad agregada sin modificar las fuentes.", "quality", "available"),
    ProjectTool("sales_by_family", "Calcular ventas por familia con conciliación local.", "sales_by_family", "available"),
    ProjectTool("sales_indicators", "Ejecutar el informe determinista de ventas existente.", "sales_analysis", "available"),
    ProjectTool("prepare_model_draft", "Preparar una copia temporal de modelo de ventas para revisión.",
                "model", "partial", risk="reversible_draft"),
    ProjectTool("prepare_transformations", "La ejecución conversacional general de transformaciones no está conectada.",
                "consolidation", "partial", risk="write"),
    ProjectTool("semantic_analytics_query", "Planificar y ejecutar consultas tipadas sobre catálogo y motor determinista.",
                None, "available", requires_provider_authorization=True),
    ProjectTool("prepare_dashboard", "La creación conversacional de Dashboard no está conectada a F6.4.",
                "dashboard", "pending", risk="write"),
    ProjectTool("publish_results", "La publicación conversacional requiere el flujo manual autorizado.",
                "publication_request", "pending", risk="write"),
    ProjectTool("manage_saved_measures", "La persistencia conversacional no está conectada; hay controles explícitos de catálogo.",
                "measure_persistence", "partial", risk="write"),
    ProjectTool("export_results", "La exportación semántica desde el chat no está conectada.",
                "export_request", "pending", risk="write"),
)
_BY_INTENT = {tool.intent: tool for tool in _TOOLS if tool.intent is not None}
_SEMANTIC_TOOL = next(tool for tool in _TOOLS if tool.name == "semantic_analytics_query")


def tool_registry() -> list[dict]:
    """Devuelve el inventario declarativo; no expone handlers ni habilita herramientas pendientes."""
    return [{
        "name": tool.name,
        "description": tool.description,
        "availability": tool.availability,
        "requires_provider_authorization": tool.requires_provider_authorization,
        "risk": tool.risk,
        "input_schema": ProjectTask.model_json_schema(),
        "output_schema": project_preview.ProjectPreview.model_json_schema(),
    } for tool in _TOOLS]


def select_tool(message: str) -> ProjectTool:
    """Las operaciones locales seguras tienen prioridad; el resto usa F6 abierto."""
    intent = project_preview.local_intent(message)
    return _BY_INTENT.get(intent, _SEMANTIC_TOOL)


def execute(task: ProjectTask, *, connection=None):
    """Despacha solo herramientas existentes; el proveedor solo interpreta un plan tipado."""
    task = ProjectTask.model_validate(task)
    tool = select_tool(task.message)
    if tool.requires_provider_authorization:
        if task.sales_options is not None:
            raise ValueError("El análisis semántico no combina los filtros específicos del informe de ventas.")
        if connection is None:
            raise semantic_planner.SemanticPlanningError(
                "No se proporcionó un proveedor personal autorizado para esta solicitud."
            )
        return semantic_planner.read_project(
            task.project, task.message, task.owner_id, task.company_id, connection,
            conversation_id=task.conversation_id,
        )
    return project_preview.read_project(
        task.project, task.message, task.owner_id, task.company_id, task.sales_options,
    )