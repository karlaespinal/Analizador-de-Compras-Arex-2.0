"""Incorporación desde una fuente elegida en la interfaz, nunca por el modelo."""
import pandas as pd
from pydantic import Field, model_validator

from backend.services.data_sessions import access_data_session
from core.carga import detectar_mapeo
from core.proyectado import calcular_proyectado
from .orchestrator import public_frame
from .projected_edits import NUMERIC, RESERVED
from .registry import Args, Filter, register
from .selection import mask_for


class ImportItems(Args):
    code: str | None = Field(None, min_length=1, max_length=256)
    filters: list[Filter] = Field(default_factory=list, max_length=10)
    quantity: float | None = Field(None, ge=0)

    @model_validator(mode="after")
    def criteria(self):
        if bool((self.code or "").strip()) == bool(self.filters):
            raise ValueError("Indica un código o filtros de Datos Lineal.")
        return self


def source_ref(ctx, result):
    if ctx.lineal_id:
        if ctx.lineal_version is None:
            raise ValueError("Vuelve a seleccionar la fuente de Datos Lineal.")
        return ctx.lineal_id, ctx.lineal_version
    if result.source_dataset:
        return result.source_dataset, result.source_version
    raise ValueError("Selecciona una fuente de Datos Lineal en Proyectado.")


def read(ctx, result):
    key, version = source_ref(ctx, result)
    with access_data_session(key, ctx.owner, company_id=ctx.company) as session:
        from .context import verify_origin
        verify_origin(session,ctx.owner,ctx.company)
        if session.projected_id or session.edit_version != version:
            raise ValueError("Selecciona una fuente vigente de Datos Lineal, sin publicaciones.")
        return public_frame(session.dataframe), session.filename


def compatible_frame(frame, result):
    if not result.config or not result.mapping:
        raise ValueError("Calcula primero el resultado con el mapeo de Proyectado.")
    detected = detectar_mapeo(list(frame.columns))
    mapping = result.mapping
    # Conservar los nombres y las columnas del resultado. Solo reasignar roles inequívocos.
    columns = {name: frame[name] for name in result.input_columns if name in frame}
    for role, target in mapping.items():
        if not target or target in columns:
            continue
        alternative = detected.get(role)
        if alternative and alternative in frame:
            columns[target] = frame[alternative]
    required = [mapping.get("codigo"), mapping.get("stock"), *result.sales_columns]
    if not result.sales_columns:
        required += [mapping[k] for k in ("venta_prom", "prediccion") if mapping.get(k)]
    if result.config.get("consolidar_equivalentes") and mapping.get("similar"):
        required.append(mapping["similar"])
    required += [mapping[k] for k in ("min_pedido_proveedor", "multiplo_proveedor") if mapping.get(k)]
    missing = [str(c) for c in required if c not in columns]
    if missing:
        raise ValueError("Faltan columnas compatibles en Datos Lineal: " + ", ".join(missing[:10]))
    if RESERVED.intersection(columns):
        raise ValueError("La fuente contiene columnas reservadas de compra.")
    return pd.DataFrame(columns, index=frame.index)


def import_items(ctx, args):
    from .proposals import propose_projected_changes
    result = ctx.projected()
    source, filename = read(ctx, result)
    frame = compatible_frame(source, result)
    mapping = result.mapping
    code = mapping["codigo"]
    codes = frame[code].astype("string").str.strip()
    if codes.isna().any() or codes.eq("").any():
        raise ValueError("Hay artículos sin código en la fuente seleccionada.")
    frame[code] = codes
    if args.get("code") and not result.config.get("consolidar_equivalentes"):
        frame = frame.loc[codes == args["code"].strip()].copy()
    if frame.empty:
        raise ValueError("No se encontró el código en Datos Lineal.")
    numeric = set(result.sales_columns) | {mapping.get(role) for role in NUMERIC}
    for name in numeric.intersection(frame.columns):
        values = pd.to_numeric(frame[name], errors="coerce")
        if values.isna().any() or values.isin([float("inf"), -float("inf")]).any():
            raise ValueError(f"Revisa valores vacíos o no numéricos en {name}.")
    rows = calcular_proyectado(frame, mapping, result.config)
    if args.get("code"):
        rows = rows.loc[rows["Código"].astype("string").eq(args["code"].strip())]
    else:
        rows = rows.loc[mask_for(public_frame(rows), args["filters"])]
    if rows.empty:
        raise ValueError("Sin coincidencias tras agrupar Datos Lineal. Comprueba el código representativo.")
    if len(rows) > 5000:
        raise ValueError("Acota la incorporación a 5.000 artículos por propuesta.")
    current = result.dataframe
    if rows["Código"].astype("string").str.strip().isin(current["Código"].astype("string").str.strip()).any():
        raise ValueError("La selección incluye códigos ya presentes en Proyectado. Afina los filtros.")
    similar = mapping.get("similar")
    if result.config.get("consolidar_equivalentes") and similar:
        groups = rows[similar].astype("string").str.strip().str.casefold().dropna()
        existing = current[similar].astype("string").str.strip().str.casefold()
        if groups[groups.ne("")].isin(existing).any():
            raise ValueError("Ya existe un grupo equivalente. Recalcula desde una fuente consolidada.")
    for role, name in NUMERIC.items():
        if mapping.get(role) not in frame.columns and name in rows:
            rows = rows.assign(**{name: float("nan")})
    for name in rows.select_dtypes(include=["object", "string"]):
        if rows[name].astype("string").str.lstrip().str.startswith("=").any():
            raise ValueError("No se admiten fórmulas de hoja de cálculo en la incorporación.")
    op = {"op": "add_row", **args}
    return propose_projected_changes(ctx.owner, ctx.company, [op], result, ctx,
                                     imported=(source_ref(ctx, result), filename, rows))


def install():
    register("incorporar_datos_lineal",
             "Agrega a Proyectado desde Datos Lineal. Usa code o filters sobre artículos agrupados. "
             "quantity opcional solo para una línea. No envíes identificadores de sesión.",
             "projected", ImportItems, import_items, "WRITE", True, "arex:projected-updated")
