"""Google API boundary. Only fixed endpoints, read operations and bounded downloads."""
from dataclasses import dataclass
import json
import os
import re
from time import time, sleep, monotonic
from random import uniform
from contextvars import ContextVar
from urllib.parse import quote

import httpx
import pandas as pd
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from backend.services.arex_agent.storage import StorageError
from backend.services.data_preview import (
    MAX_UPLOAD_BYTES, MAX_COLUMNS, MAX_ROWS, _validate_excel_size, cargar_dataframe_temporal,
)
from core.carga import limpiar, listar_hojas

SCOPE = "https://www.googleapis.com/auth/drive.file"
SHEET = "application/vnd.google-apps.spreadsheet"
FILES = "https://www.googleapis.com/drive/v3/files/"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets/"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
CALLBACK = "/api/v1/integrations/google/callback"
ORIGINS = ("http://localhost:8010", "http://127.0.0.1:8010", "https://arexanalytics.com")
LAB_PROJECT = "461995327043"
PRODUCTION_PROJECT = "1019604073392"
MAX_VALUES = 2_000_000
deadline = ContextVar("drive_deadline", default=None)


@dataclass(frozen=True, repr=False)
class Settings:
    client: str
    secret: str
    key: str
    project: str
    origin: str
    vault: MultiFernet

    @property
    def redirect(self):
        return self.origin + CALLBACK

    @classmethod
    def load(cls):
        enabled = os.getenv("AREX_GOOGLE_CONNECTOR_ENABLED", "").strip().lower()
        pilot = os.getenv("AREX_GOOGLE_OWNER_PILOT") == "true"
        if not pilot and enabled != "true":
            return None
        client, secret, key, project, uri = (
            os.getenv("GOOGLE_" + name, "").strip() for name in
            ("CLIENT_ID", "CLIENT_SECRET", "PICKER_API_KEY", "PROJECT_NUMBER", "REDIRECT_URI")
        )
        origin = uri.removesuffix(CALLBACK)
        # The lab grant must never share its project-wide revocation with production.
        production = origin == "https://arexanalytics.com"
        # No production-wide enablement in this release. Require a separate opt-in.
        if production != pilot or (production and enabled != "false"):
            return None
        expected_project = project == (PRODUCTION_PROJECT if production else LAB_PROJECT)
        if (not secret or not key or origin not in ORIGINS or uri != origin + CALLBACK
                or not re.fullmatch(r"[1-9][0-9]{5,19}", project)
                or not expected_project
                or not re.fullmatch(project + r"-[A-Za-z0-9_-]+\.apps\.googleusercontent\.com", client)):
            return None
        try:
            keys = os.getenv("AREX_CONNECTOR_ENCRYPTION_KEYS", "").split(",")
            return cls(client, secret, key, project, origin, MultiFernet([Fernet(k.strip().encode()) for k in keys]))
        except (ValueError, TypeError):
            return None

    def seal(self, ctx, grant):
        return self.vault.encrypt(json.dumps([list(ctx), grant]).encode())

    def unseal(self, ctx, blob):
        try:
            bound, grant = json.loads(self.vault.decrypt(bytes(blob)))
            if bound == list(ctx):
                return grant
        except (InvalidToken, ValueError, TypeError):
            pass
        raise StorageError("La conexión de Drive requiere una nueva autorización.", 409)


def google(url, *, token=None, params=None, form=None, limit=1024*1024, binary=False):
    # Never replay an authorization code or revocation request.
    for attempt in range(3):
        if deadline.get() and monotonic() >= deadline.get():
            raise StorageError("La lectura de Google tardó demasiado. Reduce el rango.",504)
        try:
            return _send(url,token,params,form,limit,binary)
        except StorageError as exc:
            if form or exc.status_code not in (429,503) or attempt==2:
                raise
            sleep(0.35 * 2**attempt + uniform(0,0.15))


def _send(url, token, params, form, limit, binary):
    headers = {"Authorization": "Bearer " + token} if token else {}
    try:
        with httpx.stream("POST" if form else "GET", url, params=params, headers=headers,
                          data=form, timeout=httpx.Timeout(25, connect=5),
                          trust_env=False, follow_redirects=False) as resp:
            if resp.status_code == 429:
                raise StorageError("Google alcanzó su límite de consultas. Espera antes de actualizar.", 429)
            if resp.status_code >= 500:
                raise StorageError("Google no está disponible. Inténtalo de nuevo.", 503)
            if url == REVOKE:
                if resp.status_code == 200:
                    return {}
                if resp.status_code == 400:
                    body = next(resp.iter_bytes(chunk_size=4097), b"")
                    if len(body) <= 4096:
                        error = json.loads(body)
                        if isinstance(error, dict) and error.get("error") == "invalid_token":
                            return {}
                raise StorageError("Google no confirmó la revocación. Reintenta la desconexión.", 503)
            if not resp.is_success:
                if resp.status_code == 404:
                    raise StorageError("El archivo no existe o ya no está compartido.", 404)
                if url == TOKEN or resp.status_code == 401:
                    raise StorageError("Reconecta Google Drive desde Configuración → Integraciones.", 409)
                raise StorageError("Google denegó la lectura. Revisa los permisos, la hoja y el rango.", 403)
            raw = bytearray()
            for chunk in resp.iter_bytes(chunk_size=65536):
                if deadline.get() and monotonic() >= deadline.get():
                    raise StorageError("Se agotó el tiempo de lectura.",504)
                if len(raw) + len(chunk) > limit:
                    raise StorageError("La respuesta supera el límite de lectura. Selecciona un rango menor.", 413)
                raw.extend(chunk)
            if binary:
                return bytes(raw)
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError()
            return result
    except StorageError:
        raise
    except (httpx.HTTPError, ValueError):
        raise StorageError("No se pudo completar la consulta a Google. Inténtalo de nuevo.", 503) from None


def authorize(config, *, code=None, verifier=None, refresh=None):
    payload = dict(client_id=config.client, client_secret=config.secret)
    if code:
        payload.update(code=code, grant_type="authorization_code", redirect_uri=config.redirect, code_verifier=verifier)
    else:
        payload.update(grant_type="refresh_token", refresh_token=refresh)
    response = google(TOKEN, form=payload)
    if set(response.get("scope", "" if code else SCOPE).split()) != {SCOPE}:
        raise StorageError("Autoriza solo el acceso a los archivos elegidos de Drive.", 403)
    renewed = response.get("refresh_token") or refresh
    if not renewed or not response.get("access_token"):
        raise StorageError("Retira el acceso de AREX en tu cuenta de Google y vuelve a conectar Drive.", 409)
    return dict(refresh=renewed, access=response["access_token"],
                expires=time() + int(response.get("expires_in", 3600)) - 90)


def identity(token):
    info = google("https://www.googleapis.com/drive/v3/about", token=token,
                  params={"fields": "user(permissionId,displayName)"})
    user = info.get("user", {})
    if not user.get("permissionId"):
        raise StorageError("No se pudo verificar la cuenta de Drive.", 409)
    return user["permissionId"], str(user.get("displayName") or "")[:120]


def metadata(token, file_id):
    info = google(FILES + file_id, token=token, params={
        "fields": "name,mimeType,version,trashed,size,capabilities(canDownload)", "supportsAllDrives": "true"})
    if info.get("trashed") or not info.get("capabilities", {}).get("canDownload"):
        raise StorageError("Google no permite descargar este archivo.", 403)
    name = info.get("name", "").replace("\\", "/").split("/")[-1].strip()
    if not name or len(name) > 255 or not re.fullmatch(r"[0-9]{1,30}",str(info.get("version",""))):
        raise StorageError("Nombre o versión de Drive no válidos.", 422)
    native = info.get("mimeType") == SHEET
    if not native:
        if (info.get("mimeType", "").startswith("application/vnd.google-apps.")
                or not name.lower().endswith((".xlsx", ".xlsm", ".csv"))):
            raise StorageError("Selecciona Google Sheets, Excel o CSV.", 415)
        if int(info.get("size", 0)) > MAX_UPLOAD_BYTES:
            raise StorageError("El archivo de Drive supera los 20 MiB.", 413)
    return {"name": name, "native": native, "version": str(info["version"])}


def download(token, file_id):
    return google(FILES + file_id, token=token, params={"alt": "media", "supportsAllDrives": "true"},
                  limit=MAX_UPLOAD_BYTES, binary=True)


def grids(token, file_id):
    result = google(SHEETS + file_id, token=token,
                    params={"fields": "sheets(properties(title,sheetType,gridProperties(rowCount,columnCount)))"})
    return {p["title"]: p["gridProperties"] for item in result.get("sheets", [])
            if (p := item.get("properties", {})).get("sheetType", "GRID") == "GRID" and p.get("gridProperties")}


def inspect(token, file_id):
    meta = metadata(token, file_id)
    if meta["native"]:
        names = list(grids(token, file_id))
        if not names:
            raise StorageError("El documento no contiene hojas de datos.", 422)
    elif meta["name"].lower().endswith(".csv"):
        names = []
    else:
        raw = download(token, file_id)
        _validate_excel_size(raw)
        try:
            names = listar_hojas(raw, meta["name"])
        except Exception:
            raise StorageError("No se pudo leer el libro de Excel.", 422) from None
    return dict(meta, sheets=names)


def sheet_frame(token, file_id, sheet, selection, header):
    grid = grids(token, file_id).get(sheet)
    if not grid:
        raise StorageError("La pestaña cambió. Selecciónala de nuevo.", 409)
    start_col, first, end_col, last = 1, 1, grid["columnCount"], grid["rowCount"]
    if selection:
        bounds = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6}):([A-Z]{1,3})([1-9][0-9]{0,6})", selection)
        if not bounds:
            raise StorageError("Indica un rango rectangular, por ejemplo A1:AF20001.", 422)
        left, top, right, bottom = bounds.groups()
        start_col, first, end_col, last = column_index_from_string(left), int(top), column_index_from_string(right), int(bottom)
    first += header - 1
    width = end_col - start_col + 1
    if not (1 <= width <= MAX_COLUMNS and first < last <= grid["rowCount"] and end_col <= grid["columnCount"]):
        raise StorageError("Revisa el rango y el encabezado. Se admiten hasta 250 columnas.", 422)
    if last - first > MAX_ROWS or width * (last-first+1) > MAX_VALUES:
        raise StorageError("Selecciona hasta 250.000 filas de datos y dos millones de celdas.", 413)
    prefix = "'" + sheet.replace("'", "''") + "'!"
    rows = []
    step = min(5000, 40000 // width)
    used = 0
    for top in range(first, last+1, step):
        bottom = min(last, top+step-1)
        area = f"{prefix}{get_column_letter(start_col)}{top}:{get_column_letter(end_col)}{bottom}"
        result = google(SHEETS + file_id + "/values/" + quote(area, safe=""), token=token,
                        params={"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "FORMATTED_STRING",
                                "majorDimension": "ROWS"}, limit=4*1024*1024)
        block = result.get("values", [])
        used += len(json.dumps(block, ensure_ascii=False).encode())
        if used > MAX_UPLOAD_BYTES:
            raise StorageError("Selecciona un rango que ocupe menos de 20 MiB.", 413)
        if top == first and not block:
            raise StorageError("La fila de encabezados está vacía.", 422)
        rows.extend(block)
    if not rows or not rows[0]:
        raise StorageError("No hay encabezados en la fila seleccionada.", 422)
    names = [str(value).strip() for value in rows[0]]
    if not all(names) or len(set(s.casefold() for s in names)) != len(names):
        raise StorageError("Cada columna necesita un encabezado único y no vacío.", 422)
    if any(len(row) > len(names) for row in rows):
        raise StorageError("Hay datos fuera de las columnas con encabezado.", 422)
    records = [row + [None]*(len(names)-len(row)) for row in rows[1:] if any(v != "" and v is not None for v in row)]
    return limpiar(pd.DataFrame(records, columns=names).replace("", None))


def read_frame(token, spec, meta):
    fid = spec["file_id"]
    if meta["native"]:
        frame = sheet_frame(token, fid, spec["sheet"], spec["selection"], spec["header_row"])
    else:
        if spec["selection"]:
            raise StorageError("El rango solo está disponible para Google Sheets.", 422)
        _, _, _, frame = cargar_dataframe_temporal(meta["name"], download(token, fid),
                                                   spec["sheet"] or None, spec["header_row"])
    if not meta["native"]:
        first, last = spec.get("first_row",1), spec.get("last_row")
        if last and (last < first or last > len(frame)):
            raise StorageError("Revisa la fila final de datos.",422)
        if first > 1 or last:
            frame = frame.iloc[first-1:last].reset_index(drop=True)
    if frame.empty or len(frame) > MAX_ROWS or len(frame.columns) > MAX_COLUMNS:
        raise StorageError("Se requiere una tabla con datos, hasta 250.000 filas y 250 columnas.", 422)
    from backend.services.data_sessions import MAX_DATASET_MEMORY_BYTES
    if frame.memory_usage(deep=True).sum() > MAX_DATASET_MEMORY_BYTES:
        raise StorageError("La tabla ocupa demasiada memoria. Reduce el intervalo.",413)
    if metadata(token, fid)["version"] != meta["version"]:
        raise StorageError("El archivo cambió durante la lectura. Actualiza la vista previa.", 409)
    return frame
