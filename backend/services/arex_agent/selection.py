"""Guarda criterios, nunca posiciones de pantalla ni copias de resultados."""
from collections import OrderedDict
from threading import Lock
from time import monotonic
import pandas as pd
from .registry import Filter

_cache = OrderedDict()
_lock = Lock()


def mask_for(df, filters):
    mask = pd.Series(True, index=df.index)
    for raw in filters:
        if "selected_codes" in raw:
            codes = raw["selected_codes"]
            if "Código" not in df or not codes or len(set(codes)) != len(codes):
                raise ValueError("Selección de artículos inválida.")
            column = df["Código"].astype("string")
            chosen = column.isin(codes)
            if chosen.sum() != len(codes) or column[chosen].duplicated().any():
                raise ValueError("La selección contiene códigos ausentes o ambiguos.")
            mask &= chosen
            continue
        if "projection_view" in raw:
            from backend.services.projected_sessions import matching_positions
            view = raw["projection_view"]
            dimensions = {k: view.get(k) for k in ("marca", "familia", "categoria_abc")}
            positions = matching_positions(df, view.get("search", ""), view.get("only_purchase", False), dimensions)
            mask &= df.index.isin(df.index[positions])
            continue
        f = Filter.model_validate(raw)
        if f.column == "Cantidad final de compra" and "Sugerido de compra" in df:
            f.column = "Cantidad ajustada" if "Cantidad ajustada" in df else "Sugerido de compra"
        if f.column not in df:
            raise ValueError("Columna inexistente.")
        col = df[f.column]
        if f.operator == "missing" or (f.operator == "eq" and "value" in raw and f.value is None):
            test = col.isna()
        elif f.value is None:
            raise ValueError("Falta el valor del filtro.")
        elif f.operator == "eq":
            test = col.eq(f.value)
        elif f.operator == "contains":
            if not str(f.value).strip():
                raise ValueError("Filtro vacío.")
            test = col.astype("string").str.contains(str(f.value), regex=False, case=False)
        else:
            test = getattr(pd.to_numeric(col, errors="coerce"), f.operator)(float(f.value))
        mask &= test.fillna(False)
    return mask


def resolve_filters(ctx, source, args):
    filters = args.get("filters", [])
    if args.get("selected_rows"):
        if source != "proyectado" or ctx.section != "proyectado" or not ctx.selected:
            raise ValueError("Selecciona artículos en la tabla de Proyectado.")
        filters = [{"selected_codes": list(ctx.selected)}, *filters]
    if args.get("previous"):
        filters = selection(ctx, source) + filters
    if args.get("current_view"):
        if source != "proyectado" or not ctx.projection_view:
            raise ValueError("Abre la vista filtrada de Proyectado.")
        view = {k: v for k, v in ctx.projection_view.items()
                if k in {"marca", "familia", "categoria_abc", "only_purchase", "search"} and v}
        if not view or not any(str(v).strip() for v in view.values()):
            raise ValueError("No hay filtros activos en Proyectado.")
        filters = [{"projection_view": view}, *filters]
    if len(filters) > 12:
        raise ValueError("Demasiados filtros.")
    return filters


def selection(ctx, source, filters=None):
    key = (ctx.owner, ctx.company, ctx.conversation_id, ctx.dataset_id, ctx.dataset_version,
           ctx.result_id, ctx.result_version, source)
    with _lock:
        if filters is not None:
            if len(filters) > 12:
                raise ValueError("Demasiados filtros.")
            if ctx.conversation_id:
                _cache[key] = monotonic() + 900, filters
                _cache.move_to_end(key)
                while len(_cache) > 256:
                    _cache.popitem(last=False)
            return filters
        expires, saved = _cache.get(key, (0, None))
        if expires <= monotonic():
            raise ValueError("Selección caducada o inexistente.")
        return saved


_live = OrderedDict()


def repeated_live(ctx, signature, args):
    if not ctx.conversation_id:
        return False
    key = (ctx.owner, ctx.company, ctx.conversation_id, ctx.dataset_id, ctx.dataset_version,
           ctx.result_id, ctx.result_version, str(signature), tuple(sorted(args.items())))
    with _lock:
        repeated = _live.get(key, 0) > monotonic()
        _live[key] = monotonic() + 900
        _live.move_to_end(key)
        while len(_live) > 256:
            _live.popitem(last=False)
        return repeated
