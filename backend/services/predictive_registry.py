"""Registro privado de ejecuciones y contrato de demanda para Proyectado."""
import json
from time import perf_counter

import pandas as pd

from backend.services.arex_agent import storage
from backend.services.predictive_context import execute
from backend.services.projected_procurement import _consumable, ProcurementSourceError
from backend.services.procurement_context import check


def run(config, owner, company):
    resolved = _consumable(str(config.model_id), config.version, owner, company, config.snapshot)
    data = execute(config, owner, company)
    blocked = sum(bool(s["blockers"]) for s in data["series"])
    status = "ready" if not blocked else "abstained" if blocked == len(data["series"]) else "partial"
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
    check(len(payload.encode()) <= 2*1024**2, "Reduce las series a menos de 2 MiB.")
    start = perf_counter()
    with storage.transaction(owner, company, exclusive=True) as (db, scope):
        row = db.execute(
            """insert into arex_agent.predictive_runs
            (scope,owner_id,model_id,model_owner_id,model_version,snapshot_sha256,status,payload)
            values (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) returning run_id::text,created_at""",
            (scope, owner, config.model_id, resolved["model"]["owner_id"], config.version,
             config.snapshot, status, payload)).fetchone()
    return dict(data, run_id=row[0], created_at=row[1], status=status,
                persistence_ms=(perf_counter()-start)*1000)


def catalog(model, version, owner, company, offset=0):
    _consumable(str(model), version, owner, company)
    with storage.transaction(owner, company) as (db, scope):
        rows = db.execute(
            """select run_id::text,created_at,status,payload->'config',jsonb_array_length(payload->'series')
            from arex_agent.predictive_runs where scope=%s and owner_id=%s and model_id=%s and model_version=%s
            order by created_at desc,run_id limit 25 offset %s""", (scope, owner, model, version, offset)).fetchall()
    return [dict(run_id=r[0], created_at=r[1], status=r[2], config=r[3], count=r[4]) for r in rows]


def read(run_id, owner, company):
    with storage.transaction(owner, company) as (db, scope):
        row = db.execute(
            """select model_id::text,model_version,snapshot_sha256,created_at,status,payload
            from arex_agent.predictive_runs where scope=%s and owner_id=%s and run_id=%s""",
            (scope, owner, run_id)).fetchone()
    if not row:
        raise ProcurementSourceError("Pronóstico no disponible.", 404)
    resolved = _consumable(row[0], row[1], owner, company, row[2])
    cfg = row[5]["config"]
    check((cfg["model_id"], cfg["version"], cfg["snapshot"]) == row[:3], "Referencia predictiva inconsistente.")
    return dict(row[5], run_id=str(run_id), created_at=row[3], status=row[4],
                latest=resolved["model"]["current_version"] == row[1])


def attach(frame, request, owner, origin, warnings):
    cfg = request.config
    try:
        data = read(cfg.forecast_id, owner, request.company_id)
    except storage.StorageError as exc:
        raise ProcurementSourceError(str(exc), exc.status_code) from exc
    spec = data["config"]
    check((spec["model_id"], spec["version"], spec["snapshot"]) ==
          (str(request.model_id), request.model_version, request.expected_snapshot_sha256),
          "El pronóstico pertenece a otra publicación.")
    check(data["status"] == "ready" and spec["level"] == "codigo" and data["aggregation"] == "direct",
          "Se requieren pronósticos aprobables por artículo, sin series bloqueadas.")
    check(spec["frequency"] in {"D", "W-SUN", "M"} and spec["days"] in {30, 60, 90}
          and spec["cutoff"] == str(cfg.fecha_corte), "Frecuencia, corte u horizonte incompatibles.")
    check(spec["unit"] == cfg.unidad and sorted(spec["warehouses"]) == sorted(cfg.almacenes),
          "Unidad o selección de almacenes incompatible.")
    check(cfg.agrupar and not frame.codigo.duplicated().any(), "Consolida por artículo antes de usar el pronóstico.")
    if "fecha_snapshot" in frame:
        check(pd.to_datetime(frame.fecha_snapshot, utc=True).dt.date.eq(cfg.fecha_corte).all(),
              "El snapshot debe coincidir con el corte del pronóstico.")
    lead = frame.leadtime.where(frame.leadtime > 0, cfg.leadtime) if "leadtime" in frame else pd.Series(cfg.leadtime)
    check(lead.max()+30 <= spec["days"], "El horizonte no cubre plazo más 30 días de reposición.")
    rows = {s["key"]: s for s in data["series"]}
    check(len(rows) == len(data["series"]) and set(rows) == set(frame.codigo),
          "Los artículos de inventario y pronóstico no coinciden exactamente.")
    for record in frame.to_dict("records"):
        item = rows[record["codigo"]]
        locations = origin.get("_locations", {}).get(record["codigo"], [])
        check(item["warehouses"] == locations, "Almacenes observados incompatibles por artículo.")
        check(item["master"] == record.get("maestro") and not item["blockers"],
              "Identidad maestra o calidad incompatible.")
    origin.pop("_locations", None)
    frame["Pronóstico central"] = frame.codigo.map({k: s["total"] for k, s in rows.items()})
    frame["Método predictivo"] = frame.codigo.map({k: s["method"] for k, s in rows.items()})
    frame["Demanda predictiva mensual"] = frame["Pronóstico central"] * (30 / spec["days"]) * cfg.factor_demanda
    origin["forecast"] = dict(run_id=data["run_id"], cutoff=spec["cutoff"], days=spec["days"],
                              frequency=spec["frequency"], factor=cfg.factor_demanda, source_id=spec["source_id"])
    warnings.append(f"Demanda sustituida por tasa de {spec['days']} días × 30. Factor manual {cfg.factor_demanda}.")
    if not data["latest"]:
        warnings.append("El pronóstico corresponde a una versión anterior.")
    warnings.extend(sorted({msg for s in rows.values() for msg in s["warnings"]}))
