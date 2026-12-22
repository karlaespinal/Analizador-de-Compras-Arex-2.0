"""Series observadas de un único hecho publicado, sin multiplicar filas."""
import re
from time import perf_counter

import numpy as np
import pandas as pd

from backend.services.consolidation.analytics import engine
from backend.services.procurement_context import check, published_master
from backend.services.projected_procurement import _consumable, _load_published_source, _normalize
from backend.services.predictive_evaluation import evaluate, features
from core.carga import _ventas_por_mes

ALIASES = {
    "codigo": "sku|codigo|codigo articulo|product code|codigo producto",
    "fecha": "fecha|date|fecha venta|sale date|saledate",
    "cantidad": "unidades|qty|cantidad|unidades vendidas|quantity|units",
    "devolucion": "devoluciones|returns", "unidad": "unidad|unit|uom",
    "almacen": "almacen|warehouse|sucursal", "marca": "marca|brand",
    "familia": "familia|family", "categoria": "categoria|category",
    "proveedor": "proveedor|supplier|supplierid", "descripcion": "descripcion|product",
    "cliente": "cliente|customerid", "vendedor": "vendedor|sellerid", "zona": "zona|zone",
    "inventario": "inventario|stock|disponible", "evento": "evento|event",
    "id": "saleid|id venta|id transaccion", "identidad": "estado identidad|identity status",
    "maestro": "master id|codigo maestro",
}
MONEY = {"amount", "importe", "total", "monto", "precio", "revenue", "cost", "costo",
         "value", "valor", "money", "currency", "moneda", "usd", "eur", "bob"}


def measure_column(measure):
    if measure.get("column"):
        return measure["column"]
    simple = re.fullmatch(r"SUM\(\s*([^()]+?)\s*\)", measure.get("expression", ""), re.I)
    return simple.group(1) if simple else None


def suggest(source, catalog):
    types = {v["name"]: v["dtype"] for v in source.get("dtype_manifest", [])}
    semantic = [d for k in ("dimensions", "measures") for d in catalog.get(k, [])
                if d.get("source_id") == source["source_id"]]
    result = {}
    for role, names in ALIASES.items():
        for col in source["columns"]:
            if _normalize(col) not in names.split("|"):
                continue
            dtype = types.get(col, "").lower()
            tokens = ("int", "float", "decimal") if role in ("cantidad", "inventario", "devolucion") else (
                ("date", "time") if role == "fecha" else ("str", "object", "text"))
            if any(x in dtype for x in tokens):
                evidence = [col, dtype] + [str(d.get("label") or d.get("name") or col)
                                            for d in semantic if measure_column(d) == col]
                result.setdefault(role, []).append(dict(column=col, evidence=evidence))
    return result


def published_data(config, owner, company):
    sid, model = str(config.source_id), str(config.model_id)
    resolved = _consumable(model, config.version, owner, company, config.snapshot)

    def load(source):
        return _load_published_source(model, config.version, source, owner, company, config.snapshot)

    raw, meta, trace = load(sid)
    trace["published_at"] = resolved["published"].get("published_at")
    trace["latest"] = resolved["model"]["current_version"] == config.version
    if config.dimension_id:
        target = str(config.dimension_id)
        tables = {t["source_id"]: t for t in resolved["catalog"]["tables"]}
        path = engine._unique_path(sid, target, resolved["relationships"], tables)
        check(len(path) == 1, "Elige una dimensión directa confirmada.")
        keys, remote = engine._join_key_names(path[0][2], sid)
        dim, _, ref = load(target)
        check(raw.memory_usage(deep=True).sum()+dim.memory_usage(deep=True).sum() <= 128*1024**2,
              "El conjunto supera 128 MiB.")
        check(config.dimension_column in dim and not dim.duplicated(remote).any()
              and not dim[remote].isna().any().any(), "Dimensión ausente o de cardinalidad ambigua.")
        published_master(dim, pd.DataFrame(index=dim.index), ref, "dimension")
        check("__nivel" not in raw, "Nombre de columna reservado.")
        indexed = dim.set_index(remote, drop=False)[config.dimension_column].rename("__nivel")
        raw = raw.join(indexed, on=keys, validate="m:1")
        trace["dimension"] = ref
    for measure in resolved["catalog"].get("measures", []):
        if measure.get("source_id") == sid and config.mapping.get("cantidad") and (
                measure_column(measure) == config.mapping["cantidad"]):
            if measure.get("unit"):
                check(measure["unit"] == config.unit, "Unidad distinta de la medida publicada.")
            check(not measure.get("currency") and not any(token in str(measure.get("format")).lower()
                                                           for token in ("currency", "percent")),
                  "La medida publicada no representa unidades.")
    return raw.reset_index(drop=True), trace


def prepare(raw, config, trace):
    mapping = dict(config.mapping)
    check(set(mapping) <= ALIASES.keys() and set(mapping.values()) <= set(raw)
          and raw.columns.is_unique, "Mapeo desconocido o ajeno al snapshot.")
    if config.dimension_id:
        mapping[config.level] = "__nivel"
    check(config.cutoff.year in range(1901, 2200), "Corte fuera del calendario admitido.")
    cutoff = pd.Timestamp(config.cutoff)
    freq = config.frequency
    end = cutoff.to_period(freq)
    check(end.end_time.date() == config.cutoff, "Período incompleto. Usa un cierre mensual o domingo para semanas.")
    frame = raw[list(mapping.values())].rename(columns={v: k for k, v in mapping.items()}).copy()
    published_master(raw, frame, trace, "ventas")
    for role in ("unidad", "identidad", "almacen"):
        check(role in frame or not any(_normalize(c) in ALIASES[role].split("|") for c in raw),
              f"Mapea {role} para validar el ámbito de las series.")
    warnings = []
    if not trace.get("latest", True):
        warnings.append("Existe una publicación posterior.")
    if "maestro" not in frame and "master_id" in raw and not trace.get("mdm_reference"):
        raise ValueError("Verifica la procedencia del identificador maestro.")
    if config.layout != "wide":
        dates = pd.to_datetime(frame.fecha, format="ISO8601", errors="coerce", utc=True).dt.tz_localize(None)
        check(dates.notna().all(), "Fecha de venta inválida. Usa fechas ISO.")
        frame = frame.loc[dates.dt.normalize() <= cutoff].copy()
        frame["period"] = dates.loc[frame.index].dt.to_period(freq)
    if config.warehouses:
        check(set(config.warehouses) <= set(frame.almacen), "Almacenes fuera del histórico.")
        frame = frame.loc[frame.almacen.isin(config.warehouses)].copy()
    check(not frame.empty, "Sin observaciones hasta el corte.")
    for role in {"codigo", config.level, "almacen", "maestro"} & set(frame):
        check(frame[role].map(lambda v: isinstance(v, str) and 0 < len(v) <= 256 and bool(v.strip())).all(),
              f"{role} debe contener identificadores de texto exactos sin vacíos.")
    if "identidad" in frame:
        check(frame.identidad.map(_normalize).isin({"confirmed", "confirmado", "confirmada", "approved", "aprobado", "aprobada"}).all(),
              "Identidades sin aprobación.")
    if "maestro" in frame:
        check("identidad" in frame and frame.groupby("codigo").maestro.nunique().max() == 1
              and frame.groupby("maestro").codigo.nunique().max() == 1, "Identidad maestra ambigua.")
    if "almacen" in frame:
        check(frame.almacen.nunique() <= 100, "Filtra hasta 100 almacenes por ejecución.")
    if "unidad" in frame:
        check(frame.unidad.eq(config.unit).fillna(False).all(), "Se detectaron unidades distintas.")
    else:
        warnings.append(f"Unidad declarada manualmente: {config.unit}.")
    if config.level == "proveedor":
        check(frame.groupby("codigo").proveedor.nunique().max() == 1, "Proveedor ambiguo por artículo.")
    groups = sorted(set(frame[config.level]))
    if config.selections:
        check(set(config.selections) <= set(groups), "Selección ausente del histórico.")
        frame = frame.loc[frame[config.level].isin(config.selections)].copy()
    check(frame[config.level].nunique() <= 20, "Selecciona hasta 20 series por ejecución.")
    keys = ["codigo"] + (["almacen"] if "almacen" in frame else [])
    months = {}
    if config.layout == "wide":
        months = _ventas_por_mes(list(raw))
        check(months and len(months) == sum(bool(_ventas_por_mes([c])) for c in raw)
              and not set(months.values()) & set(mapping.values()), "Histórico M ausente o duplicado.")
        check(not frame.duplicated(keys).any(), "Código y almacén repetidos en matriz mensual.")
    else:
        check(not MONEY.intersection(_normalize(mapping["cantidad"]).split()), "Importe monetario incompatible.")
        if config.layout == "periods":
            check(not frame.duplicated(keys+["period"]).any(), "Períodos duplicados en ventas agregadas.")
        elif "id" in frame:
            check(not frame.id.isna().any() and frame.id.is_unique, "Identificadores de línea duplicados o ausentes.")
        else:
            check(not frame.duplicated().any(), "Filas idénticas. Mapea un identificador de línea.")
            warnings.append("Sin identificador de línea no se pueden descartar todos los duplicados.")
        for col in ("cantidad", "devolucion", "inventario"):
            if col in frame:
                frame[col] = pd.to_numeric(frame[col], errors="raise").astype(float)
                check(np.isfinite(frame[col].dropna()).all(), "Cantidad no finita.")
        if "devolucion" in frame:
            check(frame.devolucion.ge(0).all() and not frame.cantidad.lt(0).any(), "Devoluciones ambiguas.")
            frame["cantidad"] -= frame.devolucion
    results = []
    for name, part in frame.groupby(config.level, sort=True):
        notes = list(warnings)
        blockers = []
        if months:
            labels = pd.period_range(end=end, periods=max(months), freq="M")
            values = [pd.to_numeric(raw.loc[part.index, months[i]], errors="raise").sum(min_count=len(part))
                      if i in months else np.nan for i in range(max(months), 0, -1)]
            observed = pd.Series(values, index=labels, dtype=float)
        else:
            first = part.period.min()
            check(end.ordinal - first.ordinal < 730, "Máximo de 730 períodos por serie.")
            labels = pd.period_range(first, end, freq=freq)
            grouped = part.groupby("period").cantidad
            observed = grouped.sum().where(grouped.count() == grouped.size()).reindex(labels)
            if ("devolucion" in part and part.devolucion.gt(0).any()) or part.cantidad.lt(0).any():
                notes.append("Se usan ventas netas de devoluciones.")
        missing = int(observed.isna().sum())
        if missing:
            blockers.append(f"{missing} períodos sin información o con demanda desconocida.")
        if observed.lt(0).any():
            blockers.append("Ventas netas negativas. Revisa devoluciones.")
        check(np.isfinite(observed.dropna()).all() and observed.dropna().abs().le(1e12).all(),
              "Ventas fuera de rango.")
        if "inventario" not in part or part.inventario.isna().any():
            notes.append("Ventas como aproximación a demanda. Sin disponibilidad histórica completa.")
        if "inventario" in part and part.inventario.le(0).any():
            blockers.append("Posible demanda censurada por falta de existencias.")
        y = observed.to_numpy(dtype=float)
        label = "Insuficiente"
        if not blockers:
            label, _, _ = features(y, freq)
            if len(y) >= 6:
                q1, q3 = np.quantile(y, [.25, .75])
                if ((y < q1-3*(q3-q1)) | (y > q3+3*(q3-q1))).any():
                    notes.append("Valores atípicos conservados.")
                if np.mean(y[:-1]) and abs(y[-1]-y[-2]) > np.mean(y[:-1]):
                    notes.append("Cambio pronunciado en el último período.")
        if label in ("Intermitente", "Alta variabilidad"):
            notes.append(f"Demanda {label.lower()}. Revisa la estabilidad de la estimación.")
        results.append(dict(key=name, classification=label, warnings=notes, blockers=blockers,
                            warehouses=sorted(set(part.almacen)) if "almacen" in part else [],
                            master=part.maestro.iloc[0] if config.level == "codigo" and "maestro" in part else None,
                            labels=labels.astype(str).tolist(), values=[None if pd.isna(x) else float(x) for x in y]))
    return results


def execute(config, owner, company, preview=False):
    with engine.query_slot():
        start = perf_counter()
        raw, trace = published_data(config, owner, company)
        rows = prepare(raw, config, trace)
        elapsed = (perf_counter()-start)*1000
        if not preview:
            check(config.confirmed, "Confirma las unidades, la integridad del histórico y el mapeo.")
            for row in rows:
                evaluate(row, config, start+25)
        return dict(config=config.model_dump(mode="json"), series=rows, provenance=trace,
                    preparation_ms=elapsed, aggregation="direct", engine="AREX 7.4",
                    start=(config.cutoff+pd.Timedelta(days=1)).isoformat(),
                    end=(config.cutoff+pd.Timedelta(days=config.days)).isoformat())
