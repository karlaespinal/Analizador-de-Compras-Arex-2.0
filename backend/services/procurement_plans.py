"""Copias de revisiones privadas del analista, con FK a la publicación."""
from copy import copy
import json

import pandas as pd

from psycopg.types.json import Jsonb

from backend.services.arex_agent import storage
from backend.services.projected_sessions import get_projected_result, _lock
from backend.services.projected_procurement import ProcurementSourceError, _consumable

MAX_BYTES = 16 * 1024**2


def adjust(result_id, request, owner, company):
    from backend.services.arex_agent.projected_edits import edit_detail
    from backend.services.projected import publish_projected_result, projected_summary
    from backend.services.projected_sessions import replace_projected_dataframe
    from backend.services.data_sessions import DataSessionError

    with _lock:
        result = copy(get_projected_result(result_id, owner))
        if not result.provenance or result.company_id != company:
            raise ProcurementSourceError("Resultado no disponible.", 404)
        if result.edit_version != request.revision:
            raise ProcurementSourceError("La revisión cambió.", 409)
    if result.dataframe["Código"].eq(request.code).sum() != 1:
        raise ProcurementSourceError("Código ausente o ambiguo.")
    operation = dict(op="update_row", column="Sugerido de compra", where_column="Código",
                     where_value=request.code, value=request.quantity, reason=request.reason)
    frame, detail, _, ids = edit_detail(result, [operation], None)
    if len(ids) != 1 or frame.loc[ids[0], "Código"] != request.code:
        raise ProcurementSourceError("Selección no exacta.")
    summary = projected_summary(frame, result.config)
    replace_projected_dataframe(result_id, owner, company, request.revision, frame, detail)
    failed = False
    if result.published_dataset_id:
        try:
            publish_projected_result(result_id, owner, result.published_dataset_id, refresh=True)
        except (ValueError, DataSessionError):
            failed = True
    return {"version": request.revision + 1, "final_units": summary["final_units"],
            "adjusted": float(frame.loc[ids[0], "Cantidad ajustada"]), "publication_failed": failed}


def save(result_id, revision, owner, company):
    with _lock:
        result = copy(get_projected_result(result_id, owner))
        if result.company_id != company or not (result.provenance or {}).get("request"):
            raise ProcurementSourceError("Resultado publicado no disponible.", 404)
        if result.edit_version != revision:
            raise ProcurementSourceError("La revisión cambió. Actualiza el resultado.", 409)
    source = result.provenance
    model, version, digest = source["model_id"], source["model_version"], source["snapshot_sha256"]
    publication = _consumable(model, version, owner, company, digest)
    frame = result.dataframe
    if result.memory_bytes > MAX_BYTES and frame.memory_usage(deep=True).sum() > MAX_BYTES:
        raise ProcurementSourceError("La planificación supera los 16 MiB.", 413)
    records = frame.to_json(orient="records", date_format="iso", force_ascii=False, double_precision=15)
    if len(records.encode()) > MAX_BYTES:
        raise ProcurementSourceError("Reduce la selección a menos de 16 MiB.", 413)
    final = frame["Sugerido de compra"]
    if "Cantidad ajustada" in frame:
        final = frame["Cantidad ajustada"].fillna(final)
    metadata = dict(source, actor=owner, revision=revision, items=len(frame),
                    original_units=float(frame["Sugerido original"].sum()), final_units=float(final.sum()),
                    engine="core.proyectado/7.3", review=result.detail.description)
    with storage.transaction(owner, company, exclusive=True) as (db, scope):
        row = db.execute(
            """insert into arex_agent.procurement_plans
               (scope,owner_id,model_id,model_owner_id,model_version,snapshot_sha256,result_id,revision,metadata,records)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) returning plan_id::text""",
            (scope, owner, model, publication["model"]["owner_id"], version, digest,
             result_id, revision, Jsonb(json.loads(json.dumps(metadata, default=str))), records)
        ).fetchone()
    return {"plan_id": row[0], "revision": revision}


def plans(model, owner, company, offset):
    with storage.transaction(owner, company) as (db, scope):
        rows = db.execute(
            """select plan_id::text, model_version, created_at, revision, metadata->'final_units'
               from arex_agent.procurement_plans where scope=%s and owner_id=%s and model_id=%s
               order by created_at desc,plan_id limit 25 offset %s""", (scope, owner, model, offset)
        ).fetchall()
    return [dict(plan_id=r[0], version=r[1], saved=r[2], revision=r[3], units=r[4]) for r in rows]


def read(plan, owner, company, offset, compare=None):
    with storage.transaction(owner, company) as (db, scope):
        row = db.execute(
            """select metadata, array(select records->i from generate_series(%s,
                   least(%s,jsonb_array_length(records)-1)) i)
               from arex_agent.procurement_plans where scope=%s and owner_id=%s and plan_id=%s""",
            (offset, offset + 49, scope, owner, plan)
        ).fetchone()
    if not row:
        raise ProcurementSourceError("Planificación no disponible.", 404)
    response = {"metadata": row[0], "records": row[1], "offset": offset}
    if compare:
        with _lock:
            result = copy(get_projected_result(compare, owner))
        if result.company_id != company or (result.provenance or {}).get("model_id") != row[0]["model_id"]:
            raise ProcurementSourceError("El escenario pertenece a otro modelo o empresa.", 404)
        unit = result.config.get("unidad")
        if not unit or unit != row[0]["request"]["config"].get("unidad"):
            raise ProcurementSourceError("Para comparar, configura la misma unidad en ambas revisiones.")
        frame = result.dataframe
        if frame["Código"].duplicated().any() or not row[0]["request"]["config"].get("agrupar"):
            raise ProcurementSourceError("La comparación requiere un resultado único por código.")
        saved_cfg = row[0]["request"]["config"]
        if saved_cfg.get("forecast_id") or result.config.get("forecast_id"):
            if (saved_cfg["fecha_corte"] != result.config["fecha_corte"]
                    or sorted(saved_cfg["almacenes"]) != sorted(result.config["almacenes"])):
                raise ProcurementSourceError("Las comparaciones predictivas requieren el mismo corte y almacenes.")
        values = frame.set_index("Código")
        changes = []
        for record in row[1]:
            code = record["Código"]
            delta = {"codigo": code}
            if code in values.index:
                current = values.loc[code]
                if current.get("maestro") != record.get("maestro"):
                    raise ProcurementSourceError("El código cambió de identidad maestra.")
                for key in ("Stock actual", "Disponibilidad proyectada", "Venta promedio mensual",
                            "Cobertura proyectada (meses)", "Necesidad antes de múltiplos", "Sugerido de compra"):
                    if record.get(key) is not None and not pd.isna(current[key]):
                        delta[key] = float(current[key]) - record[key]
                old = record.get("Cantidad ajustada")
                new = current.get("Cantidad ajustada")
                delta["Cantidad final"] = float(current["Sugerido de compra"] if pd.isna(new) else new) - (
                    record["Sugerido de compra"] if old is None else old)
                currency = result.config.get("moneda")
                if (currency and currency == row[0]["request"]["config"].get("moneda")
                        and current["Costo unitario"] > 0 and (record.get("Costo unitario") or 0) > 0):
                    delta[f"Inversión final ({currency})"] = float(current["Costo unitario"]) * float(
                        current["Sugerido de compra"] if pd.isna(new) else new
                    ) - record["Costo unitario"] * (record["Sugerido de compra"] if old is None else old)
            changes.append(delta)
        response["changes"] = changes
    return response
