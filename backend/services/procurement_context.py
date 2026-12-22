"""Contrato de granos publicados. Sólo produce insumos para core.proyectado."""
import numpy as np
import pandas as pd

from core.carga import resolver_columnas_venta, _ventas_por_mes
from backend.services.projected_procurement import (
    MAX_PUBLISHED_SOURCE_MEMORY_BYTES, ProcurementSourceError, _NUMERIC_ROLES,
    _load_published_source, _normalize,
)

LINE = {"codigo", "orden", "linea"}
ITEM = {"descripcion", "marca", "familia", "categoria", "proveedor", "costo", "moneda",
        "minimo", "maximo", "leadtime", "min_pedido_proveedor", "multiplo_proveedor",
        "identidad", "maestro", "numero_interno"}
FEEDS = {
    "articulos": ({"codigo"}, ITEM),
    "proveedores": ({"proveedor", "nombre"}, {"leadtime", "min_pedido_proveedor", "multiplo_proveedor"}),
    "ventas": ({"codigo", "fecha", "cantidad"}, {"almacen", "tipo"}),
    "ordenes": (LINE | {"ordenada", "recibida", "estado"},
                {"pendiente", "proveedor", "almacen", "fecha_pedido", "fecha_llegada"}),
    "envios": (LINE | {"transito"}, {"almacen", "proveedor"}),
}


def check(condition, message):
    if not condition:
        raise ProcurementSourceError(message)


def numeric(frame, col, nullable=False):
    values = pd.to_numeric(frame[col], errors="coerce")
    valid = np.isfinite(values) & (values.ge(0) if col != "cantidad" else True)
    if nullable:
        valid |= frame[col].isna()
    check(valid.fillna(False).all(), f"{col}: cantidad inválida o ausente.")
    frame[col] = values


def published_master(raw, part, trace, role):
    reference = trace.get("mdm_reference")
    if not reference:
        check("mdm_status" not in raw and "mdm_domain_id" not in raw,
              "Falta la referencia MDM validada en la publicación.")
        return
    required = {"master_id", "mdm_domain_id", "mdm_revision", "mdm_status", "mdm_attribute_provenance"}
    check(required <= set(raw) and raw.mdm_status.eq("active").fillna(False).all()
          and raw.mdm_domain_id.eq(reference["domain_id"]).fillna(False).all()
          and not raw.master_id.duplicated().any() and raw.master_id.notna().all(),
          "Registro maestro inactivo, ambiguo o de otro dominio.")
    if role != "proveedores":
        if "maestro" in part:
            check(part.maestro.equals(raw.master_id), "Código maestro incompatible con master_id.")
        part["maestro"] = raw.master_id
        part["identidad"] = "confirmed"
    for col in required:
        part[f"{role}_{col}"] = raw[col]


def validate(frame, cfg, name):
    for col in {"codigo", "orden", "linea", "almacen", "maestro"} & set(frame):
        check(frame[col].map(lambda x: isinstance(x, str) and bool(x.strip())
                            and x not in ("nan", "None")).all(),
              f"{name}: {col} requiere texto sin vacíos para preservar referencias.")
    if "identidad" in frame:
        bad = ~frame.identidad.map(_normalize).isin(["confirmed", "confirmada", "confirmado", "approved", "aprobada", "aprobado"])
        check(not bad.any(), f"Identidad sin confirmar ({bad.sum()}): {frame.loc[bad, 'codigo'].head().tolist()}")
    check("maestro" not in frame or "identidad" in frame, "Falta el estado de identidad del maestro.")
    for col in ("unidad", "moneda"):
        if col in frame:
            expected = getattr(cfg, col)
            check(expected and frame[col].eq(expected).fillna(False).all(),
                  f"{name}: {col} incompatible o sin configurar.")
    for col in (_NUMERIC_ROLES | {"cantidad", "recibida", "ordenada", "pendiente"}) & set(frame):
        numeric(frame, col, col == "costo" or (col == "stock" and cfg.aceptar_stock_nulo_como_cero))


def join_dimension(frame, dim, key):
    check(key in frame, f"Mapea {key} para vincular el maestro.")
    check(not dim[key].duplicated().any() and not dim[key].isna().any(),
          f"Identidad ambigua o duplicada en {key}: {dim.loc[dim[key].duplicated(), key].head().tolist()}")
    missing = frame.loc[~frame[key].isin(dim[key]), key]
    check(missing.empty, f"Sin correspondencia en {key}: {missing.head().tolist()}")
    overlap = set(frame).intersection(dim) - {key, "unidad", "moneda"}
    check(not overlap, f"Atributos con dos orígenes: {sorted(overlap)}")
    return frame.join(dim.set_index(key).drop(columns=["unidad", "moneda"], errors="ignore"),
                      on=key, validate="many_to_one")


def sales_periods(sales, codes, cfg, diagnostics, warnings):
    check(cfg.fecha_corte, "Ventas transaccionales requieren fecha de corte.")
    cutoff = pd.Timestamp(cfg.fecha_corte)
    dates = pd.to_datetime(sales.fecha, format="ISO8601", errors="coerce", utc=True).dt.tz_localize(None)
    check(dates.notna().all(), "Fechas de venta inválidas.")
    periods = pd.period_range(end=cutoff, periods=cfg.hist, freq="M")
    sales = sales.assign(periodo=dates.dt.to_period("M"))
    sales = sales.loc[sales.periodo.between(periods[0], periods[-1]) & (dates.dt.normalize() <= cutoff)].copy()
    if "tipo" in sales:
        kind = sales.tipo.map(_normalize)
        check(kind.isin(["venta", "sale", "devolucion", "return"]).all(), "Tipo de venta desconocido.")
        mask = kind.isin(["devolucion", "return"])
        sales.loc[mask, "cantidad"] = -sales.loc[mask, "cantidad"].abs()
    diagnostics["returns"] = int(sales.cantidad.lt(0).sum())
    matrix = sales.groupby(["codigo", "periodo"]).cantidad.sum().unstack().reindex(index=codes, columns=periods)
    matrix.columns = [f"M.{i}" for i in range(cfg.hist, 0, -1)]
    return matrix


def reconcile(orders, shipments, cfg, diagnostics):
    keys = ["orden", "linea"]
    for table in (orders, shipments):
        if table is None:
            continue
        check(not table.duplicated(keys).any(), "Orden/línea duplicada. Consolida los envíos parciales antes de continuar.")
    orders = orders.copy()
    status = orders.estado.map(_normalize)
    cancelled = status.isin(["cancelada", "cancelado", "cancelled", "canceled"])
    closed = status.isin(["closed", "received", "cerrada", "recibida"])
    check((cancelled | closed | status.isin(["open", "abierta", "parcial", "partial", "en transito", "pendiente"])).all(),
          "Estado de orden desconocido.")
    balance = orders.ordenada - orders.recibida
    check(balance.ge(0).all() and balance[closed].eq(0).all(), "Recepción incompatible con orden.")
    balance = balance.mask(cancelled, 0)
    if "pendiente" in orders:
        check(np.isclose(balance, orders.pendiente, rtol=0, atol=1e-8).all(), "Discrepancia de cantidad pendiente.")
    if "fecha_pedido" in orders or "fecha_llegada" in orders:
        for col in ("fecha_pedido", "fecha_llegada"):
            if col in orders:
                orders[col] = pd.to_datetime(orders[col], errors="coerce", utc=True).dt.tz_localize(None)
                check(orders[col].notna().all(), f"{col} inválida.")
        if "fecha_pedido" in orders:
            check(cfg.fecha_corte and orders.fecha_pedido.dt.date.le(cfg.fecha_corte).all(), "Pedido posterior al corte o corte ausente.")
            if "fecha_llegada" in orders:
                check(orders.fecha_llegada.ge(orders.fecha_pedido).all(), "Llegada anterior al pedido.")
    diagnostics.update(cancelled_orders=int(cancelled.sum()), partial_receipts=int(((orders.recibida > 0) & (balance > 0)).sum()))
    orders["compra"] = balance
    orders["transito"] = 0.
    if shipments is not None:
        match = keys + ["codigo"] + [k for k in ("almacen", "proveedor") if k in shipments and k in orders]
        merged = shipments.merge(orders[match + ["compra"]], how="left", on=match, validate="1:1")
        check(merged.transito.le(merged.compra).all(), "Envío sin orden compatible, cancelado o superior al saldo.")
        orders["transito"] = orders.set_index(keys).index.map(shipments.set_index(keys).transito).fillna(0).to_numpy()
    orders["pendiente_despacho"] = orders.compra - orders.transito
    sums = dict.fromkeys(["compra", "transito", "pendiente_despacho"], "sum")
    if "fecha_llegada" in orders:
        orders.loc[orders.compra.eq(0), "fecha_llegada"] = pd.NaT
        sums["fecha_llegada"] = "min"
    return orders.groupby("codigo").agg(sums)

def integrate(request, owner, raw, meta, mapping, origin, warnings):
    cfg = request.config
    diag = origin["planning_diagnostics"]
    name = str(meta.get("logical_name") or "Modelo publicado")
    if not mapping.get("codigo") or not mapping.get("stock"):
        return raw, name, mapping, origin, warnings
    check(not cfg.consolidar_equivalentes, "No se admite equivalencia comercial como identidad publicada.")
    fields = {k: v for k, v in mapping.items() if v}
    periods = resolver_columnas_venta(list(raw), cfg.ventas_ultimo, cfg.ventas_actual)
    check(bool(cfg.ventas_ultimo) == bool(cfg.ventas_actual), "Define ambos extremos del histórico.")
    if not cfg.ventas_ultimo:
        months = _ventas_por_mes(list(raw))
        check(not months or set(months) == set(range(1, max(months)+1)),
              "Hay períodos M ausentes. Completa el calendario o selecciona un rango explícito.")
        check(len(months) == sum(bool(_ventas_por_mes([col])) for col in raw),
              "Dos columnas representan el mismo mes.")
    check(not set(periods).intersection(fields.values()), "Un período también está asignado como atributo.")
    check(not set(periods).intersection(fields), "Conflicto de nombres de períodos.")
    frame = raw[list(fields.values()) + periods].rename(columns={v: k for k, v in fields.items()}).copy()
    check(not frame.empty, "Inventario vacío.")
    published_master(raw, frame, origin, "inventario")
    validate(frame, cfg, "Inventario")
    if diag["ambiguous_identity_rows"]:
        raise ProcurementSourceError("Identidad ambigua. Revisa las correspondencias antes de calcular.")
    if diag["duplicate_order_line_rows"]:
        raise ProcurementSourceError("Posible duplicado de orden y línea en inventario.")
    if "fecha_snapshot" in frame:
        days = pd.to_datetime(frame.fecha_snapshot, utc=True).dt.date
        check(days.nunique() == 1, "Las existencias no comparten fecha de corte.")
        if days.iloc[0] != cfg.fecha_corte:
            warnings.append(f"Último inventario anterior al corte: {days.iloc[0]}.")
            check(not cfg.feeds, "Las fuentes combinadas requieren inventario al corte.")
    if not mapping.get("fecha_snapshot"):
        check(not any(_normalize(c) in {"fecha snapshot", "snapshot date", "fecha inventario", "inventory date",
                                         "fecha corte inventario"} for c in raw),
              "Mapea la fecha del snapshot antes de planificar.")
    for key, aliases in (("unidad", {"unidad", "unit", "uom"}), ("moneda", {"moneda", "currency"}),
                         ("identidad", {"estado identidad", "identity status"})):
        if key not in frame and any(_normalize(c) in aliases for c in raw):
            raise ProcurementSourceError(f"Mapea {key} para verificar la compatibilidad.")
    if "almacen" in frame:
        check(not frame.duplicated(["codigo", "almacen"]).any(), "Inventario duplicado por artículo y almacén.")
    elif cfg.feeds:
        check(not frame.codigo.duplicated().any(), "Inventario duplicado sin almacén.")
    if "transito" in frame and "pendiente_despacho" in frame:
        check(not ((frame.transito > 0) & (frame.pendiente_despacho > 0)).any(),
              "Conciliación requerida. Usa órdenes y envíos por línea para evitar contar dos veces.")
    used = {str(request.source_id)}
    budget = int(raw.memory_usage(deep=True).sum())
    feeds = {}
    origin["feeds"] = {}
    for role, feed in cfg.feeds.items():
        sid = str(feed.source_id)
        check(sid not in used, "No reutilices la misma fuente para varios granos.")
        used.add(sid)
        required, optional = FEEDS[role]
        selected = set(feed.fields)
        check(required <= selected <= required | optional | {"unidad"},
              f"{role}: revisa campos obligatorios {sorted(required)} y roles permitidos.")
        data, _, trace = _load_published_source(str(request.model_id), request.model_version, sid,
                                                owner, request.company_id, request.expected_snapshot_sha256)
        budget += int(data.memory_usage(deep=True).sum())
        check(budget <= MAX_PUBLISHED_SOURCE_MEMORY_BYTES, "Fuentes combinadas superiores a 128 MiB.")
        check(set(feed.fields.values()) <= set(data), f"{role}: columna fuera de la versión.")
        if any(_normalize(c) in {"unidad", "unit", "uom"} for c in data) and "unidad" not in selected:
            raise ProcurementSourceError(f"{role}: falta mapear unidad.")
        if role == "articulos":
            for field, aliases in (("identidad", {"identity status", "estado identidad"}),
                                   ("moneda", {"moneda", "currency"})):
                check(field in selected or not any(_normalize(c) in aliases for c in data),
                      f"{role}: falta mapear {field}.")
        part = data[list(feed.fields.values())].rename(columns={v: k for k, v in feed.fields.items()}).copy()
        published_master(data, part, trace, role)
        del data
        if cfg.almacenes and role in {"ventas", "ordenes", "envios"}:
            check("almacen" in part, f"{role}: falta almacén para aplicar el filtro.")
            part = part.loc[part.almacen.isin(cfg.almacenes)].copy()
        validate(part, cfg, role)
        if role in {"ventas", "ordenes", "envios"}:
            keys = ["codigo"] + (["almacen"] if "almacen" in part else [])
            check(set(keys) <= set(frame), "Falta almacén en inventario.")
            unmatched = ~pd.MultiIndex.from_frame(part[keys]).isin(pd.MultiIndex.from_frame(frame[keys]))
            check(not unmatched.any(), f"{role}: sin inventario vinculado {part.loc[unmatched, 'codigo'].head().tolist()}")
        feeds[role] = part
        origin["feeds"][role] = {"source_id": sid, "sha256": trace.get("artifact_sha256"),
                                  "mdm_reference": trace.get("mdm_reference")}
    if feeds:
        check(cfg.agrupar and cfg.unidad and cfg.fecha_corte, "Combinar requiere agrupación por artículo, unidad y corte.")
        if any("unidad" not in table for table in (frame, *feeds.values())):
            warnings.append(f"Confirma que las fuentes sin unidad usan {cfg.unidad}.")
    if "articulos" in feeds:
        frame = join_dimension(frame, feeds["articulos"], "codigo")
    if "proveedores" in feeds:
        frame = join_dimension(frame, feeds["proveedores"], "proveedor")
    if "maestro" in frame:
        check(frame.groupby("maestro").codigo.nunique().le(1).all(), "Varios códigos por maestro. Revisa la identidad.")
    if cfg.forecast_id and "almacen" in frame:
        origin["_locations"] = {code: sorted(set(group.almacen)) for code, group in frame.groupby("codigo")}
    if cfg.agrupar and frame.codigo.duplicated().any():
        constants = sorted((ITEM | {"venta_prom", "prediccion"}) & set(frame))
        if constants:
            check(not (frame.groupby("codigo")[constants].nunique(dropna=False) > 1).any().any(),
                  "Atributos incompatibles por artículo. Planifica por almacén.")
        if periods and frame[periods].isna().any().any() and not cfg.aceptar_ventas_nulas_como_cero:
            warnings.append("Falta confirmar períodos sin información por almacén.")
        if feeds:
            additive = {"stock", "fisico", "reservado", "comprometido", "valor_inventario",
                        "transito", "compra", "pendiente_despacho", "venta_prom", "prediccion", *periods}
            for col in periods:
                frame[col] = pd.to_numeric(frame[col], errors="raise")
            check(not frame[periods].lt(0).any().any(), "Consolida devoluciones por período antes de agregar almacenes.")
            agg = {col: "sum" if col in additive else "first" for col in frame if col != "codigo"}
            if "fecha_llegada" in frame:
                agg["fecha_llegada"] = "min"
            if "almacen" in frame:
                agg["almacen"] = lambda x: ", ".join(sorted(x))
            frame = frame.groupby("codigo", as_index=False).agg(agg)
    if "ventas" in feeds:
        check(not periods and "venta_prom" not in frame and "prediccion" not in frame,
              "Selecciona una sola fuente de demanda.")
        matrix = sales_periods(feeds["ventas"], frame.codigo.unique(), cfg, diag, warnings)
        periods = list(matrix)
        frame = frame.join(matrix, on="codigo")
    if "ordenes" in feeds:
        check(not {"compra", "transito", "pendiente_despacho", "fecha_llegada"}.intersection(frame),
              "No combines saldos agregados y líneas de órdenes.")
        orders = feeds["ordenes"]
        if "proveedor" in orders and "proveedores" in feeds:
            check(orders.proveedor.isin(feeds["proveedores"].proveedor).all(), "Proveedor desconocido en orden.")
        incoming = reconcile(orders, feeds.get("envios"), cfg, diag)
        frame = frame.join(incoming, on="codigo")
        for col in ["compra", "transito", "pendiente_despacho"]:
            frame[col] = frame[col].fillna(0)
        if not cfg.usar_pendiente:
            warnings.append("Se excluyen saldos aún no enviados según la configuración.")
    else:
        check("envios" not in feeds, "Vincula envíos a órdenes por número y línea.")
    if periods:
        active = periods[:cfg.hist]
        values = frame[active].apply(pd.to_numeric, errors="raise")
        check(np.isfinite(values.fillna(0)).all().all(), "Histórico no finito.")
        absent = values.isna()
        diag.update(rows_without_sales_history=int(absent.all(axis=1).sum()),
                    missing_periods=int(absent.sum().sum()), negative_periods=int((values < 0).sum().sum()),
                    rows_with_zero_sales_history=int(values.eq(0).all(axis=1).sum()))
        if diag.get("returns"):
            warnings.append(f"Devoluciones descontadas de la demanda: {diag['returns']}.")
        if absent.any().any():
            frame["Períodos sin información"] = absent.sum(axis=1)
            warnings.append(f"{diag['missing_periods']} períodos sin información. El motor los convertirá en cero solo con autorización.")
            if not cfg.aceptar_ventas_nulas_como_cero:
                warnings.append("Falta confirmar períodos sin información.")
        if diag["negative_periods"]:
            warnings.append("Hay ventas netas negativas. Se conservan como evidencia y el motor las limita a cero.")
            for col in active:
                if values[col].lt(0).any():
                    frame[f"Neto {col}"] = values[col]
        if len(periods) != cfg.hist:
            warnings.append(f"Histórico disponible {len(periods)}. Se usarán los primeros {len(active)} períodos.")
        if cfg.fecha_corte:
            cutoff = pd.Timestamp(cfg.fecha_corte)
            if not cutoff.is_month_end:
                warnings.append("Período de corte incompleto.")
            number = {col: i for i, col in _ventas_por_mes(periods).items()}
            check(not number or (len(number) == len(periods) and periods == sorted(periods, key=number.get, reverse=True)),
                  "El histórico debe ir del período más antiguo al más reciente.")
            diag["periods"] = {col: str(cutoff.to_period("M") - (number.get(col, len(periods)-i)-1))
                               for i, col in enumerate(periods) if col in active}
    diag.update(processable_items=int(frame.codigo.nunique()),
                rows_without_cost=int((~frame.costo.gt(0).fillna(False)).sum()) if "costo" in frame else len(frame),
                rows_without_supplier=int(frame.proveedor.fillna("").eq("").sum()) if "proveedor" in frame else len(frame))
    if "fecha_llegada" in frame and "ordenes" not in feeds:
        check(pd.to_datetime(frame.fecha_llegada.dropna(), errors="coerce", utc=True).notna().all(),
              "Fechas estimadas de llegada incompatibles.")
    if cfg.forecast_id:
        from backend.services.predictive_registry import attach
        attach(frame, request, owner, origin, warnings)
    elif cfg.factor_demanda != 1:
        metrics = periods[:cfg.hist] or [c for c in ("venta_prom", "prediccion") if c in frame]
        for col in metrics:
            frame[f"Base {col}"] = frame[col]
            frame[col] = pd.to_numeric(frame[col], errors="raise") * cfg.factor_demanda
        warnings.append(f"Escenario con factor de demanda {cfg.factor_demanda}. Se conserva la base.")
    if cfg.moneda and "moneda" not in frame and "costo" in frame:
        warnings.append(f"Confirma que los costos están en {cfg.moneda}.")
    origin["request"] = request.model_dump(mode="json", exclude={"confirmar_diagnostico", "confirmar_pronostico"})
    return frame, name, {key: key if key in frame else None for key in mapping}, origin, warnings
