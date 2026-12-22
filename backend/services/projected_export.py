"""Low-memory Excel export for projected purchase results."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

from backend.services.projected_sessions import format_date_columns

EXCEL_MAX_ROWS = 1_048_576
EXCEL_MAX_COLUMNS = 16_384


def _excel_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        missing = False
    if isinstance(missing, (bool, np.bool_)) and missing:
        return None
    if isinstance(value, (str, int, float, bool, date, datetime, time, Decimal)):
        return value
    return str(value)


def _literal(sheet, value):
    if isinstance(value, str) and value.startswith("="):
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell
    return value


def write_projected_xlsx(
    dataframe: pd.DataFrame,
    positions: np.ndarray,
    destination: str | Path,
    *,
    rows_per_sheet: int = EXCEL_MAX_ROWS - 1,
    columns_per_sheet: int = EXCEL_MAX_COLUMNS,
) -> None:
    """Write all selected rows, splitting across sheets at Excel's hard limits."""
    if rows_per_sheet < 1 or columns_per_sheet < 1:
        raise ValueError("Los bloques de Excel deben tener al menos una fila y columna.")

    workbook = Workbook(write_only=True)
    row_blocks = max(1, (len(positions) + rows_per_sheet - 1) // rows_per_sheet)
    column_blocks = max(1, (len(dataframe.columns) + columns_per_sheet - 1) // columns_per_sheet)

    for row_block in range(row_blocks):
        row_start = row_block * rows_per_sheet
        row_end = min(row_start + rows_per_sheet, len(positions))
        row_positions = positions[row_start:row_end]
        for column_block in range(column_blocks):
            column_start = column_block * columns_per_sheet
            column_end = min(column_start + columns_per_sheet, len(dataframe.columns))
            sheet = workbook.create_sheet(f"P{row_block + 1}-C{column_block + 1}")
            if len(dataframe.columns) == 0:
                sheet.append(["Sin columnas"])
                continue

            columns = dataframe.columns[column_start:column_end]
            sheet.append([_literal(sheet, str(column)) for column in columns])
            if len(row_positions) == 0:
                continue

            chunk = dataframe.iloc[row_positions, column_start:column_end]
            chunk = format_date_columns(chunk)
            for row in chunk.itertuples(index=False, name=None):
                sheet.append([_literal(sheet, _excel_value(value)) for value in row])

    workbook.save(str(destination))
    workbook.close()
