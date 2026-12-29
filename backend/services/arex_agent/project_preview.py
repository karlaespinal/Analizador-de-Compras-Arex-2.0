"""AREX IA · planificación y herramientas locales de solo lectura para Consolidación."""
from collections import Counter
from contextlib import ExitStack
from decimal import Decimal, InvalidOperation
import re
from typing import Literal
from unicodedata import normalize

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from backend.schemas.arex import ProjectPreviewContext, SalesOptions
from backend.services.consolidation import projects
from backend.services.consolidation.analytics import engine
from backend.services.consolidation.profiling import profile_dataframe
from backend.services.consolidation.relationships import (
    RelationshipLimitError,
    detect_relationship_candidates,
    validate_key_relationship,
)
from . import semantic_discovery
from . import storage


class SourceInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str
    logical_name: str
    source_kind: str
    loaded_at: str
    rows: int
    columns: list[str]


class SalesEvidence(BaseModel):
    fact_id: str
    dimension_id: str
    fact_key: str
    dimension_key: str
    family: str
    amount: str
    currency: str
    rows: int
    matched_rows: int
    unique_keys: int
    repetitions: int
    cardinality: Literal["N:1"] = "N:1"
    filter_direction: Literal["dimension_to_fact"] = "dimension_to_fact"
    source_total: str
    total: str
    by_family: dict[str, str]


class ProjectPreview(BaseModel):
    context: ProjectPreviewContext
    sources: list[SourceInfo]
    status: Literal["ready", "clarification", "blocked"]
    intent: Literal[
        "sources", "profile", "discovery", "relationships", "quality", "consolidation",
        "sales_by_family", "sales_analysis", "model", "dashboard", "publication_request",
        "export_request", "measure_persistence",
        "analytics_query", "clarify",
    ]
    analysis: dict | None = None
    draft: dict | None = None
    semantic_query: dict | None = None
    inspection: dict | None = None
    summary: str
    plan: list[str] = Field(default_factory=list)
    evidence: SalesEvidence | None = None


class ReviewRequired(Exception):
    def __init__(self, message, *, ambiguous=False):
        super().__init__(message)
        self.status = "clarification" if ambiguous else "blocked"


def _words(value):
    text = normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not 0x300 <= ord(c) <= 0x36f)))


def _local_intent(message):
    # Las señales locales seleccionan herramientas de lectura; el resto conserva el planificador abierto.
    words = _words(message)
    words = re.sub(r"^(?:arex(?: ia)? )?(?:por favor )?", "", words)
    words = re.sub(r" por favor$", "", words)
    tokens = set(words.split())
    if not words:
        return None
    if re.fullmatch(r"(?:(?:muestra|muestrame|lista|dime|que|cuales son) )?(?:las )?"
                    r"(?:fuentes|columnas|fuentes y columnas|esquemas?)(?: del proyecto| hay| tengo)?", words):
        return "sources"
    if re.fullmatch(r"(?:(?:muestra|muestrame|analiza|calcula|resume|consolida|quiero ver|dame) )?"
                    r"(?:(?:las|mis|el total de las|el total de) )?ventas(?: netas)? por familia(?: de productos)?", words):
        return "sales_by_family"
    if re.fullmatch(r"(?:(?:prepara|genera|crea|propone|propon|arma|modela|preparar) )?"
                    r"(?:(?:un|el) )?(?:modelo|borrador)(?: de datos| de ventas| estrella)?(?: en copia)?", words):
        return "model"
    if re.fullmatch(r"(?:(?:analiza|calcula|muestrame|muestra|dame|compara) )?(?:las |los |el )?"
                    r"(?:indicadores de ventas|ventas y (?:rentabilidad|margen(?: bruto)?)|margen bruto|"
                    r"comparativo de ventas|participacion (?:de ventas )?por articulo)(?: por familia)?", words) \
            or words == "compara ventas":
        return "sales_analysis"

    relationship_terms = {"relacion", "relaciones", "relacionar", "relacionan",
                          "clave", "claves", "llave", "llaves", "join", "cardinalidad"}
    if tokens.intersection(relationship_terms):
        return "relationships"

    transformation_terms = {"limpia", "limpiar", "limpieza", "normaliza", "normalizar", "corrige",
                            "corregir", "combina", "combinar", "consolida", "consolidar", "transforma",
                            "transformar", "excluye", "elimina", "eliminar", "borra", "borrar", "depura"}
    if tokens.intersection(transformation_terms):
        return "consolidation"

    quality_terms = {"calidad", "faltante", "faltantes", "faltan", "nulo", "nulos", "duplicado",
                     "duplicados", "duplicada", "duplicadas", "perfil", "perfilar", "integridad"}
    if tokens.intersection(quality_terms):
        return "quality" if tokens.intersection({"calidad", "faltante", "faltantes", "faltan", "nulo",
                                                   "nulos", "duplicado", "duplicados", "duplicada",
                                                   "duplicadas", "integridad"}) else "profile"

    discovery_terms = {"medida", "medidas", "dimension", "dimensiones", "indicador", "indicadores",
                       "semantico", "semantica", "concepto", "conceptos"}
    possibility_terms = {"posible", "posibles", "podria", "podrian", "disponible", "disponibles",
                         "calcularse", "calcularia", "sugerir", "proponer", "candidato", "candidatos"}
    if tokens.intersection(discovery_terms) and tokens.intersection(possibility_terms):
        return "discovery"

    source_terms = {"archivo", "archivos", "fuente", "fuentes", "hoja", "hojas", "excel", "csv",
                    "columna", "columnas", "esquema", "esquemas", "campo", "campos"}
    action_terms = {"que", "cual", "cuales", "muestra", "muestrame", "lista", "dime", "explica",
                    "explicame", "contiene", "tengo", "cargado", "cargados", "disponible", "disponibles",
                    "identifica", "describe", "revisa", "cuantos", "cuantas", "registros", "filas"}
    if tokens.intersection(source_terms) and tokens.intersection(action_terms):
        return "profile" if tokens.intersection({"informacion", "contiene", "registros", "filas", "cuantos",
                                                   "cuantas", "perfil", "perfilado"}) else "sources"

    dashboard_terms = {"dashboard", "tablero"}
    dashboard_actions = {"publica", "publicar", "publicacion", "guarda", "guardar", "crea", "crear",
                         "prepara", "preparar", "actualiza", "actualizar", "modifica", "modificar",
                         "exporta", "exportar"}
    if tokens.intersection(dashboard_terms) and tokens.intersection(dashboard_actions):
        return "dashboard"
    if tokens.intersection({"publica", "publicar", "publicacion", "publicalo", "compartir", "comparte"}):
        return "publication_request"
    if tokens.intersection({"exporta", "exportar", "descarga", "descargar", "exportacion"}):
        return "export_request"
    if (tokens.intersection({"medida", "medidas", "indicador", "indicadores"})
            and tokens.intersection({"guarda", "guardar", "persiste", "persistir", "aprueba", "aprobar",
                                     "archiva", "archivar", "modifica", "modificar"})):
        return "measure_persistence"

    return None


def _intent(message):
    return _local_intent(message) or "clarify"


def local_intent(message):
    """Returns a locally supported intent, or None so open-ended analytics can use F6."""
    intent = _local_intent(message)
    return intent if intent in {
        "sources", "profile", "discovery", "relationships", "quality", "consolidation", "dashboard",
        "sales_by_family", "sales_analysis", "model", "publication_request", "export_request",
        "measure_persistence",
    } else None


def _inspection(ref, owner, company, sources, intent):
    frames = {}
    source_reports = []
    hypotheses = []
    with ExitStack() as stack:
        for index, source in enumerate(sources, start=1):
            _, frame = stack.enter_context(
                projects.access_source(ref.project_id, source.source_id, owner, company)
            )
            frames[source.source_id] = frame
            profile = profile_dataframe(frame)
            columns = [{
                key: item[key] for key in (
                    "name", "data_type", "suggested_type", "semantic_type", "non_null_count", "null_count",
                    "null_percentage", "unique_values", "cardinality", "primary_key_candidate",
                    "foreign_key_candidate",
                )
            } for item in profile["columns"]]
            source_reports.append({
                "source_id": source.source_id,
                "name": source.logical_name,
                "rows": len(frame),
                "column_count": len(frame.columns),
                "duplicate_rows": int(frame.duplicated().sum()) if len(frame) else 0,
                "columns": columns,
            })
            discovered = semantic_discovery.discover_source(frame, f"S{index}")
            if discovered["candidates"]:
                hypotheses.append({
                    "source_ref": f"S{index}",
                    "source_name": source.logical_name,
                    "candidates": discovered["candidates"],
                    "status": discovered["status"],
                })

        candidates = []
        relation_status = "not_requested"
        if intent == "relationships":
            try:
                raw_candidates = detect_relationship_candidates([{
                    "source_id": source.source_id,
                    "logical_name": source.logical_name,
                    "dataframe": frames[source.source_id],
                } for source in sources])
                relation_status = "candidates_found" if raw_candidates else "no_candidates"
                candidates = [{key: item[key] for key in (
                    "source_id", "source_table", "source_columns", "target_id", "target_table", "target_columns",
                    "cardinality", "confidence", "confidence_band", "matched_records", "unmatched_records",
                    "unique_value_coverage", "row_coverage", "risk_of_multiplication", "warnings", "status",
                    "validation_state", "candidate_discovery_sampled",
                ) if key in item} for item in raw_candidates]
            except RelationshipLimitError:
                relation_status = "limit_exceeded"

    missing_columns = sum(bool(column["null_count"]) for source in source_reports for column in source["columns"])
    missing_values = sum(column["null_count"] for source in source_reports for column in source["columns"])
    inspection = {
        "kind": intent,
        "source_count": len(source_reports),
        "sources": source_reports,
        "semantic_hypotheses": hypotheses,
        "relationships": {"status": relation_status, "candidates": candidates},
        "quality": {
            "columns_with_missing_values": missing_columns,
            "missing_values": missing_values,
            "duplicate_rows_by_source": {source["name"]: source["duplicate_rows"] for source in source_reports},
        },
        "limitations": [
            "Los conceptos son candidatos locales y requieren validación; no son equivalencias aprobadas.",
            "Las relaciones sugeridas no se crean ni se confirman automáticamente.",
            "La inspección no envió filas ni valores al proveedor generativo.",
        ],
    }
    return inspection


def _inspection_summary(inspection, intent):
    sources = inspection["sources"]
    source_summary = "; ".join(
        f"{item['name']}: {item['rows']} registros, {item['column_count']} columnas"
        for item in sources
    )
    if intent == "relationships":
        relation_status = inspection["relationships"]["status"]
        if relation_status == "candidates_found":
            count = len(inspection["relationships"]["candidates"])
            relation_summary = f"Se detectaron {count} relaciones candidatas; ninguna queda confirmada automáticamente."
        elif relation_status == "limit_exceeded":
            relation_summary = "El detector alcanzó sus límites seguros; reduce fuentes o columnas llave para volver a evaluar."
        else:
            relation_summary = "No hay candidatos con evidencia suficiente para proponer una relación segura."
        return f"Inspección local de {len(sources)} fuentes. {relation_summary} {source_summary}"
    if intent == "discovery":
        count = sum(len(item["candidates"]) for item in inspection["semantic_hypotheses"])
        return (f"Se encontraron {count} candidatos semánticos locales en {len(sources)} fuentes. "
                "Son hipótesis basadas en encabezados y perfiles, no medidas aprobadas. " + source_summary)
    if intent == "quality":
        quality = inspection["quality"]
        return (f"Perfil de calidad local: {quality['missing_values']} valores ausentes en "
                f"{quality['columns_with_missing_values']} columnas y "
                f"{sum(quality['duplicate_rows_by_source'].values())} filas duplicadas exactas. " + source_summary)
    if intent == "profile":
        return f"Perfil local de {len(sources)} fuentes y sus columnas, tipos, nulos y cardinalidad. {source_summary}"
    return f"Fuentes y estructuras disponibles: {source_summary}"


def _manifest(ref, owner, company):
    snap = projects.get_model_registry_project_snapshot(ref.project_id, owner, company)
    if snap["storage_mode"] != ref.storage_mode or snap["revision"] != ref.revision:
        raise projects.ConsolidationError("Revisión desactualizada.", 409)
    if ref.storage_mode == "persistent":
        # La copia del proceso puede sobrevivir a una actualización en otra réplica.
        with storage.transaction(owner, company) as (db, scope):
            row = db.execute(
                "select revision from arex_agent.consolidation_projects where id=%s and scope=%s and owner_id=%s",
                (ref.project_id, scope, owner),
            ).fetchone()
            if not row:
                raise projects.ConsolidationError("Proyecto no disponible.")
            if row[0] != ref.revision:
                raise projects.ConsolidationError("Revisión desactualizada.", 409)
    index = {s["source_id"]: s for s in snap["sources"]}
    if not set(ref.source_ids).issubset(index):
        raise projects.ConsolidationError("Fuente no disponible.")
    selected = [SourceInfo(**{k: index[sid][k] for k in SourceInfo.model_fields})
                for sid in ref.source_ids]
    return selected, snap["relationships"]


def _candidate(sources, aliases, label):
    candidates = [(s.source_id, col) for s in sources for col in s.columns if _words(col) in aliases]
    if len(candidates) != 1:
        raise ReviewRequired(f"Necesito una única columna de {label}. Revisa las fuentes seleccionadas y sus encabezados.",
                             ambiguous=True)
    return candidates[0]


def _mapping(sources, relationships):
    fact, amount = _candidate(sources, {"venta neta rd", "venta neta", "ventas netas", "net sales"}, "ventas netas")
    dim, family = _candidate(sources, {"familia", "family"}, "familia")
    if fact == dim:
        raise ReviewRequired("Selecciona ventas y un maestro de artículos separado.", ambiguous=True)
    sales = [s for s in sources if s.source_id == fact]
    products = [s for s in sources if s.source_id == dim]
    keys = {"articulo id", "id articulo", "product id", "productid", "sku"}
    _, left = _candidate(sales, keys, "clave de artículo en ventas")
    _, right = _candidate(products, keys, "clave de artículo en el maestro")
    _, currency = _candidate(sales, {"moneda", "currency"}, "moneda")
    _, line = _candidate(sales, {"venta id", "id venta", "linea id", "sale id"}, "identificador único de línea de venta")
    if _words(left) != _words(right):
        raise ReviewRequired("Las claves tienen significados distintos. Revisa la correspondencia de artículos.", ambiguous=True)
    pair = {fact, dim}
    links = [r for r in relationships if {r["source_id"], r["target_id"]} == pair]
    if len(links) > 1:
        raise ReviewRequired("Hay varias relaciones posibles entre las fuentes. Revisa el modelo.", ambiguous=True)
    for link in links:
        forward = link["source_id"] == fact
        if (link["status"] not in {"confirmed", "proposed"} or link.get("filter_direction") != "single"
                or link["cardinality"] != ("N:1" if forward else "1:N")
                or link["source_columns"] != [left if forward else right]
                or link["target_columns"] != [right if forward else left]):
            raise ReviewRequired("La relación del proyecto no permite esta combinación. Revisa claves, estado y dirección.")
    return fact, dim, amount, family, left, right, currency, line


def _cents(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ReviewRequired("Hay importes nulos o no numéricos.") from None
    if not number.is_finite() or abs(number) >= 10**11 or number.as_tuple().exponent < -2:
        raise ReviewRequired("Revisa importes no finitos, fuera de rango o con más de dos decimales.")
    return int(number * 100)


def _money(cents):
    return format(Decimal(int(cents)) / 100, ".2f")


def _query(fact, dim, frames, owner, company, ref):
    # Proyección efímera con nombres fijos. Nunca interpolar encabezados en expresiones.
    rel = dict(relationship_id="preview", source_id=fact, target_id=dim, source_columns=["article"],
               target_columns=["article"], cardinality="N:1", filter_direction="single", status="confirmed")
    sources = [dict(source_id=sid, logical_name=role, columns=list(frames[sid].columns), rows=len(frames[sid]))
               for sid, role in ((fact, "Ventas"), (dim, "Artículos"))]
    catalog = {
        "tables": [{"source_id": fact, "classification": "fact", "name": "Ventas", "grain": "Línea"},
                   {"source_id": dim, "classification": "dimension", "name": "Artículos", "grain": "Artículo"}],
        "dimensions": [dict(dimension_id="family", name="Familia", column="family", source_id=dim, data_type="string")],
        "measures": [dict(measure_id=mid, name=mid, expression=expr, active=True, aggregation_type="additive",
                          source_id=fact, dependencies=[], null_policy="error", currency="", unit=unit)
                     for mid, expr, unit in (("sales", "SUM(cents)", "centavos"), ("lines", "COUNT_ROWS()", "filas"))],
        "hierarchies": [], "calendar": None,
    }
    return engine.run_query(catalog=catalog, relationships=[rel], sources=sources,
                            request=dict(fact_source_id=fact, dimension_ids=["family"],
                                         measure_ids=["sales", "lines"], limit=100),
                            source_loader=frames.get, owner_id=owner, company_id=company,
                            project_id=ref.project_id, revision=ref.revision, use_cache=False)


def _sales(ref, owner, company, sources, links):
    fact, dim, amount, family, left, right, currency, line = _mapping(sources, links)
    with ExitStack() as stack:
        def read(sid):
            _, frame = stack.enter_context(projects.access_source(ref.project_id, sid, owner, company))
            if not frame.columns.is_unique or not 0 < len(frame) <= 250_000:
                raise ReviewRequired("Se requieren encabezados únicos y fuentes con filas dentro del límite de lectura.")
            return frame

        sales, master = read(fact), read(dim)
        validation = validate_key_relationship(sales, [left], master, [right], "N:1")
        if (not validation["valid"] or validation["source_nulls"] or validation["target_nulls"]
                or validation["target_duplicates"] or validation["matched_records"] != len(sales)):
            raise ReviewRequired("Se requiere N:1 con cobertura completa, sin claves nulas, huérfanas ni duplicadas en artículos.")
        ids = sales[line].astype("string").str.strip()
        if ids.isna().any() or ids.eq("").any() or not ids.is_unique:
            raise ReviewRequired("No se pudo verificar una fila por venta. Revisa los identificadores de línea.")
        currencies = sales[currency].astype("string").str.strip().str.upper()
        code = str(currencies.iloc[0])
        if (currencies.isna().any() or currencies.nunique() != 1 or not re.fullmatch("[A-Z]{3}", code)
                or (_words(amount) == "venta neta rd" and code != "DOP")):
            raise ReviewRequired("Se requiere una moneda única, explícita y compatible con el importe.")
        families = master[family]
        if not all(isinstance(x, str) and 0 < len(x.strip()) <= 100 and x == x.strip() for x in families):
            raise ReviewRequired("Hay familias inválidas o sin identificar.")
        if families.nunique() > 100:
            raise ReviewRequired("La vista asistida admite hasta cien familias. Acota las fuentes.")
        cents = [_cents(x) for x in sales[amount]]
        # Exigir correspondencia exacta además de la normalización del detector.
        lookup = dict(zip(master[right], families))
        if len(lookup) != len(master):
            raise ReviewRequired("El maestro no es único.")
        expected, counts = Counter(), Counter()
        for key, value in zip(sales[left], cents):
            if key not in lookup:
                raise ReviewRequired("Hay claves que solo coinciden tras una conversión. Revisa sus tipos.")
            expected[lookup[key]] += value
            counts[lookup[key]] += 1
        frames = {fact: pd.DataFrame({"article": sales[left], "cents": cents}),
                  dim: pd.DataFrame({"article": master[right], "family": families})}
        result = _query(fact, dim, frames, owner, company, ref)
        records = result["records"]
        total = sum(cents)
        if (result["totals"]["sales"] != total or result["totals"]["lines"] != len(sales)
                or len(records) != len(expected) or result["total_rows"] != len(records)
                or {r["Familia"]: r["sales"] for r in records} != dict(expected)
                or {r["Familia"]: r["lines"] for r in records} != dict(counts)):
            raise ReviewRequired("El cálculo no coincide con las filas e importes de origen. No se mostrarán cifras.")
        return SalesEvidence(
            fact_id=fact, dimension_id=dim, fact_key=left, dimension_key=right, family=family, amount=amount,
            currency=code, rows=len(sales), matched_rows=validation["matched_records"],
            unique_keys=validation["source_unique_values"], repetitions=validation["source_duplicates"],
            source_total=_money(total), total=_money(result["totals"]["sales"]),
            by_family={r["Familia"]: _money(r["sales"]) for r in records},
        )


def read_project(ref: ProjectPreviewContext, message: str, owner: str, company: str | None,
                 options: SalesOptions | None = None, *, checkpoint=None) -> ProjectPreview:
    """Única entrada de botón, texto y voz. No expone las herramientas de escritura del chat."""
    intent = _intent(message)
    with engine.query_slot():
        sources, links = _manifest(ref, owner, company)
        preview = ProjectPreview(context=ref, sources=sources, intent=intent, status="clarification",
                                 summary="¿Quieres ver fuentes, ventas netas por familia, indicadores de ventas o preparar un modelo?")
        if options is not None and intent != "sales_analysis":
            intent = preview.intent = "clarify"
            preview.summary = "Los filtros solo se aplican a Indicadores de ventas. Selecciona ese objetivo."
        if intent in {"sources", "profile", "discovery", "relationships", "quality"}:
            preview.plan = [
                "Leer únicamente las fuentes seleccionadas del proyecto autorizado.",
                "Calcular perfiles y candidatos localmente; no enviar filas ni valores al proveedor.",
                "Mantener las relaciones y equivalencias semánticas en estado de hipótesis.",
            ]
            try:
                preview.inspection = _inspection(ref, owner, company, sources, intent)
            except (TypeError, ValueError, KeyError, ArithmeticError):
                preview.status = "blocked"
                preview.summary = "No se pudo completar la inspección local; las fuentes no fueron modificadas."
            else:
                preview.status = "ready"
                preview.summary = _inspection_summary(preview.inspection, intent)
        if intent == "consolidation":
            preview.status = "blocked"
            preview.plan = ["No se aplicaron transformaciones ni se modificaron las fuentes originales."]
            preview.summary = (
                "AREX puede inspeccionar y perfilar estas fuentes, pero la aplicación conversacional general de "
                "transformaciones y consolidación todavía no está conectada. Puedo mostrar perfiles, calidad y "
                "candidatos de relación sin alterar los datos."
            )
        if intent == "dashboard":
            preview.status = "blocked"
            preview.plan = ["No se creó, publicó ni modificó ningún Dashboard."]
            preview.summary = (
                "No se creó, modificó ni publicó ningún Dashboard. La creación, modificación, publicación y "
                "exportación conversacional todavía no están conectadas. Puedo ejecutar una consulta semántica "
                "compatible y mostrar su resultado, pero no guardar ni publicar un Dashboard desde esta solicitud."
            )
        if intent == "publication_request":
            preview.status = "blocked"
            preview.plan = ["No se publicó ni compartió ningún resultado."]
            preview.summary = (
                "La publicación o el uso compartido desde la conversación todavía no está conectado; no se publicó "
                "ningún resultado. Puedo preparar una consulta compatible, pero su publicación requiere el flujo "
                "manual autorizado."
            )
        if intent == "export_request":
            preview.status = "blocked"
            preview.plan = ["No se generó ni descargó ningún archivo."]
            preview.summary = (
                "La exportación conversacional todavía no está conectada; no se generó ningún archivo. Ejecuta y "
                "revisa el resultado desde el motor analítico antes de utilizar las opciones de exportación disponibles."
            )
        if intent == "measure_persistence":
            preview.status = "blocked"
            preview.plan = ["No se guardó, modificó ni archivó ninguna medida."]
            preview.summary = (
                "La administración de medidas por lenguaje natural no está conectada; no se guardó ni modificó "
                "ninguna definición. Puedes proponer una medida temporal en una consulta y usar el control explícito "
                "de aprobación del catálogo cuando esté disponible para esa propuesta."
            )
        if intent == "model":
            from .working_copy import prepare

            preview.plan = ["Identificar ventas y dimensiones por claves de negocio.",
                            "Preparar copias, verificar claves completas y aplicar reglas de calidad.",
                            "Conciliar filas e importes por moneda antes de abrir el Modelador."]
            try:
                preview.draft = prepare(ref, owner, company, sources, links).plan
            except ReviewRequired as exc:
                preview.status, preview.summary = exc.status, str(exc)
            except (TypeError, ValueError, KeyError, ArithmeticError):
                preview.status = "blocked"
                preview.summary = "No se pudo validar la copia. Revisa tipos, claves, encabezados y límites."
            else:
                preview.status = "ready"
                preview.summary = "Modelo de ventas propuesto. Revisa las claves y confirma en pantalla para abrir una copia temporal."
        if intent == "sales_analysis":
            from .sales_analysis import analyze

            preview.plan = ["Comprobar grano, claves, moneda y cobertura de las ventas.",
                            "Validar el catálogo y calcular ventas, margen y participaciones.",
                            "Contrastar filas, importes y períodos con el origen antes de mostrar cifras."]
            try:
                report = analyze(ref, owner, company, sources, links, options or SalesOptions(), checkpoint)
            except ReviewRequired as exc:
                preview.status, preview.summary = exc.status, str(exc)
            except engine.AnalyticsQueryError as exc:
                if exc.status_code not in (413, 422):
                    raise
                preview.status, preview.summary = "blocked", "Revisa los límites, las rutas y el catálogo de ventas."
            except (ValueError, TypeError, ArithmeticError, KeyError):
                preview.status, preview.summary = "blocked", "No se pudieron validar los datos del informe de ventas."
            else:
                preview.status, preview.analysis = "ready", report
                total = report["total"]
                margin = total["margin_pct"]
                scope = " de la selección filtrada" if options and (options.family or options.articles) else ""
                preview.summary = (f"Ventas netas conciliadas{scope} de {total['sales']} {report['currency']} "
                                   f"en {total['lines']} líneas. {report['period']}. "
                                   + (f"Margen bruto del {margin} %." if margin is not None else "Margen no disponible."))
        if intent == "sales_by_family":
            preview.plan = ["Identificar ventas netas, moneda, línea y maestro de artículos.",
                            "Verificar todas las claves y la dirección de filtro de artículos a ventas.",
                            "Agrupar por familia y conciliar filas e importes con el origen."]
            try:
                evidence = _sales(ref, owner, company, sources, links)
            except ReviewRequired as exc:
                preview.status, preview.summary = exc.status, str(exc)
            except engine.AnalyticsQueryError as exc:
                if exc.status_code != 422:
                    raise
                preview.status, preview.summary = "blocked", "El motor no pudo validar el cálculo de ventas por familia."
            else:
                preview.status = "ready"
                preview.evidence = evidence
                preview.summary = (f"Ventas netas por familia de todo el período. Total conciliado de "
                                   f"{evidence.total} {evidence.currency} sobre {evidence.rows} filas. "
                                   "Consulta el desglose y las claves en la ficha del proyecto.")
        # No entregar siquiera una respuesta parcial si cambió la revisión durante la lectura.
        if _manifest(ref, owner, company) != (sources, links):
            raise projects.ConsolidationError("El manifiesto cambió.", 409)
        return preview


def open_draft(ref, owner, company, plan_id, authorize):
    from .working_copy import prepare

    with engine.query_slot():
        sources, links = _manifest(ref, owner, company)
        try:
            prepared = prepare(ref, owner, company, sources, links)
        except (ReviewRequired, ValueError, TypeError, KeyError, ArithmeticError) as exc:
            raise projects.ConsolidationError("El plan ya no es válido.", 409) from exc
        plan = prepared.plan
        if plan["plan_id"] != plan_id or _manifest(ref, owner, company) != (sources, links):
            raise projects.ConsolidationError("Plan obsoleto.", 409)
        authorize()
        return projects.open_working_copy(
            ref.project_id, owner, company, ref.revision, ref.storage_mode, plan_id, prepared.frames,
            plan["relationships"], plan["quality_rules"], plan["pipelines"],
        )
