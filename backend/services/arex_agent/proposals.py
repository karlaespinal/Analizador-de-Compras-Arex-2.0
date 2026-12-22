from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import RLock
from uuid import uuid4

from backend.services.data_editor import _calculate_result, commit_editor_result, ResultadoEdicion
from backend.services.data_sessions import access_data_session
from backend.services.projected_sessions import snapshot_projected, replace_projected_dataframe
from .changes import transform, ADJUSTED, SUGGESTED
from .projected_edits import edit_detail
from backend.services.projected_sessions import revision_bytes
from .audit import history, record
from . import policy, storage
from contextlib import contextmanager, ExitStack
from .orchestrator import redact, safe
from secrets import randbelow
import re
from .orchestrator import public_frame

_pending = OrderedDict()
_pending_lock = RLock()
TTL = 600
LIMIT = 128 * 1024**2


def _log(p, status, version=None):
    record(p["owner_id"], p["company_id"], p["module"], "proposal", status,
           proposal_id=p["proposal_id"], target=p["target"], before=p["expected_version"], after=version,
           rows=p["affected_rows"], operations=[item["op"] for item in p["operations"]],
           lineal_id=p.get("lineal_id"), lineal_version=p.get("lineal_version"),
           tool=p.get("tool"), request_id=p.get("request_id"),
           channel=p.get("channel"), dataset_id=p.get("dataset_id"),
           before_sample=p["before_sample"], after_sample=p["after_sample"], units=p.get("units"),
           impact=p.get("impact"), confirmed=status == "applied", reversible=p["module"] in {"data", "projected"})


def _expire():
    now = datetime.now(timezone.utc)
    for key, p in list(_pending.items()):
        if p["expires_at"] <= now:
            _log(_pending.pop(key), "expired")


def save(owner, company, module, target, version, payload, operations, count, before, after,
         warnings=(), impact=None, size=0, *, ctx=None, units=None, dataset_id=None, direct=False, lineal=None):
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
    channel = ctx.channel if ctx else "texto"
    p["channel"] = channel
    p["section"] = getattr(ctx, "section", "")
    if module == "projected" and ctx and ctx.result_id:
        origin = ctx.projected().provenance or {}
        p["origin"] = {k: origin[k] for k in ("model_id", "model_version", "snapshot_sha256") if k in origin}
    if module == "projected":
        keys = policy.required_changes(operations, count, channel)
        policy.require(owner, company, *keys)
        sensitive = count > 1 or "delete" in keys or impact not in (None, 0)
        p.update(units=units, channel=channel, risk=3 if sensitive else 2,
                 direct=False)
        if channel == "voz" and sensitive:
            p["challenge"] = str(randbelow(9000) + 1000)
    if lineal:
        p["lineal_id"], p["lineal_version"] = lineal
    preview = _json_safe(p)
    p.update(request_id=getattr(ctx, "request_id", None), tool=getattr(ctx, "active_tool", None), dataset_id=dataset_id, conversation=ctx.conversation_id if ctx else None)
    p["before_sample"], p["after_sample"] = preview["before_sample"], preview["after_sample"]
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


def propose_projected_changes(owner_id, company_id, operations, result=None, ctx=None, *, imported=None):
    result = result or snapshot_projected(owner_id, company_id)
    if result.source_dataset:
        with access_data_session(result.source_dataset, owner_id) as source:
            if source.company_id != company_id or source.edit_version != result.source_version:
                raise ValueError("Fuente modificada. Recalcula Proyectado.")
    old = result.dataframe.reset_index(drop=True)
    new, detail, summaries, ids = edit_detail(result, operations, ctx, imported=imported[2] if imported else None)
    impact = None
    currency = (result.mapping or {}).get("moneda")
    single_currency = not currency or all(currency in df and df[currency].notna().all()
                                          and df[currency].nunique() == 1 for df in (old, new))
    if single_currency and currency:
        single_currency = old[currency].iloc[0] == new[currency].iloc[0]
    if single_currency and (result.mapping or {}).get("costo"):
        previous, proposed = _investment(old), _investment(new)
        if previous is not None and proposed is not None:
            impact = round(proposed - previous, 2)
    warnings = ["Ajuste manual. Con parámetros de compra se aplican mínimos y múltiplos. Revisa la cantidad final."] if ADJUSTED in new else []
    if not single_currency:
        warnings.append("Impacto económico omitido por moneda mixta o incompleta.")
    if imported:
        warnings.append("Datos Lineal · " + redact(imported[1])[:150] + " · versión " + str(imported[0][1]))
    if result.more_rows_available:
        warnings.append("El resultado solo contiene parte de la fuente original.")
    if operations[0]["op"] == "add_row":
        missing = [str(c) for c in new.columns if c not in result.calculated_columns and new[c].isna().iloc[-1]]
        if missing:
            warnings.append("Sin valor en la nueva fila: " + ", ".join(missing[:12]))
    if any(item["op"] == "clear_value" for item in operations):
        warnings.append("Los insumos numéricos vacíos se calculan como cero o con el plazo configurado.")
    if detail.removed - result.detail.removed:
        warnings.append("Se retira del detalle y la exportación. Se conserva internamente para los cálculos.")
    if operations[0]["op"] == "add_row" and "values" in operations[0]:
        warnings.append("Los campos omitidos quedan vacíos. Solo el cálculo usa cero y el plazo configurado.")
    after = [] if operations[0]["op"] == "delete_rows" else _sample(detail.visible(new), ids)
    units = None
    if SUGGESTED in old and SUGGESTED in new:
        units = float(new.get(ADJUSTED, new[SUGGESTED]).sum() - old.get(ADJUSTED, old[SUGGESTED]).sum())
    return save(owner_id, company_id, "projected", result.result_id, result.edit_version,
                (new, detail), summaries, len(ids), _sample(result.detail.visible(old), ids), after,
                warnings, impact, revision_bytes(new, detail), ctx=ctx, units=units,
                dataset_id=result.source_dataset, lineal=imported[0] if imported else None)


def propose_editor(ctx, args):
    session = ctx.dataset()
    if session.projected_id or getattr(session, "provenance", None):
        raise ValueError("Crea un resultado derivado para editar esta publicación.")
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
                size=int(new.memory_usage(deep=True).sum()), ctx=ctx)


@contextmanager
def _revision(owner, company, target, version, proposal=None, required=()):
    """Preparar fuera del bloqueo local. Confirmar SQL solo tras validar versión y memoria."""
    def log():
        if proposal:
            _log(proposal, "applied", version + 1)
        else:
            record(owner, company, "projected", "undo", "completed",
                   target=target, before=version, after=version + 1)

    if not storage.enabled():
        yield None
        log()
        return
    with storage.transaction(owner, company) as (db, scope):
        if proposal:
            check_capabilities(proposal)
            if proposal.get("automatic") and policy.settings(owner, company).confirm_all:
                raise ValueError("Confirma la propuesta en pantalla.")
        policy.require(owner, company, *required)
        key = proposal["proposal_id"] if proposal else uuid4().hex
        storage.reserve(owner, company, target, version, key)
        log()
        yield db.commit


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
    from .context import verify_origin
    verify_origin(current, owner, company)
    if p["operations"][0]["op"] == "undo":
        return projected_event(undo_checked(owner, company, target, version, selected=True, proposal=p))
    def replace():
        with _revision(owner, company, target, version, p) as commit:
            return replace_projected_dataframe(target, owner, company, version, *payload, commit=commit)

    sources = {}
    if current.source_dataset:
        sources[current.source_dataset] = current.source_version
    if p.get("lineal_id"):
        key = p["lineal_id"]
        if key in sources and sources[key] != p["lineal_version"]:
            raise ValueError("Versión de Datos Lineal incompatible.")
        sources[key] = p["lineal_version"]
    with ExitStack() as stack:
        for key in sorted(sources):
            source = stack.enter_context(access_data_session(key, owner, company_id=company))
            if source.edit_version != sources[key] or (key == p.get("lineal_id") and source.projected_id):
                if key == current.source_dataset:
                    raise ValueError("Fuente original modificada. Recalcula Proyectado.")
                raise ValueError("Cambió Datos Lineal. Selecciona la fuente y solicita una vista previa nueva.")
        result = replace()
    return projected_event(result)


def undo_checked(owner, company, target, version, *, selected, proposal=None):
    from backend.services.projected_sessions import undo_projected_dataframe
    # Buscar por identificador modifica el orden LRU. Sin selección explícita,
    # verificar primero el último resultado, y volver a comprobar al restaurar.
    result = snapshot_projected(owner, company, target if selected else None)
    if result.result_id != target or result.edit_version != version:
        raise ValueError("Cambió el resultado o su versión. Revisa la propuesta.")
    keys = ["query", "edit"]
    if result.history:
        old, _ = result.history[0]
        if len(old) != len(result.dataframe):
            keys.append("add" if len(old) > len(result.dataframe) else "delete")
        last = next((item for item in history(owner, company) if item.get("target") == target
                     and item.get("after") == version and item["status"] == "applied"), None)
        if last is None or last.get("rows") != 1:
            keys.append("bulk")
        policy.require(owner, company, *keys)

    def restore():
        with _revision(owner, company, target, version, proposal, keys) as commit:
            return undo_projected_dataframe(owner, company, target, version, selected=selected, commit=commit)

    if result.source_dataset:
        with access_data_session(result.source_dataset, owner) as source:
            if source.edit_version != result.source_version or source.company_id != company:
                raise ValueError("Fuente modificada. Recalcula Proyectado.")
            return restore()
    return restore()


def propose_undo(ctx, args):
    result = ctx.projected()
    last = next((row for row in history(ctx.owner, ctx.company)
                 if row.get("target") == result.result_id and row.get("after") == result.edit_version
                 and row["status"] == "applied"), None)
    if not last or not result.history or last.get("operations") == ["undo"]:
        raise ValueError("Sin cambio vigente verificable. Revisa el historial.")
    if args.get("marca"):
        brand = args["marca"].strip().casefold()
        samples = last.get("before_sample") or last.get("after_sample")
        if (not samples or len(samples) != last["rows"] or
                any(str(item.get("Marca", "")).strip().casefold() != brand for item in samples)):
            raise ValueError("No se pudo verificar la marca en todas las filas del último cambio.")
    def negate(value):
        return None if value is None else -value

    return save(ctx.owner, ctx.company, "projected", result.result_id, result.edit_version, None,
                [dict(op="undo", proposal_id=last["proposal_id"])], last["rows"],
                last["after_sample"], last["before_sample"], ["Se restaurará la versión anterior completa."],
                negate(last.get("impact")), ctx=ctx, units=negate(last.get("units")),
                dataset_id=result.source_dataset)


def projected_event(result):
    from backend.services.projected import projected_summary, publish_projected_result
    publication = None
    if result.published_dataset_id:
        try:
            publication = publish_projected_result(result.result_id, result.owner_id, result.published_dataset_id, refresh=True)
            publication.pop("preview", None)
        except ValueError:
            pass
    return dict(publication=publication, publication_failed=bool(result.published_dataset_id and not publication),
                result_id=result.result_id, version=result.edit_version, undo_available=bool(result.history),
                undo_steps=len(result.history), columns=list(result.detail.visible(result.dataframe).columns),
                summary=projected_summary(result.dataframe, result.config) if result.config else None)


def editor_event(state):
    from core.carga import detectar_mapeo
    return dict(dataset_id=state.dataset_id, version=state.version, rows=state.total_rows,
                columns=state.columns, preview=state.rows[:5], mapping=detectar_mapeo(state.columns), undo_available=state.can_undo)


def acknowledge_voice(owner, proposal_id, transcript, company=None):
    """Solo recibe transcripciones completas desde la ruta autenticada de audio."""
    phrase = re.sub(r"[\s,.¡!¿?]", "", transcript.casefold())
    with _pending_lock:
        _expire()
        p = _pending.get(proposal_id)
        if (p and p["owner_id"] == owner and p["company_id"] == company and p.get("challenge")
                and phrase == "arexconfirmo" + p["challenge"]):
            p["voice_verified"] = True
            return True
    return False


def cancel_conversation(ctx):
    if not ctx.conversation_id:
        return
    with _pending_lock:
        for key, p in list(_pending.items()):
            if (p.get("conversation") == ctx.conversation_id and p["owner_id"] == ctx.owner
                    and p["company_id"] == ctx.company):
                _log(_pending.pop(key), "cancelled")


def check_capabilities(p):
    owner_id, company_id = p["owner_id"], p["company_id"]
    if p.get("tool") in {"proponer_compra_pronosticada", "proponer_compra_por_riesgo"}:
        policy.require(owner_id, company_id, "forecast")
    if p.get("tool") == "deshacer_proyectado":
        policy.require(owner_id, company_id, "history")
    policy.require(owner_id, company_id, *policy.required_changes(
        p["operations"], p["affected_rows"], p["channel"]))


def apply_projected_proposal(proposal_id, owner_id, company_id, *, challenge=None, automatic=False):
    with _pending_lock:
        _expire()
        p = _pending.get(proposal_id)
        if not p or p["owner_id"] != owner_id or p["company_id"] != company_id:
            raise ValueError("Propuesta vencida, ajena o ya procesada.")
        if automatic:
            raise ValueError("Confirma la propuesta en pantalla.")
        if p["channel"] == "voz":
            policy.require(owner_id, company_id, "voice")
        if p["module"] == "projected":
            check_capabilities(p)
            if p.get("challenge") and (challenge != p["challenge"] or not p.get("voice_verified")):
                raise ValueError("Falta confirmar por voz el código de esta propuesta.")
        p["automatic"] = automatic
        _pending.pop(proposal_id)
    try:
        response = _apply(p)
    except Exception:
        _log(p, "failed")
        raise
    if p["module"] != "projected":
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
