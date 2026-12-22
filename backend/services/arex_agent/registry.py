from dataclasses import dataclass
from time import monotonic
from typing import Callable, Literal
from pydantic import BaseModel, ConfigDict, Field
from .audit import record


MAP_DESCRIPTION = "Objeto JSON serializado como texto."
SCALAR_DESCRIPTION = "Texto literal. Para números, booleanos o nulos usa json:10, json:true o json:null."


def provider_schema(model):
    """Expande referencias locales y separa la descripción para Gemini de la validación estricta."""
    root = model.model_json_schema()
    definitions = root.get("$defs", {})

    def compact(node):
        if "$ref" in node:
            return compact(definitions[node["$ref"].split("/")[-1]])
        if "anyOf" in node:
            choices = [compact(v) for v in node["anyOf"] if v.get("type") != "null"]
            if len(choices) == 1:
                return choices[0]
            return {"type": "string", "description": SCALAR_DESCRIPTION}
        result = {key: node[key] for key in ("type", "required", "description") if key in node}
        if "enum" in node:
            if node["type"] == "string":
                result["enum"] = node["enum"]
            else:
                # Gemini Schema.enum admite cadenas. Pydantic sigue imponiendo el Literal numérico.
                result["description"] = "Valores admitidos: " + ", ".join(map(str, node["enum"]))
        if "properties" in node:
            result["properties"] = {k: compact(v) for k, v in node["properties"].items()}
        elif node.get("type") == "object":
            # Los mapas de nombres dinámicos viajan como JSON y se validan al recibirlos.
            return {"type": "string", "description": MAP_DESCRIPTION}
        if "items" in node:
            result["items"] = compact(node["items"])
        return result
    return compact(root)


def decode_maps(schema, value):
    """Decodifica solo campos marcados en el contrato de transporte."""
    import json
    if schema.get("description") == SCALAR_DESCRIPTION and isinstance(value, str) and value.startswith("json:"):
        return json.loads(value[5:])
    if schema.get("description") == MAP_DESCRIPTION and isinstance(value, str):
        return json.loads(value)
    if isinstance(value, dict) and "properties" in schema:
        fields = schema["properties"]
        return {k: decode_maps(fields.get(k, {}), v) for k, v in value.items()}
    if isinstance(value, list) and "items" in schema:
        return [decode_maps(schema["items"], v) for v in value]
    return value


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Column(Args):
    columna: str = Field(min_length=1, max_length=256)


class Filter(Args):
    column: str = Field(min_length=1, max_length=256)
    operator: Literal["eq", "contains", "lt", "le", "gt", "ge", "missing"] = "eq"
    value: str | int | float | bool | None = None


ChangeKind = Literal["add_row", "delete_rows", "recalculate_rows", "update_row", "update_rows",
                "conditional_update", "set_value", "replace_value", "multiply_values",
                "increase_percentage", "decrease_percentage", "add_value_column", "add_formula_column"]


class Operation(Args):
    op: ChangeKind
    column: str | None = Field(None, min_length=1, max_length=256)
    value: str | float | int | bool | None = None
    old_value: str | float | int | bool | None = None
    new_value: str | float | int | bool | None = None
    where_column: str | None = None
    where_value: str | float | int | bool | None = None
    filters: list[Filter] = Field(default_factory=list, max_length=12)
    previous: bool = False
    current_view: bool = False
    formula: str | None = None
    reason: str | None = None
    key: str | None = None
    code: str | None = None
    values: dict | None = None


class ProjectedOperation(Operation):
    op: Literal[ChangeKind, "rename_column", "delete_column",
                "move_column", "hide_column", "show_column", "update_formula", "clear_value"]
    selected_rows: bool = False
    quantity: float | None = Field(None, ge=0)
    new_name: str | None = Field(None, min_length=1, max_length=150)
    position: int | None = Field(None, ge=1, strict=True)


class ProjectedChanges(Args):
    operaciones: list[ProjectedOperation] = Field(min_length=1, max_length=10)


class Changes(Args):
    operaciones: list[Operation] = Field(min_length=1, max_length=10)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    module: str
    schema: type[BaseModel]
    handler: Callable
    kind: Literal["READ", "SUGGEST", "NAVIGATE", "WRITE", "CALCULATE"]
    reversible: bool
    event: str
    response: str

    @property
    def confirmation(self):
        return self.kind == "WRITE"

    @property
    def risk(self):
        return 3 if self.confirmation else 1

    @property
    def permission(self):
        return "edit" if self.confirmation else "read"

    @property
    def contract(self):
        return dict(name=self.name, description=self.description, module=self.module,
                    input=self.schema.model_json_schema(), output={"type": "object", "format": self.response},
                    permission=self.permission, risk=self.risk, confirmation=self.confirmation,
                    scope="publication" if self.module == "business" else "session",
                    origin=self.handler.__module__, max_arguments=24000, max_calls=12, plan_seconds=120,
                    category={"WRITE": "preparation", "CALCULATE": "calculation",
                              "NAVIGATE": "navigation"}.get(self.kind, "read"))

    def declaration(self):
        schema = provider_schema(self.schema)
        return dict(name=self.name, description=self.description, parameters_json_schema=schema)


TOOLS = {}


def register(name, description, module, schema, handler, kind="READ", reversible=False, event="", response="json"):
    if name in TOOLS:
        raise RuntimeError(name)
    TOOLS[name] = Tool(name, description, module, schema, handler, kind, reversible, event,
                       "proposal" if kind == "WRITE" else response)


def dispatch(ctx, name, args):
    tool = TOOLS.get(name)
    started = monotonic()
    if not tool:
        record(ctx.owner, ctx.company, "agent", "unknown", "rejected", request_id=ctx.request_id)
        raise ValueError("Herramienta desconocida.")

    def trace():
        return dict(request_id=ctx.request_id, publication=ctx.publication,
                    elapsed_ms=round((monotonic()-started)*1000, 2))
    try:
        if ctx.reauthorize and ctx.reauthorize() != ctx.role:
            raise ValueError("La membresía cambió.")
        if ctx.publication and tool.module != "business" and name != "navegar":
            raise ValueError("La herramienta requiere el contexto del módulo.")
        if tool.module == "business" and not ctx.publication:
            raise ValueError("Selecciona modelo y versión.")
        if ctx.section == "proyectado" and name in {"editar_datos", "transformar_datos"}:
            raise ValueError("En Proyectado solo se puede editar la copia del detalle.")
        if not ctx.owner or (tool.confirmation and not ctx.writable):
            raise ValueError("Permiso insuficiente.")
        if not ctx.data_enabled and name != "navegar":
            raise ValueError("Contexto de datos desactivado.")
        if len(str(args)) > 24000:
            raise ValueError("Argumentos demasiado extensos.")
        from .orchestrator import _PRIVATE, redact
        if _PRIVATE.search(str(args)) or redact(str(args)) != str(args):
            raise ValueError("Campo reservado.")
        if tool.confirmation:
            def reject_spreadsheet_formula(value):
                if isinstance(value, dict):
                    for item in (*value.keys(), *value.values()):
                        reject_spreadsheet_formula(item)
                elif isinstance(value, list):
                    for item in value:
                        reject_spreadsheet_formula(item)
                elif isinstance(value, str) and value.lstrip().startswith("="):
                    raise ValueError("No se admiten fórmulas ejecutables de hoja de cálculo.")
            reject_spreadsheet_formula(args)
        valid = tool.schema.model_validate(args)
        from .policy import check_tool
        check_tool(ctx, tool, args)
        if (tool.module in {"sellers", "live", "forecasting"} or name == "abrir_pronostico") and ctx.dataset_id:
            from .orchestrator import public_frame
            frame = ctx.dataset().dataframe
            if len(frame.columns) != len(public_frame(frame).columns):
                raise ValueError("Retira las columnas reservadas antes de analizar la fuente.")
        ctx.active_tool = name
        result = tool.handler(ctx, valid.model_dump(exclude_unset=True))
        if not isinstance(result, dict):
            raise ValueError("Salida inválida.")
        if tool.kind in {"READ", "SUGGEST", "CALCULATE"}:
            if ctx.dataset_id and ctx.dataset_version is not None:
                ctx.dataset()
            if ctx.result_id and ctx.result_version is not None:
                ctx.projected()
    except Exception:
        record(ctx.owner, ctx.company, tool.module, name, "failed", channel=ctx.channel, **trace(),
               dataset_id=ctx.dataset_id, result_id=ctx.result_id)
        raise
    record(ctx.owner, ctx.company, tool.module, name, "pending" if tool.confirmation else "completed",
           dataset_id=ctx.dataset_id, result_id=ctx.result_id, proposal_id=result.get("proposal_id"),
           channel=ctx.channel, risk=result.get("risk", tool.risk),
           dataset_version=ctx.dataset_version, result_version=ctx.result_version,
           rows=result.get("affected_rows"), reversible=tool.reversible, kind=tool.kind, **trace())
    return result
