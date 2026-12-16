"""Generación de reportes web con los cálculos heredados de AREX."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime

import altair as alt
import pandas as pd

from backend.schemas.reports import ExecutiveReportRequest
from backend.services.data_sessions import DataSessionError, access_data_session
from core import reporte_ejecutivo, reporte_pdf


def _safe_pdf_filename(project: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", project).encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_name).strip("_") or "presentacion"
    return f"informe_ejecutivo_arex_{stem}.pdf"


def _executive_distribution(dataframe: pd.DataFrame) -> dict | None:
    """Construye un gráfico de frecuencias solo con valores observados en la fuente."""
    for column in dataframe.columns:
        series = dataframe[column]
        if not series.notna().any():
            continue
        try:
            chart_data = series.value_counts(dropna=False).head(10).rename_axis("Valor").reset_index(name="Registros")
            chart_data["Valor"] = chart_data["Valor"].astype("string").fillna("(Sin dato)")
            chart_data["Valor"] = chart_data["Valor"].map(
                lambda value: value if len(value) <= 120 else f"{value[:117]}...",
            )
        except (TypeError, ValueError):
            continue
        chart = alt.Chart(chart_data).mark_bar().encode(
            x=alt.X("Registros:Q", title="Registros"),
            y=alt.Y("Valor:N", sort="-x", title=str(column)),
            tooltip=[alt.Tooltip("Valor:N"), alt.Tooltip("Registros:Q", format=",")],
        ).properties(
            title=f"Frecuencia de valores · {str(column)[:100]}",
            height=240,
        ).configure_view(strokeWidth=0)
        return {
            "titulo": f"Frecuencia de valores · {str(column)[:100]}",
            "subtitulo": "Diez valores más frecuentes en los registros recibidos",
            "chart": chart,
            "datos": chart_data,
            "orientacion": "landscape",
        }
    return None


def generate_executive_report(request: ExecutiveReportRequest, owner_id: str) -> tuple[bytes, str]:
    """Genera un PDF descriptivo de la carga temporal autenticada, sin depender de Streamlit."""
    with access_data_session(request.dataset_id, owner_id) as session:
        return render_report(request, session.dataframe.copy(deep=False), session.filename)


def render_report(request, dataframe, filename, *, category="Fuente analizada", description="", charts=None):
    """Genera el mismo PDF a partir de una instantánea ya autorizada."""
    if dataframe.empty:
        raise ValueError("La fuente no contiene filas para incluir en el reporte.")

    if charts is None:
        charts = [_executive_distribution(dataframe)] if request.depth == "Ejecutiva" else []
    charts = [chart for chart in charts if chart is not None]
    collector = {
        "secciones": {
            category: {
                "graficos": charts,
                "tablas": [{
                    "titulo": f"Datos recibidos · {filename}",
                    "datos": dataframe,
                    "filas_total": len(dataframe),
                }],
            },
        },
    }
    descriptions = {
        category: (
            f"Fuente: {filename}. Objetivo indicado: {request.objective}. {description} "
            "Las métricas describen los registros recibidos; no atribuyen causalidad."
        ),
    }
    template = reporte_ejecutivo.reporte_plantillas.obtener_plantilla(request.template_id)
    options = {
        "plantilla_id": request.template_id,
        "publico": template["publico"],
        "enfoque": template["enfoque"],
        "incluir_anexos": request.include_annexes,
        "capitulos_seleccionados": None,
    }
    report = reporte_ejecutivo.preparar_reporte(
        collector,
        {},
        descriptions,
        request.depth,
        options,
    )
    if not report["secciones"]:
        raise ValueError("No se encontraron datos válidos para crear el reporte.")

    interpretation = reporte_ejecutivo.interpretacion_contingencia(
        report,
        "El flujo web genera una lectura descriptiva local; Gemini no está conectado a esta exportación.",
    )
    metadata = {
        "compania": request.company,
        "proyecto": request.project,
        "objetivo": request.objective,
        "fecha_generacion": datetime.now().astimezone().strftime("%d/%m/%Y %H:%M %Z"),
        "fecha_informe": datetime.now().astimezone().strftime("%d/%m/%Y"),
        "responsable": request.responsible,
        "usuario": "Usuario AREX",
        "empresa_activa": request.company,
        "filtros": "Sin filtros adicionales",
        "fuentes": filename,
        "periodo_analizado": reporte_ejecutivo.periodo_reporte(report),
        "publico": template["publico"],
        "enfoque": template["enfoque"],
        "plantilla": template["nombre"],
        "orientacion": "auto",
        "tamano_papel": "A4",
        "incluir_indice": True,
        "incluir_numeracion": True,
        "incluir_encabezado_pie": True,
        "incluir_metodologia": True,
        "incluir_anexos": request.include_annexes,
        "incluir_fuentes_periodo": True,
    }
    images, chart_errors = reporte_pdf.renderizar_graficos(report)
    pdf = reporte_pdf.crear_pdf(report, metadata, interpretation, images, chart_errors)
    images.clear()
    return pdf, _safe_pdf_filename(request.project)


__all__ = ["DataSessionError", "generate_executive_report"]