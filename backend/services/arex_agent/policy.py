"""Restricciones adicionales del agente. Nunca conceden permisos de edición."""
from threading import RLock
from .registry import Args
from . import storage


class Capabilities(Args):
    query: bool = True
    add: bool = True
    edit: bool = True
    bulk: bool = True
    delete: bool = True
    navigate: bool = True
    filters: bool = True
    forecast: bool = True
    voice: bool = True
    confirm_all: bool = True
    history: bool = True


_lock = RLock()
_settings = {}
_versions = {}


def settings(owner, company, update=None):
    return configure(owner, company, update)[0]


def configure(owner, company, update=None, expected=None):
    if storage.enabled():
        values, version = storage.capabilities(owner, company, update.model_dump() if update else None, expected)
        return Capabilities.model_validate(values), version

    key = ("company", company) if company else ("personal", owner)
    with _lock:
        if update is not None:
            if expected is not None and expected != _versions.get(key, 0):
                raise storage.StorageError("Las capacidades cambiaron. Actualiza Configuraciones.", 409)
            _settings[key] = update.model_copy()
            _versions[key] = _versions.get(key, 0) + 1
        return _settings.get(key, Capabilities()).model_copy(), _versions.get(key, 0)


def require(owner, company, *keys):
    policy = settings(owner, company)
    if any(not getattr(policy, key) for key in keys):
        raise ValueError("Capacidad del agente deshabilitada en este ámbito.")


def check_tool(ctx, tool, args):
    keys = []
    if ctx.channel == "voz":
        keys.append("voice")
    if tool.module == "projected" or args.get("source") == "proyectado":
        keys.append("query")
    if tool.kind == "NAVIGATE":
        keys.append("navigate")
    if tool.name in {"aplicar_filtros_dashboard", "filtrar_proyectado"}:
        keys.append("filters")
    if tool.module == "forecasting" or tool.name in {
        "abrir_pronostico", "proponer_compra_pronosticada", "proponer_compra_por_riesgo"
    }:
        keys.append("forecast")
    if tool.name in {"historial_proyectado", "deshacer_proyectado"}:
        keys.append("history")
    require(ctx.owner, ctx.company, *keys)


def required_changes(operations, count, channel):
    keys = {"query"}
    if channel == "voz":
        keys.add("voice")
    if count > 1:
        keys.add("bulk")
    for op in operations:
        keys.add({"delete_rows": "delete", "delete_column": "delete", "add_row": "add"}.get(op["op"], "edit"))
    return keys
