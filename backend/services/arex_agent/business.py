"""Referencias publicadas elegidas en pantalla. El proveedor no elige el ámbito."""
from collections import OrderedDict
from threading import Lock
from copy import deepcopy

from backend.services import dashboard_intelligence as dashboard
from .registry import Args, register
from .policy import require

_bindings = OrderedDict()
_lock = Lock()


def resolve(ctx):
    require(ctx.owner, ctx.company, "query")
    if not ctx.data_enabled or not ctx.publication or not ctx.conversation_id:
        raise ValueError("Selecciona modelo y versión en el chat.")
    ref = ctx.publication
    return dashboard.consumable_model(ref["model_id"], ref["version"], ctx.owner, ctx.company,
                                      ref["snapshot_sha256"])


def bind(ctx):
    if not ctx.conversation_id:
        if ctx.publication:
            raise ValueError("Falta la conversación de la publicación.")
        return
    key = ctx.owner, ctx.conversation_id
    identity = (ctx.company, ctx.role, deepcopy(ctx.publication), ctx.data_enabled)

    def check_binding():
        if key in _bindings and _bindings[key] != identity:
            raise ValueError("El contexto cambió. Inicia otra conversación.")

    with _lock:
        check_binding()
    if ctx.publication:
        resolve(ctx)
    with _lock:
        # La consulta no bloquea a otros usuarios. Revalidar antes de fijar la referencia.
        check_binding()
        _bindings[key] = identity
        _bindings.move_to_end(key)
        if len(_bindings) > 4096:
            _bindings.popitem(last=False)


def catalog(ctx, args):
    resolved = resolve(ctx)
    semantic = resolved["catalog"]
    return dict(publication=ctx.publication, status=resolved["model"]["status"],
                sources=[{k: s.get(k) for k in ("source_id", "logical_name", "rows")}
                         for s in resolved["sources"]],
                relationships=[r for r in resolved["relationships"] if r.get("status") == "confirmed"],
                quality=(resolved["published"]["validation"] or {}).get("quality", {}),
                masters=[{k: row.get(k) for k in ("source_id", "is_current", "version")}
                         for row in (resolved["published"]["validation"] or {}).get("mdm_references", [])],
                warnings=(resolved["published"]["validation"] or {}).get("warnings", []),
                **{k: semantic.get(k, []) for k in ("dimensions", "measures", "hierarchies", "calendar")})


def install():
    register("catalogo_publicado", "Medidas, dimensiones, relaciones y alertas de la versión seleccionada.",
             "business", Args, catalog)
