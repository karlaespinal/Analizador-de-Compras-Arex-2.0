"""Funciones deterministas para calendarios y ventanas temporales empresariales."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd


class TemporalConfigurationError(ValueError):
    """La configuración del calendario o ventana temporal no es válida."""


def _month_start(year: int, month: int) -> date:
    return date(year, month, 1)


def _shift_month(value: date, months: int) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    return date(month_index // 12, month_index % 12 + 1, 1)


def _shift_year(value: date, years: int) -> date:
    year = value.year + years
    return value.replace(year=year, day=min(value.day, monthrange(year, value.month)[1]))


def _shift_month_day(value: date, months: int) -> date:
    target_month = _shift_month(value, months)
    return date(target_month.year, target_month.month, min(value.day, monthrange(target_month.year, target_month.month)[1]))


def _month_end(value: date) -> date:
    return date(value.year, value.month, monthrange(value.year, value.month)[1])


def period_window(operation: str, as_of: str | date | datetime, *, fiscal_start_month: int = 1, count: int = 1) -> dict[str, str]:
    """Devuelve límites inclusivos de una ventana; no inventa fechas de la fuente."""
    try:
        anchor = pd.Timestamp(as_of).date()
    except (TypeError, ValueError) as exc:
        raise TemporalConfigurationError("La fecha de referencia no es válida.") from exc
    if not 1 <= fiscal_start_month <= 12 or not 1 <= count <= 366:
        raise TemporalConfigurationError("El mes fiscal o el tamaño de ventana está fuera de límites.")

    month_start = _month_start(anchor.year, anchor.month)
    if operation == "mtd":
        start, end = month_start, anchor
    elif operation == "qtd":
        quarter_first_month = ((anchor.month - 1) // 3) * 3 + 1
        start, end = _month_start(anchor.year, quarter_first_month), anchor
    elif operation == "fiscal_qtd":
        fiscal_year_start = _month_start(anchor.year if anchor.month >= fiscal_start_month else anchor.year - 1, fiscal_start_month)
        months_since_fiscal_start = (anchor.year - fiscal_year_start.year) * 12 + anchor.month - fiscal_year_start.month
        start, end = _shift_month(fiscal_year_start, (months_since_fiscal_start // 3) * 3), anchor
    elif operation == "ytd":
        start, end = _month_start(anchor.year, 1), anchor
    elif operation == "fiscal_ytd":
        fiscal_year_start = _month_start(anchor.year if anchor.month >= fiscal_start_month else anchor.year - 1, fiscal_start_month)
        start, end = fiscal_year_start, anchor
    elif operation == "previous_month":
        start = _shift_month(month_start, -1)
        end = month_start - timedelta(days=1)
    elif operation == "previous_quarter":
        quarter_start = _month_start(anchor.year, ((anchor.month - 1) // 3) * 3 + 1)
        start = _shift_month(quarter_start, -3)
        end = quarter_start - timedelta(days=1)
    elif operation == "same_period_last_year":
        start = end = _shift_year(anchor, -1)
    elif operation == "last_n_days":
        start, end = anchor - timedelta(days=count - 1), anchor
    elif operation == "last_n_months":
        start, end = _shift_month(month_start, -(count - 1)), anchor
    else:
        raise TemporalConfigurationError(f"Ventana temporal no implementada: {operation}.")
    return {"start": start.isoformat(), "end": end.isoformat(), "operation": operation}


def comparison_window(
    current_window: dict[str, str],
    comparison: str,
    *,
    operation: str,
    mode: str = "equivalent_to_date",
    fiscal_start_month: int = 1,
) -> dict[str, str]:
    """Construye una ventana comparativa explícita sin mezclar períodos parciales y completos."""
    if comparison not in {"previous_period", "previous_month", "previous_quarter", "same_period_last_year"}:
        raise TemporalConfigurationError("El período de comparación no está permitido.")
    if mode not in {"equivalent_to_date", "full_period"}:
        raise TemporalConfigurationError("El modo de comparación no está permitido.")
    if not 1 <= fiscal_start_month <= 12:
        raise TemporalConfigurationError("El mes fiscal debe estar entre 1 y 12.")
    try:
        current_start = date.fromisoformat(current_window["start"])
        current_end = date.fromisoformat(current_window["end"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TemporalConfigurationError("Los límites del período actual no son válidos.") from exc
    if current_end < current_start:
        raise TemporalConfigurationError("El final del período no puede preceder a su inicio.")
    if mode == "full_period" and operation in {"last_n_days", "last_n_months"}:
        raise TemporalConfigurationError("Las ventanas móviles solo admiten comparación hasta un corte equivalente.")
    if comparison == "previous_month" and operation not in {"mtd", "previous_month"}:
        raise TemporalConfigurationError("La comparación mensual requiere una ventana MTD o un mes anterior.")
    if comparison == "previous_quarter" and operation not in {"qtd", "fiscal_qtd", "previous_quarter"}:
        raise TemporalConfigurationError("La comparación trimestral requiere una ventana QTD o un trimestre anterior.")

    if comparison == "previous_period":
        duration = (current_end - current_start).days + 1
        end = current_start - timedelta(days=1)
        start = end - timedelta(days=duration - 1)
        if mode == "full_period":
            if operation == "mtd":
                previous_month = _shift_month(current_start, -1)
                start, end = previous_month, _month_end(previous_month)
            elif operation in {"qtd", "fiscal_qtd"}:
                start = _shift_month(current_start, -3)
                end = _month_end(_shift_month(start, 2))
            elif operation in {"ytd", "fiscal_ytd"}:
                start = _shift_month(current_start, -12)
                end = current_start - timedelta(days=1)
            elif operation == "previous_month":
                start = _shift_month(current_start, -1)
                end = _month_end(start)
            elif operation == "previous_quarter":
                start = _shift_month(current_start, -3)
                end = _month_end(_shift_month(start, 2))
    elif comparison == "previous_month":
        start = _shift_month(current_start, -1)
        if mode == "equivalent_to_date":
            end = _shift_month_day(current_end, -1)
        else:
            end = _month_end(start)
            start = _month_start(start.year, start.month)
    elif comparison == "previous_quarter":
        start = _shift_month(current_start, -3)
        if mode == "equivalent_to_date":
            end = _shift_month_day(current_end, -3)
        else:
            start = _month_start(start.year, start.month)
            end = _month_end(_shift_month(start, 2))
    elif mode == "equivalent_to_date":
        start, end = _shift_year(current_start, -1), _shift_year(current_end, -1)
    else:
        if operation in {"mtd", "previous_month"}:
            start = _shift_year(_month_start(current_start.year, current_start.month), -1)
            end = _month_end(start)
        elif operation in {"qtd", "fiscal_qtd", "previous_quarter"}:
            start = _shift_year(current_start, -1)
            end = _month_end(_shift_month(start, 2))
        elif operation in {"ytd", "fiscal_ytd"}:
            start = _shift_month(current_start, -12)
            end = _shift_month(current_start, 0) - timedelta(days=1)
        elif operation == "last_n_months":
            start = _shift_year(_month_start(current_start.year, current_start.month), -1)
            end = _shift_year(current_end, -1)
        else:
            start, end = _shift_year(current_start, -1), _shift_year(current_end, -1)

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "operation": comparison,
        "comparison": comparison,
        "mode": mode,
    }


def calendar_attributes(values: Any, *, fiscal_start_month: int = 1) -> pd.DataFrame:
    """Calcula niveles temporales sobre valores explícitos, sin mutar la fuente."""
    if not 1 <= fiscal_start_month <= 12:
        raise TemporalConfigurationError("El mes fiscal debe estar entre 1 y 12.")
    series = pd.to_datetime(pd.Series(values), errors="coerce")
    fiscal_year = series.dt.year - (series.dt.month < fiscal_start_month).astype("Int64")
    fiscal_month = ((series.dt.month - fiscal_start_month) % 12) + 1
    fiscal_quarter = ((fiscal_month - 1) // 3) + 1
    week = series.dt.isocalendar().week.astype("Int64")
    return pd.DataFrame({
        "year": series.dt.year.astype("Int64"),
        "quarter": series.dt.quarter.astype("Int64"),
        "month": series.dt.month.astype("Int64"),
        "week": week,
        "day": series.dt.day.astype("Int64"),
        "weekday": series.dt.dayofweek.astype("Int64"),
        "fiscal_year": fiscal_year,
        "fiscal_month": fiscal_month.astype("Int64"),
        "fiscal_quarter": fiscal_quarter.astype("Int64"),
    })