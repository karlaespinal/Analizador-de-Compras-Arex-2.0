from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import RLock
from uuid import uuid4

from backend.services.data_editor import _calculate_result, commit_editor_result, ResultadoEdicion
from backend.services.data_sessions import access_data_session
from backend.services.projected_sessions import snapshot_projected, replace_projected_dataframe
from .changes import transform, ADJUSTED, SUGGESTED
from .audit import record
from .orchestrator import public_frame

_pending = OrderedDict()
_pending_lock = RLock()
TTL = 600
LIMIT = 128 * 1024**2


def _log(p, status, version=None):
    record(p["owner_id"], p["company_id"], p["module"], "proposal", status,
           proposal_id=p["proposal_id"], target=p["target"], before=p["expected_version"], after=version,
           rows=p["affected_rows"], operations=[item["op"] for item in p["operations"]],
           impact=p.get("impact"), confirmed=status == "applied", reversible=p["module"] in {"data", "projected"})


def _expire():
    now = datetime.now(timezone.utc)
    for key, p in list(_pending.items()):
        if p["expires_at"] <= now:
            _log(_pending.pop(key), "expired")


def save(owner, company, module, target, version, payload, operations, count, before, after,
         warnings=(), impact=None, size=0):
    from .values import _json_safe
    if size > LIMIT // 2:
        raise ValueError("Vista previa demasiado grande.")
    now = datetime.now(timezone.utc)
    key = uuid4().hex
    label = {"data": "Datos", "transfer": "Enviar a Proyectado", "projected": "Proyectado",
             "dashboard": "Dashboard", "integration": "Integración"}[module]
    p = dict(proposal_id=key, company_id=company, module=module, target=target, expected_version=version,
             status="pending", summary=f"{label} · {count} registros · versión {version}",
             operations=operations, affected_rows=count, before_sample=before, after_sample=after,
             created_at=now, expires_at=now + timedelta(seconds=TTL), warnings=list(warnings), impact=impact)
    preview = _json_safe(p)
    with _pending_lock:
        _expire()
        while len(_pending) >= 50 or sum(v["size"] for v in _pending.values()) + size > LIMIT:
            _log(_pending.popitem(last=False)[1], "evicted")
        _pending[key] = dict(p, owner_id=owner, payload=payload, size=size)
    return preview


def _sample(df, positions):
    from .orchestrator import safe
    sample = df.reindex([i for i in positions[:3] if i in df.index])
    return safe(public_frame(sample).to_dict("records"))


def _investment(df):
    if SUGGESTED in df and "Costo unitario" in df:
        amount = df.get(ADJUSTED, df[SUGGESTED]) * df["Costo unitario"]
        if amount.notna().all():
            return float(amount.sum())


def propose_projected_changes(owner_id, company_id, operations, result=None, ctx=None):
    result = result or snapshot_projected(owner_id, company_id)
    if result.source_dataset:
        with access_data_session(result.source_dataset, owner_id) as source:
            if source.company_id != company_id or source.edit_version != result.source_version:
                raise ValueError("Fuente modificada. Recalcula Proyectado.")
    old = result.dataframe.reset_index(drop=True)
    new, summaries, ids = transform(old, operations, ctx, result)
    impact = None
    if (result.mapping or {}).get("costo"):
        previous, proposed = _investment(old), _investment(new)
        if previous is not None and proposed is not None:
            impact = round(proposed - previous, 2)
    warnings = ["Ajuste manual. Con parámetros de compra se aplican mínimos y múltiplos. Revisa la cantidad final."] if ADJUSTED in new else []
    if result.more_rows_available:
        warnings.append("El resultado solo contiene parte de la fuente original.")
    if operations[0]["op"] == "add_row":
        missing = [str(c) for c in new.columns if c not in result.calculated_columns and new[c].isna().iloc[-1]]
        if missing:
            warnings.append("Sin valor en la nueva fila: " + ", ".join(missing[:12]))
    return save(owner_id, company_id, "projected", result.result_id, result.edit_version,
                new.reset_index(drop=True), summaries, len(ids), _sample(old, ids), _sample(new, ids),
                warnings, impact, int(new.memory_usage(deep=True).sum()))


def propose_editor(ctx, args):
    session = ctx.dataset()
    if session.projected_id:
        raise ValueError("Usa Proyectado para editar esta publicación.")
    old = session.dataframe.reset_index(drop=True)
    if "operaciones" in args:
        new, summaries, ids = transform(old, args["operaciones"], ctx)
        result = ResultadoEdicion(new.reset_index(drop=True), "AREX",
                                  tuple(s["column"] for s in summaries if "column" in s),
                                  len(ids), "AREX · " + ", ".join(s["op"] for s in summaries))
    else:
        operation = args["operation"]
        allowed = {
            "separar_por_delimitador": "columna delimitador max_divisiones nombres conservar_original vacios_como_nulos",
            "convertir_tipo": "columna tipo_destino formato_fecha separador_decimal separador_miles",
            "concatenar_columnas": "columnas nombre_nueva separador omitir_vacios sobrescribir",
            "eliminar_duplicados": "columnas conservar",
            "limpiar_espacios": "columnas normalizar_repetidos",
            "eliminar_filas_vacias": "", "eliminar_columnas_vacias": "",
            "reemplazar_valores": "columnas valor_anterior valor_nuevo",
            "eliminar_columnas": "columnas",
            "renombrar_columna": "columna nuevo_nombre sobrescribir",
            "gestionar_nulos": "columnas estrategia valor_relleno",
        }
        if set(args["parameters"]) - set(allowed[operation].split()):
            raise ValueError("Parámetros desconocidos para la transformación.")
        if len(public_frame(old).columns) != len(old.columns):
            raise ValueError("Transformación global bloqueada por columnas reservadas.")
        result = _calculate_result(old, args["operation"], {**args.get("parameters", {}), "confirmar": True})
        new = result.df
        summaries = [dict(op=args["operation"], parameters=args.get("parameters", {}), affected_rows=result.filas_afectadas)]
        common = old.columns.intersection(new.columns)
        if len(new) == len(old) and len(common) and list(old.columns) == list(new.columns):
            changed = (old.ne(new.reset_index(drop=True)) & ~(old.isna() & new.reset_index(drop=True).isna())).fillna(True)
            ids = list(changed.index[changed.any(axis=1)][:3])
        else:
            ids = list(range(3))
    return save(ctx.owner, ctx.company, "data", ctx.dataset_id, session.edit_version, result, summaries,
                result.filas_afectadas, _sample(old, ids), _sample(new, ids), [result.resumen],
                size=int(new.memory_usage(deep=True).sum()))


def _apply(p):
    owner, company, target, version, payload = (p[k] for k in ("owner_id", "company_id", "target", "expected_version", "payload"))
    if p["module"] == "transfer":
        from core.carga import detectar_mapeo
        with access_data_session(target, owner) as session:
            if session.company_id != company or session.edit_version != version:
                raise ValueError("La fuente cambió.")
            columns = list(session.dataframe.columns)
            return dict(transfer=True, dataset_id=target, company_id=company, version=version, undo_available=False,
                        filename=session.filename, columns=columns, rows=len(session.dataframe),
                        mapping={**detectar_mapeo(columns), **payload})
    if p["module"] == "dashboard":
        with access_data_session(target, owner) as session:
            chart_version, spec = payload
            if (session.company_id != company or session.edit_version != version
                    or session.chart_version != chart_version or len(session.charts) >= 6 or spec in session.charts):
                raise ValueError("Gráfico repetido, límite de seis o fuente desactualizada.")
            session.charts.append(spec)
            session.chart_version += 1
            return dict(chart_dataset_id=target, version=session.chart_version, undo_available=False)
    if p["module"] == "data":
        with access_data_session(target, owner) as session:
            if session.company_id != company or session.edit_version != version:
                raise ValueError("Fuente desactualizada.")
            state = commit_editor_result(session, payload)
            return editor_event(state)
    if p["module"] == "integration":
        from .integration import commit
        return commit(p)
    current = snapshot_projected(owner, company, target)
    if current.source_dataset:
        with access_data_session(current.source_dataset, owner) as source:
            if source.edit_version != current.source_version or source.company_id != company:
                raise ValueError("Fuente modificada. Recalcula Proyectado.")
            result = replace_projected_dataframe(target, owner, company, version, payload)
    else:
        result = replace_projected_dataframe(target, owner, company, version, payload)
    return projected_event(result, True)


def projected_event(result, undo):
    from backend.services.projected import projected_summary, publish_projected_result
    publication = None
    if result.published_dataset_id:
        try:
            publication = publish_projected_result(result.result_id, result.owner_id, result.published_dataset_id, refresh=True)
            publication.pop("preview", None)
        except ValueError:
            pass
    return dict(publication=publication, publication_failed=bool(result.published_dataset_id and not publication),
                result_id=result.result_id, version=result.edit_version, undo_available=undo,
                summary=projected_summary(result.dataframe, result.config) if result.config else None)


def editor_event(state):
    from core.carga import detectar_mapeo
    return dict(dataset_id=state.dataset_id, version=state.version, rows=state.total_rows,
                columns=state.columns, preview=state.rows[:5], mapping=detectar_mapeo(state.columns), undo_available=state.can_undo)


def apply_projected_proposal(proposal_id, owner_id, company_id):
    with _pending_lock:
        _expire()
        p = _pending.get(proposal_id)
        if not p or p["owner_id"] != owner_id or p["company_id"] != company_id:
            raise ValueError("Propuesta vencida, ajena o ya procesada.")
        _pending.pop(proposal_id)
    try:
        response = _apply(p)
    except Exception:
        _log(p, "failed")
        raise
    _log(p, "applied", response["version"])
    return response


def discard_projected_proposal(proposal_id, owner_id, company_id=None):
    with _pending_lock:
        _expire()
        p = _pending.get(proposal_id)
        if not p or p["owner_id"] != owner_id or p["company_id"] != company_id:
            return False
        _log(_pending.pop(proposal_id), "cancelled")
        return True
