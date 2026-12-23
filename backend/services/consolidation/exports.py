"""Excel tipado para fuentes y resultados de Consolidación."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
import pandas as pd

from .projects import ConsolidationError
from .storage import MAX_SNAPSHOT_CELLS


def _cell(sheet, value, numeric=False):
    if value is None or (pd.api.types.is_scalar(value) and pd.isna(value)):
        return None
    if isinstance(value, datetime) and (value.tzinfo is not None or value.microsecond % 1000
                                        or getattr(value, "nanosecond", 0)):
        value = value.isoformat()
    if numeric and isinstance(value, str):
        try:
            value = Decimal(value)
        except InvalidOperation:
            pass
    if isinstance(value, Decimal) and (not value.is_finite() or len(value.as_tuple().digits) > 15):
        value = str(value)
    if isinstance(value, int) and abs(value) >= 10**15:
        value = str(value)
    if isinstance(value, str):
        if len(value) > 32767 or ILLEGAL_CHARACTERS_RE.search(value):
            raise ConsolidationError("Una celda no se puede representar sin pérdida en Excel.", 422)
        # También los encabezados y los códigos que empiezan por '=' son datos.
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell
    return value


def workbook_bytes(columns, rows, row_count, *, numeric=(), totals=None):
    if row_count * len(columns) > MAX_SNAPSHOT_CELLS:
        raise ConsolidationError("La exportación supera el límite de celdas. Aplica filtros.", 413)
    book = Workbook(write_only=True)
    def write(title, names, records):
        sheet = book.create_sheet(title)
        sheet.append([_cell(sheet, str(name)) for name in names])
        for row in records:
            sheet.append([_cell(sheet, value, name in numeric) for name, value in zip(names, row, strict=True)])

    output = BytesIO()
    try:
        write("Resultados", columns, rows)
        if totals:
            write("Totales", list(totals), [list(totals.values())])
        book.save(output)
        return output.getvalue()
    finally:
        for sheet in book.worksheets:
            if not sheet.closed:
                sheet.close()
        book.close()
