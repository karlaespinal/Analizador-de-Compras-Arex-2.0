"""Vista previa temporal para la primera etapa web de Datos lineal."""

from __future__ import annotations

import json
from hashlib import sha256
from io import BytesIO
from zipfile import BadZipFile, ZipFile

import pandas as pd

from core.carga import detectar_mapeo, leer_archivo, listar_hojas
from backend.schemas.data_preview import DataPreviewResponse
from backend.services.data_sessions import create_data_session

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_UNCOMPRESSED_EXCEL_BYTES = 128 * 1024 * 1024
MAX_EXCEL_ENTRIES = 3_000
MAX_ROWS = 250_000
MAX_COLUMNS = 250
PREVIEW_ROWS = 100


class DataPreviewError(ValueError):
    """Error de entrada de usuario con estado HTTP seguro."""

    def __init__(self, detail: str, status_code: int = 422) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _validate_excel_size(content: bytes) -> None:
    try:
        with ZipFile(BytesIO(content)) as workbook:
            entries = workbook.infolist()
    except (BadZipFile, OSError, ValueError) as exc:
        raise DataPreviewError("El archivo Excel está dañado o no es válido.") from exc

    if len(entries) > MAX_EXCEL_ENTRIES:
        raise DataPreviewError("El archivo Excel contiene demasiados elementos.", 413)
    if sum(entry.file_size for entry in entries) > MAX_UNCOMPRESSED_EXCEL_BYTES:
        raise DataPreviewError("El tamaño descomprimido del archivo Excel supera el límite permitido.", 413)


def cargar_dataframe_temporal(
    filename: str,
    content: bytes,
    sheet: str | None = None,
    header_row: int = 1,
) -> tuple[str, list[str], str | None, pd.DataFrame]:
    """Valida y lee temporalmente una fuente usando el cargador heredado."""
    if not content:
        raise DataPreviewError("El archivo está vacío.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise DataPreviewError("El archivo supera el límite de 20 MB.", 413)
    if not 1 <= header_row <= 50:
        raise DataPreviewError("La fila de encabezado debe estar entre 1 y 50.")

    safe_filename = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()[:255]
    extension = safe_filename.lower().rsplit(".", 1)[-1] if "." in safe_filename else ""
    if extension not in {"csv", "xlsx", "xlsm"}:
        raise DataPreviewError("Formato no compatible. Usa Excel (.xlsx, .xlsm) o CSV.", 415)

    if extension in {"xlsx", "xlsm"}:
        _validate_excel_size(content)

    try:
        sheets = listar_hojas(content, safe_filename)
        if sheet and sheet not in sheets:
            raise DataPreviewError("La hoja seleccionada no existe en el archivo.")
        if sheet and not sheets:
            raise DataPreviewError("Los archivos CSV no contienen hojas seleccionables.")
        selected_sheet = sheet or (sheets[0] if sheets else None)
        dataframe = leer_archivo(content, safe_filename, selected_sheet, header_row)
    except DataPreviewError:
        raise
    except Exception as exc:
        raise DataPreviewError("No se pudo leer el archivo. Verifica la hoja y la fila de encabezados.") from exc

    return safe_filename, sheets, selected_sheet, dataframe


def crear_vista_previa(
    filename: str,
    content: bytes,
    sheet: str | None = None,
    header_row: int = 1,
    owner_id: str | None = None,
    company_id: str | None = None,
    replace_dataset_id: str | None = None,
    import_id: str | None = None,
) -> dict:
    """Construye la vista previa antes de sustituir la fuente temporal."""
    safe_filename, sheets, selected_sheet, dataframe = cargar_dataframe_temporal(
        filename, content, sheet, header_row
    )

    if dataframe.empty:
        raise DataPreviewError("El archivo no contiene filas de datos con esa hoja y encabezado.")
    if len(dataframe) > MAX_ROWS:
        raise DataPreviewError("El archivo supera el límite de 250.000 filas para esta vista previa.", 413)
    if len(dataframe.columns) > MAX_COLUMNS:
        raise DataPreviewError("El archivo supera el límite de 250 columnas.", 413)

    preview = json.loads(
        dataframe.head(PREVIEW_ROWS).to_json(orient="records", date_format="iso", force_ascii=False)
    )
    payload = {
        "dataset_id": None,
        "filename": safe_filename,
        "rows": len(dataframe),
        "columns": [str(column) for column in dataframe.columns],
        "mapping": detectar_mapeo([str(column) for column in dataframe.columns]),
        "preview": preview,
        "sheets": sheets,
        "selected_sheet": selected_sheet,
        "header_row": header_row,
        "preview_limit": PREVIEW_ROWS,
    }
    if owner_id:
        # Validate the wire representation before committing a destructive replacement.
        DataPreviewResponse(**{**payload, "dataset_id": "pending"}).model_dump_json()
        digest = None
        if import_id:
            fingerprint = sha256(content)
            fingerprint.update(json.dumps([safe_filename, sheet, header_row, replace_dataset_id]).encode())
            digest = fingerprint.digest()
        payload["dataset_id"] = create_data_session(
            owner_id, safe_filename, dataframe, company_id, replace_dataset_id=replace_dataset_id,
            import_id=import_id, import_digest=digest, original_hash=sha256(content).digest(),
        )
    return payload
