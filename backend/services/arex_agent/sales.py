"""Rankings por unidades calculados en la sesión autenticada."""
import re
import unicodedata
from typing import Literal

import pandas as pd
from pydantic import Field

from core.carga import detectar_mapeo, resolver_columnas_venta
from .orchestrator import public_frame
from .registry import Args


class Ranking(Args):
    source: Literal["datos", "proyectado"]
    marca: str | None = Field(None, min_length=1, max_length=150)
    limit: int = Field(1, ge=1, le=10)


def direct_request(message):
    """Solo consultas globales inequívocas. Las restricciones las interpreta Gemini."""
    text = unicodedata.normalize("NFKD", message.casefold()).encode("ascii", "ignore").decode()
    if not re.search(r"\bmarcas?\b", text) or not re.search(r"\b(articulo|producto|codigo|sku)s?\b", text):
        return False
    if not re.search(r"\b(mas vendid[oa]s?|mayor(?:es)? ventas?|mas ventas?|mas se (?:ha )?vendido)\b", text):
        return False
    return not re.search(
        r"\d|\b(mes|meses|ano|semana|periodo|desde|entre|familia|categoria|precio|monto|importe|"
        r"facturacion|dinero|rentabilidad|filtra\w*|grafico|reporte|top|compara\w*|aumenta\w*|"
        r"modifica\w*|elimina\w*|agrega\w*|cambia\w*|propuesta|excepto|solo|seleccionad\w*)\b"
        r"|\bmarca (?!y\b|con mas\b|mas vendida\b|que mas\b|en proyectado\b)[a-z]+", text)


def _leaders(frame, dimension, limit):
    valid = frame.loc[frame[dimension].notna() & frame[dimension].ne("") & frame.units.notna()]
    if valid.empty:
        return [], 0
    totals = valid.groupby(dimension, sort=False).units.sum()
    winners = totals[totals > 0].nlargest(limit, keep="all")
    labels = valid.drop_duplicates(dimension).set_index(dimension)
    entries = []
    for key, value in winners.head(10).items():
        row = labels.loc[key]
        entry = {"marca": str(row.brand)[:150] if pd.notna(row.brand) else "", "unidades": float(value)}
        if dimension == "code":
            entry.update(codigo=str(key)[:120], descripcion=str(row.description)[:160])
        entries.append(entry)
    return entries, len(winners)


def ranking(ctx, args):
    projected = args["source"] == "proyectado"
    session = ctx.projected() if projected else ctx.dataset()
    df = public_frame(session.dataframe)
    if projected:
        config = session.config or {}
        mapping = {"codigo": "Código", "marca": "Marca", "descripcion": "Descripción"}
    else:
        config = ctx.mapping
        mapping = detectar_mapeo(list(df.columns))
        mapping.update({k: v for k, v in ctx.mapping.items() if v in df})
    if any(mapping.get(k) not in df for k in ("marca", "codigo")):
        raise ValueError("Falta identificar Marca o Código. Revisa el mapeo de la fuente.")
    months = resolver_columnas_venta(list(df.columns), config.get("ventas_ultimo"), config.get("ventas_actual"))
    if projected:
        months = months[:config.get("hist", 12)]
    if projected and "Unidades vendidas histórico" in df and (months or not session.config):
        units = pd.to_numeric(df["Unidades vendidas histórico"], errors="coerce")
    elif months:
        units = df[months].apply(pd.to_numeric, errors="coerce").clip(lower=0).sum(axis=1, min_count=1)
    elif not projected and mapping.get("unidades_venta") in df:
        units = pd.to_numeric(df[mapping["unidades_venta"]], errors="coerce")
    else:
        raise ValueError("Faltan ventas observadas. Asigna las columnas mensuales o las unidades vendidas.")
    values = pd.DataFrame({
        "units": units,
        "code": df[mapping["codigo"]].astype("string").str.strip(),
        "brand": df[mapping["marca"]].astype("string").str.strip(),
        "description": df[mapping["descripcion"]].fillna("").astype(str) if mapping.get("descripcion") in df else "",
    })
    values["brand_key"] = values.brand.str.casefold()
    if args.get("marca"):
        values = values.loc[values.brand_key.eq(args["marca"].strip().casefold())]
    limit = args.get("limit", 1)
    brands, n_brands = _leaders(values, "brand_key", limit)
    items, n_items = _leaders(values, "code", limit)
    return dict(source=args["source"], rows=len(values), months=len(months), brands=brands, articles=items,
                brand_count=n_brands, article_count=n_items, partial=bool(projected and session.more_rows_available))


def describe(result, requested_projection):
    def count(n):
        return f"{n:,.2f}".rstrip("0").rstrip(".").translate(str.maketrans(".,", ",."))

    lines = []
    if result["source"] == "proyectado":
        lines.append("Proyectado")
    elif requested_projection:
        lines.append("Sin resultado de Proyectado seleccionado. Calculé el ranking sobre la fuente activa")
    else:
        lines.append("Fuente activa")
    lines[0] += f' · {count(result["rows"])} filas'
    if result["months"]:
        lines[0] += f' · {result["months"]} meses'
    if result["partial"]:
        lines.append("La fuente contiene más filas que el resultado disponible.")
    for entry in result["brands"]:
        lines.append(f'Marca líder — {entry["marca"]} | {count(entry["unidades"])} unidades')
    for entry in result["articles"]:
        lines.append(f'Artículo líder — {entry["codigo"]} · {entry["descripcion"]} | {count(entry["unidades"])} unidades')
    if not result["brands"] or not result["articles"]:
        lines.append("Faltan identificadores o ventas positivas para completar el ranking.")
    if result["brand_count"] > 1 or result["article_count"] > 1:
        lines.append("Hay empate en el primer puesto. Se muestran hasta diez por grupo.")
    return "\n".join(lines)
