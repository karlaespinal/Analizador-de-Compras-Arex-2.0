"""Informe privado de ventas. Dos rutas de cálculo, sin cambios al catálogo del proyecto."""
from calendar import monthrange
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import re

import pandas as pd

from backend.services.consolidation import projects, transforms
from backend.services.consolidation.analytics import engine
from backend.services.consolidation.analytics.catalog import validate_catalog
from backend.services.consolidation.analytics.indicators import compile_indicator
from backend.services.consolidation.relationships import validate_key_relationship
from .project_preview import ReviewRequired, _candidate, _cents, _money, _words
from .working_copy import _bindings, _keys


MAX_GROUPS = 500
SCOPES = ("general", "filtered", "parent")


def _check(condition):
    if not condition:
        raise ReviewRequired("El motor y el control independiente no coinciden. Se han retenido todas las cifras.")


def _pct(value, base):
    return format(Decimal(value) * 100 / base, ".6f") if base else None


@dataclass
class Totals:
    lines: int = 0
    sales: int = 0
    cost: int = 0

    def add(self, amount, cost):
        self.lines += 1
        self.sales += amount
        self.cost += cost

    def verify(self, row, with_cost):
        _check(row["lines"] == self.lines and row["sales"] == self.sales)
        result = dict(lines=self.lines, sales=_money(self.sales), cost=None, profit=None, margin_pct=None)
        if with_cost:
            profit = self.sales - self.cost
            _check(row["cost"] == self.cost and row["profit"] == profit)
            ratio = row["margin"]
            pct = _pct(profit, self.sales)
            _check((format(Decimal(str(ratio)) * 100, ".6f") if ratio is not None else None) == pct)
            result.update(cost=_money(self.cost), profit=_money(profit), margin_pct=pct)
        return result


def _date(value):
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.date()
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        value = date.fromisoformat(value)
    if type(value) is not date or not 1901 <= value.year <= 2200:
        raise ValueError
    return value


def _optional_fields(sales, code, warnings):
    costs = [c for c in sales if _words(c) in {
        "costo venta rd", "costo venta", "costo de ventas", "cost of sales", "cogs"}]
    dates = [c for c in sales if _words(c) in {"fecha", "fecha venta", "fecha de venta", "date", "sale date"}]
    cost = costs[0] if len(costs) == 1 else None
    day = dates[0] if len(dates) == 1 else None
    extras = {}
    if cost and (code == "DOP" or _words(cost) != "costo venta rd"):
        try:
            extras["expense"] = [_cents(v) for v in sales[cost]]
        except ReviewRequired:
            cost = None
    else:
        cost = None
    if not cost:
        warnings.append("Margen no disponible. Se requiere un único costo de venta por línea, completo, válido y en la misma moneda.")
    if day:
        try:
            extras["day"] = [_date(v) for v in sales[day]]
        except ValueError:
            day = None
    if not day:
        warnings.append("Comparativos no disponibles. Se requiere una fecha única por línea en formato de fecha o AAAA-MM-DD.")
    return cost, day, extras


def _schema(fact, dim, frames, code):
    sources = [dict(source_id=sid, logical_name=role, columns=list(frames[sid]), rows=len(frames[sid]))
               for sid, role in ((fact, "Ventas"), (dim, "Artículos"))]
    dimensions = [dict(dimension_id=key, source_id=dim, name=key, column=key, data_type="string")
                  for key in ("family", "article")]
    if "day" in frames[fact]:
        dimensions.append(dict(dimension_id="day", source_id=fact, name="day", column="day", data_type="date"))
    measures = []
    catalog = dict(tables=[dict(source_id=fact, classification="fact", name="Ventas", grain="Línea"),
                           dict(source_id=dim, classification="dimension", name="Artículos", grain="Clave completa")],
                   measures=measures, dimensions=dimensions, hierarchies=[], calendar=None)

    def base(name, expression):
        money = name != "lines"
        measures.append(dict(measure_id=name, name=name, source_id=fact, active=True, expression=expression,
                             aggregation_type="additive", null_policy="error", currency=code if money else "",
                             unit="currency" if money else "filas"))

    base("sales", "SUM(amount)")
    base("lines", "COUNT_ROWS()")
    if "expense" in frames[fact]:
        base("cost", "SUM(expense)")
        for key, template in (("profit", "finance.gross_margin"), ("margin", "finance.gross_margin_pct")):
            measures.append(compile_indicator(template, {"sales": "sales", "cogs": "cost"}, catalog,
                                              measure_id=key, name=key))
    return validate_catalog(catalog, sources), sources


def _mapping(sources, links):
    fact, amount = _candidate(sources, {"venta neta rd", "venta neta", "ventas netas", "net sales"}, "ventas netas")
    dim, family = _candidate(sources, {"familia", "family"}, "familia")
    if fact == dim:
        raise ReviewRequired("Selecciona ventas y un maestro de artículos separado.", ambiguous=True)
    by_id = {s.source_id: s for s in sources}
    sales, products = by_id[fact], by_id[dim]
    _, line = _candidate([sales], {"venta id", "id venta", "linea id", "sale id"}, "identificador de línea")
    _, currency = _candidate([sales], {"moneda", "currency"}, "moneda")
    pairs, _ = _bindings(sales, [products], links)
    _, left, right = pairs[0]
    articles = [r for l, r in zip(left, right)
                if l in _keys(sales).get("articulo", []) and r in _keys(products).get("articulo", [])]
    if (len(articles) != 1 or {line, amount, currency} & set(left) or family in right
            or len(set(left)) != len(left) or len(set(right)) != len(right)):
        raise ReviewRequired("Revisa la clave de artículo y el grano de la relación.", ambiguous=True)
    # La relación candidata solo se activa sobre las dos proyecciones privadas.
    edge = dict(source_id=fact, target_id=dim, source_columns=left, target_columns=right,
                status="confirmed", cardinality="N:1", filter_direction="single", relationship_id="analysis")
    others = [r for r in links if {r["source_id"], r["target_id"]} != {fact, dim}]
    engine._unique_path(fact, dim, [*others, edge], {sid: {} for sid in by_id})
    confirmed = any(r["status"] == "confirmed" and {r["source_id"], r["target_id"]} == {fact, dim} for r in links)
    return dict(fact=fact, dimension=dim, left=left, right=right, article=articles[0], amount=amount,
                family=family, line=line, currency=currency, confirmed=confirmed)


def _projection(sales, master, mapping, warnings):
    m = mapping
    left, right = m["left"], m["right"]
    check = validate_key_relationship(sales, left, master, right, "N:1")
    if (not check["valid"] or check["source_nulls"] or check["target_nulls"]
            or check["target_duplicates"] or check["matched_records"] != len(sales)):
        raise ReviewRequired("Se requiere N:1 con cobertura completa, sin huérfanos ni claves nulas o duplicadas en el maestro.")
    ids = sales[m["line"]].astype("string").str.strip()
    if ids.isna().any() or ids.eq("").any() or not ids.is_unique:
        raise ReviewRequired("No hay una línea única por identificador de venta.")
    codes = sales[m["currency"]].astype("string").str.strip().str.upper()
    code = str(codes.iloc[0])
    if (codes.isna().any() or codes.nunique() != 1 or not re.fullmatch("[A-Z]{3}", code)
            or (_words(m["amount"]) == "venta neta rd" and code != "DOP")):
        raise ReviewRequired("Se requiere una moneda única explícita y compatible con las ventas.")
    family = master[m["family"]].tolist()
    article = master[m["article"]].astype(str).tolist()
    if not all(isinstance(v, str) and 0 < len(v) <= 100 and v.strip() == v for values in (family, article) for v in values):
        raise ReviewRequired("Revisa nombres de familia y códigos de artículo. Usa la copia de trabajo para limpiar espacios.")
    if len(set(zip(family, article))) > MAX_GROUPS or len(set(family)) > 100:
        raise ReviewRequired("La vista admite hasta 100 familias y 500 combinaciones de familia y artículo.")
    amounts = [_cents(value) for value in sales[m["amount"]]]
    cost, day, extras = _optional_fields(sales, code, warnings)
    # Evitar pérdidas al promover los acumulados a float en expresiones derivadas.
    if sum(map(abs, amounts)) + sum(map(abs, extras.get("expense", []))) >= 2**53:
        raise ReviewRequired("El volumen monetario excede la precisión admitida por el informe.")
    m.update(cost=cost, date=day, matched=check["matched_records"], unique=check["source_unique_values"])
    lookup = dict(zip(master[right].itertuples(index=False, name=None), zip(family, article)))
    _check(len(lookup) == len(master))
    aliases = [f"k{i}" for i in range(len(left))]
    fact = pd.DataFrame({k: sales[c].to_numpy(copy=True) for k, c in zip(aliases, left)})
    dim = pd.DataFrame({k: master[c].to_numpy(copy=True) for k, c in zip(aliases, right)})
    fact["amount"] = amounts
    for key, values in extras.items():
        fact[key] = values
    dim["family"], dim["article"] = family, article
    edge = dict(source_id=m["fact"], target_id=m["dimension"], source_columns=aliases, target_columns=aliases,
                cardinality="N:1", filter_direction="single", status="confirmed", relationship_id="analysis")
    return code, lookup, {m["fact"]: fact, m["dimension"]: dim}, edge


def _windows(anchor):
    if not anchor:
        return {}
    start = anchor.replace(day=1)
    windows = {"current": (start, anchor)}
    for kind, first in (("previous_month", (start - timedelta(days=1)).replace(day=1)),
                        ("same_period_last_year", start.replace(year=start.year - 1))):
        days = min(anchor.day, monthrange(first.year, first.month)[1])
        windows[kind] = (first, first.replace(day=days))
    return windows


def _reference(sales, m, lookup, options, windows, checkpoint):
    # Control directo sobre el origen, sin merge, expresiones ni ventanas del motor.
    general, filtered = Totals(), Totals()
    families, products = defaultdict(Totals), defaultdict(Totals)
    periods = {kind: Totals() for kind in windows}
    articles = set(options.articles)
    if articles - {article for family, article in lookup.values() if not options.family or family == options.family}:
        raise ReviewRequired("Hay artículos que no pertenecen a la selección. Revisa los códigos.", ambiguous=True)
    columns = [*m["left"], m["amount"]] + [c for c in (m["cost"], m["date"]) if c]
    n = len(m["left"])
    for index, row in enumerate(sales[columns].itertuples(index=False, name=None)):
        if checkpoint and index % 4096 == 0:
            checkpoint()
        key = row[:n]
        if key not in lookup:
            raise ReviewRequired("Las claves solo coinciden tras una conversión. Revisa espacios y tipos.")
        family, article = lookup[key]
        selected = (not options.family or options.family == family) and (not articles or article in articles)
        value = _cents(row[n])
        cost = _cents(row[n + 1]) if m["cost"] else 0
        if windows:
            day = _date(row[-1])
            if selected:
                for kind, (first, last) in windows.items():
                    if first <= day <= last:
                        periods[kind].add(value, cost)
            if options.as_of and not windows["current"][0] <= day <= windows["current"][1]:
                continue
        general.add(value, cost)
        if selected:
            filtered.add(value, cost)
            families[family].add(value, cost)
            products[family, article].add(value, cost)
    if not filtered.lines:
        raise ReviewRequired("Sin líneas de venta en esta selección. Revisa período, familia y códigos.", ambiguous=True)
    return general, filtered, families, products, periods


def _compare(run, windows, periods, context, filters):
    results = []
    checked = set()

    def verify_single(kind):
        # Si no hay par comparable, verificar igualmente el lado que se mostrará.
        if kind in checked or not periods[kind].lines:
            return
        window = dict(context, as_of=windows[kind][1].isoformat())
        response = run(dimension_ids=[], measure_ids=["sales", "lines"], filters=filters, time_context=window)
        periods[kind].verify(response["totals"], False)
        checked.add(kind)

    for kind in ("previous_month", "same_period_last_year"):
        current, base = periods["current"], periods[kind]
        period, prior = windows["current"], windows[kind]
        item = dict(kind=kind, current_window=dict(start=period[0].isoformat(), end=period[1].isoformat()),
                    window=dict(start=prior[0].isoformat(), end=prior[1].isoformat()),
                    current=_money(current.sales) if current.lines else None,
                    previous=_money(base.sales) if base.lines else None,
                    current_lines=current.lines, previous_lines=base.lines, change=None, growth_pct=None, reason=None)
        if not current.lines or not base.lines:
            item["reason"] = "Sin líneas en uno de los períodos."
        elif period[1].day != prior[1].day:
            item["reason"] = "El mes de referencia es más corto. No se comparan cortes desiguales."
        else:
            result = run(dimension_ids=[], measure_ids=["sales", "lines"], filters=filters,
                         time_context=dict(context, comparison=kind, comparison_mode="equivalent_to_date"))
            comparison = result["comparison"]
            _check(comparison["window"] == item["window"] and comparison["current_window"] == item["current_window"])
            current.verify(result["totals"], False)
            base.verify(comparison["totals"], False)
            change = current.sales - base.sales
            _check(comparison["absolute_change"]["sales"] == change)
            item["change"] = _money(change)
            if base.sales > 0:
                pct = _pct(change, base.sales)
                _check(format(Decimal(str(comparison["percent_change"]["sales"])), ".6f") == pct)
                item["growth_pct"] = pct
            else:
                item["reason"] = "El crecimiento exige ventas de referencia positivas."
        if item["change"] is None:
            verify_single("current")
            verify_single(kind)
        results.append(item)
    return results


def _groups(result, keys, expected):
    rows = {tuple(row[k] for k in keys): row for row in result["records"]}
    _check(len(rows) == len(result["records"]) == result["total_rows"] and set(rows) == set(expected))
    return rows


def _reconcile(run, catalog, ref_totals, filters, context, options):
    general, filtered, families, products, periods = ref_totals
    measures = [m["measure_id"] for m in catalog["measures"]]
    with_cost = "cost" in measures
    window = context if options.as_of else None
    common = dict(time_context=window, filters=filters, measure_ids=measures)
    unfiltered = run(dimension_ids=[], time_context=window, filters=[], measure_ids=["sales", "lines"])
    general.verify(unfiltered["totals"], False)
    grouped = run(dimension_ids=["family"], **common)
    total = filtered.verify(grouped["totals"], with_cost)
    rows = _groups(grouped, ["family"], [(family,) for family in families])
    breakdown = []
    for family, reference in sorted(families.items()):
        item = reference.verify(rows[family,], with_cost)
        breakdown.append(dict(family=family, **item, general_pct=_pct(reference.sales, general.sales),
                              filtered_pct=_pct(reference.sales, filtered.sales)))

    detail = {}
    for scope in SCOPES:
        result = run(dimension_ids=["family", "article"], share_scope=scope, share_measure_id="sales", **common)
        filtered.verify(result["totals"], with_cost)
        records = _groups(result, ["family", "article"], products)
        share = result["share"]
        _check(share["scope"] == scope and share["measure_id"] == "sales")
        for key, reference in sorted(products.items()):
            name, article = key
            row = records[key]
            item = reference.verify(row, with_cost)
            parent = families[name].sales
            divisor = {"general": general.sales, "filtered": filtered.sales, "parent": parent}[scope]
            expected = _pct(reference.sales, divisor)
            _check(row[share["column"]] == expected)
            product = detail.setdefault(key, dict(family=name, article=article, **item, parent_total=_money(parent)))
            product[scope + "_pct"] = expected
    return dict(total=total, general_total=_money(general.sales), general_lines=general.lines,
                families=breakdown, articles=list(detail.values()))


def analyze(ref, owner, company, sources, links, options, checkpoint=None):
    mapping = _mapping(sources, links)
    fact, dim = mapping["fact"], mapping["dimension"]
    warnings = []
    with ExitStack() as stack:
        originals = {}
        for source in sources:
            if source.source_id in {fact, dim}:
                _, frame = stack.enter_context(projects.access_source(ref.project_id, source.source_id, owner, company))
                if not frame.columns.is_unique or list(frame.columns) != source.columns or not 0 < len(frame) <= 250_000:
                    raise ReviewRequired("Revisa encabezados y tamaño. El máximo es de 250 000 filas por fuente.")
                originals[source.source_id] = frame
        if sum(int(df.memory_usage(deep=True).sum()) for df in originals.values()) > transforms.MAX_PIPELINE_GRAPH_MEMORY_BYTES:
            raise ReviewRequired("Se excede la memoria de trabajo. Acota las fuentes.")
        code, lookup, frames, edge = _projection(originals[fact], originals[dim], mapping, warnings)
        anchor = None
        if mapping["date"]:
            latest = max(frames[fact]["day"])
            anchor = date.fromisoformat(options.as_of) if options.as_of else latest
            if anchor > latest:
                raise ReviewRequired("El corte supera la última fecha observada. Elige un día con cobertura.", ambiguous=True)
        elif options.as_of:
            raise ReviewRequired("No se puede aplicar el corte sin fechas válidas.")
        windows = _windows(anchor)
        totals = _reference(originals[fact], mapping, lookup, options, windows, checkpoint)

    catalog, metadata = _schema(fact, dim, frames, code)

    def run(**query):
        if checkpoint:
            checkpoint()
        return engine.run_query(catalog=catalog, relationships=[edge], sources=metadata,
                                request=dict(fact_source_id=fact, limit=MAX_GROUPS, **query),
                                source_loader=frames.get, owner_id=owner, company_id=company,
                                project_id=ref.project_id, revision=ref.revision, use_cache=False)

    filters = []
    if options.family:
        filters.append(dict(dimension_id="family", operator="eq", value=options.family))
    if options.articles:
        filters.append(dict(dimension_id="article", operator="in", value=options.articles))
    context = dict(dimension_id="day", operation="mtd", as_of=anchor.isoformat()) if anchor else None
    report = _reconcile(run, catalog, totals, filters, context, options)
    comparisons = _compare(run, windows, totals[-1], context, filters) if anchor else []
    period = "Todo el período" if not options.as_of else f"Del {windows['current'][0]} al {anchor}"
    if ("0.00" in (report["general_total"], report["total"]["sales"])
            or any("0.00" in (row["sales"], row["parent_total"]) for row in report["articles"])):
        warnings.append("Las razones con base cero quedan sin calcular.")
    templates = {m["system_template_id"]: m["system_template_version"]
                 for m in catalog["measures"] if m.get("system_template_id")}
    return dict(**report, version="F3.1", currency=code, period=period, options=options.model_dump(),
                trace=mapping, templates=templates, comparisons=comparisons, warnings=warnings)
