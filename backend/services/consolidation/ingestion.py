"""Lectura acotada de archivos para proyectos de consolidación."""

from __future__ import annotations

import csv
import re
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

import pandas as pd

from backend.schemas.consolidation import SourceSelection
from backend.services.consolidation.projects import ConsolidationError
from core.carga import limpiar, listar_hojas

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UNCOMPRESSED_FILE_BYTES = 128 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_EXCEL_ENTRIES = 3_000
MAX_FILES_PER_REQUEST = 10
MAX_ROWS = 250_000
MAX_COLUMNS = 250
SUPPORTED_EXTENSIONS = {"xlsx", "xlsm", "csv"}


def safe_filename(filename: str) -> str:
    normalized = filename.replace("\\", "/")
    value = PurePosixPath(normalized).name.strip()[:255]
    if not value or value in {".", ".."}:
        raise ConsolidationError("El nombre de archivo no es válido.", 422)
    return value


def _validate_archive(content: bytes) -> int:
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
    except (BadZipFile, OSError, ValueError) as exc:
        raise ConsolidationError("El archivo Excel está dañado o no es válido.", 422) from exc
    if len(entries) > MAX_EXCEL_ENTRIES:
        raise ConsolidationError("El libro Excel contiene demasiados elementos.", 413)
    expanded_bytes = sum(entry.file_size for entry in entries)
    if expanded_bytes > MAX_UNCOMPRESSED_FILE_BYTES:
        raise ConsolidationError("El tamaño descomprimido del libro Excel supera el límite de 128 MiB.", 413)
    return expanded_bytes


def validate_upload(filename: str, content: bytes) -> tuple[str, str, list[str], int]:
    safe_name = safe_filename(filename)
    extension = safe_name.rsplit(".", 1)[-1].casefold() if "." in safe_name else ""
    if extension not in SUPPORTED_EXTENSIONS:
        raise ConsolidationError("Formato no compatible. Usa Excel (.xlsx, .xlsm) o CSV.", 415)
    if not content:
        raise ConsolidationError("El archivo está vacío.", 422)
    if len(content) > MAX_FILE_BYTES:
        raise ConsolidationError("Cada archivo debe ocupar como máximo 20 MiB.", 413)
    expanded_bytes = 0
    if extension in {"xlsx", "xlsm"}:
        expanded_bytes = _validate_archive(content)
        if not any(name.startswith("xl/") for name in _archive_names(content)):
            raise ConsolidationError("El archivo no contiene un libro Excel válido.", 422)
        try:
            sheets = listar_hojas(content, safe_name)
        except Exception as exc:
            raise ConsolidationError("No se pudieron leer las hojas del libro Excel.", 422) from exc
        if not sheets:
            raise ConsolidationError("El libro Excel no contiene hojas de datos.", 422)
    else:
        sheets = []
    return safe_name, extension, sheets, expanded_bytes


def _archive_names(content: bytes) -> list[str]:
    with ZipFile(BytesIO(content)) as archive:
        return archive.namelist()


def inspect_files(uploads: list[tuple[str, bytes]]) -> list[dict]:
    if not uploads:
        raise ConsolidationError("Selecciona al menos un archivo.", 422)
    if len(uploads) > MAX_FILES_PER_REQUEST:
        raise ConsolidationError(f"Se admiten hasta {MAX_FILES_PER_REQUEST} archivos por carga.", 422)
    total_bytes = sum(len(content) for _, content in uploads)
    if total_bytes > MAX_TOTAL_UPLOAD_BYTES:
        raise ConsolidationError("El conjunto de archivos supera el límite de 50 MiB.", 413)
    inspected = []
    total_expanded_bytes = 0
    for index, (filename, content) in enumerate(uploads):
        safe_name, extension, sheets, expanded_bytes = validate_upload(filename, content)
        total_expanded_bytes += expanded_bytes
        if total_expanded_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise ConsolidationError("El tamaño descomprimido combinado supera el límite de 256 MiB.", 413)
        inspected.append({
            "file_index": index,
            "filename": safe_name,
            "format": extension,
            "size_bytes": len(content),
            "sheets": sheets,
        })
    return inspected


def _detect_delimiter(content: bytes, encoding: str) -> str | None:
    sample = content[:65_536].decode(encoding, errors="replace")
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return None


def _read_csv(content: bytes, selection: SourceSelection) -> pd.DataFrame:
    delimiter = selection.delimiter or _detect_delimiter(content, selection.encoding)
    try:
        dataframe = pd.read_csv(
            BytesIO(content),
            sep=delimiter,
            engine="python",
            encoding=selection.encoding,
            header=selection.header_row - 1,
            skipfooter=selection.skip_footer,
            dtype=object,
            keep_default_na=False,
            na_values=[""],
            on_bad_lines="error",
        )
    except (UnicodeDecodeError, pd.errors.ParserError, ValueError) as exc:
        raise ConsolidationError("No se pudo leer el CSV. Comprueba delimitador, codificación y encabezado.", 422) from exc
    return limpiar(dataframe)


def _read_excel(content: bytes, sheet: str, selection: SourceSelection) -> pd.DataFrame:
    error = None
    for engine in ("calamine", "openpyxl"):
        try:
            dataframe = pd.read_excel(
                BytesIO(content),
                sheet_name=sheet,
                header=selection.header_row - 1,
                skipfooter=selection.skip_footer,
                dtype=object,
                engine=engine,
            )
            _preserve_zero_padded_cells(dataframe, content, sheet, selection)
            return limpiar(dataframe)
        except Exception as exc:
            error = exc
            if engine == "openpyxl":
                break
    raise ConsolidationError("No se pudo leer la hoja seleccionada o la fila de encabezado.", 422) from error


def _preserve_zero_padded_cells(
    dataframe: pd.DataFrame,
    content: bytes,
    sheet: str,
    selection: SourceSelection,
) -> None:
    """Preserva la presentación de celdas numéricas con formatos de ceros iniciales."""
    if dataframe.empty:
        return
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        worksheet = workbook[sheet]
        rows = worksheet.iter_rows(
            min_row=selection.header_row + 1,
            max_col=len(dataframe.columns),
        )
        for row_index, cells in enumerate(rows):
            if row_index >= len(dataframe):
                break
            for column_index, cell in enumerate(cells):
                value = cell.value
                number_format = cell.number_format
                if (
                    isinstance(value, int)
                    and not isinstance(value, bool)
                    and isinstance(number_format, str)
                    and re.fullmatch(r"0{2,}", number_format)
                ):
                    sign = "-" if value < 0 else ""
                    dataframe.iat[row_index, column_index] = sign + str(abs(value)).zfill(len(number_format))
    finally:
        workbook.close()


def parse_selected_sources(
    uploads: list[tuple[str, bytes]],
    selections: list[SourceSelection],
) -> list[tuple[str, str | None, str, pd.DataFrame]]:
    inspect_files(uploads)
    if not selections or len(selections) > 40:
        raise ConsolidationError("Selecciona al menos una hoja o archivo y no más de 40 fuentes.", 422)
    keys = [(item.file_index, item.sheet) for item in selections]
    if len(keys) != len(set(keys)):
        raise ConsolidationError("No repitas la misma hoja del archivo.", 422)
    prepared = []
    logical_names = set()
    for selection in selections:
        if selection.file_index >= len(uploads):
            raise ConsolidationError("Una selección hace referencia a un archivo inexistente.", 422)
        filename, content = uploads[selection.file_index]
        safe_name, extension, sheets, _ = validate_upload(filename, content)
        if extension == "csv":
            if selection.sheet is not None:
                raise ConsolidationError("Los archivos CSV no tienen hojas seleccionables.", 422)
            dataframe = _read_csv(content, selection)
        else:
            if selection.sheet not in sheets:
                raise ConsolidationError("La hoja seleccionada no existe en el archivo.", 422)
            dataframe = _read_excel(content, selection.sheet, selection)
        if dataframe.empty:
            raise ConsolidationError(f"La fuente {selection.logical_name} no contiene filas de datos.", 422)
        if len(dataframe) > MAX_ROWS:
            raise ConsolidationError("Una fuente supera el límite de 250.000 filas.", 413)
        if len(dataframe.columns) > MAX_COLUMNS:
            raise ConsolidationError("Una fuente supera el límite de 250 columnas.", 413)
        logical_name = selection.logical_name.strip()
        if logical_name.casefold() in logical_names:
            raise ConsolidationError("Los nombres lógicos deben ser únicos en una carga.", 422)
        logical_names.add(logical_name.casefold())
        prepared.append((safe_name, selection.sheet, logical_name, dataframe))
    return prepared