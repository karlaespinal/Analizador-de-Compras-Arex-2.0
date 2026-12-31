"""Private binary objects. Only server-generated keys are accepted."""
import os
import re
import httpx
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from backend.services.arex_agent.storage import StorageError

PREFIX = "workspace/v1/"


class Objects(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def inventory(self) -> dict[str, int]: ...


def checked(key):
    if not re.fullmatch(PREFIX + r"[0-9a-f-]{36}\.(table|original)", key):
        raise StorageError("Referencia de objeto no válida.", 409)
    return key


class LocalObjects:
    def __init__(self, root):
        self.root = Path(root).resolve()
        if self.root.is_relative_to(Path(__file__).resolve().parents[2]):
            raise StorageError("Usa una carpeta privada fuera del proyecto.")
        (self.root / PREFIX).mkdir(parents=True, exist_ok=True, mode=0o700)

    def path(self, key):
        path = self.root / checked(key)
        if path.resolve() != path:
            raise StorageError("Ruta de almacenamiento no permitida.")
        return path

    def put(self, key, data):
        path = self.path(key)
        tmp = path.with_suffix(".tmp-" + uuid4().hex)
        try:
            with open(tmp, "xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def get(self, key):
        return self.path(key).read_bytes()

    def delete(self, key):
        self.path(key).unlink(missing_ok=True)

    def inventory(self):
        return {PREFIX + p.name: p.stat().st_size for p in (self.root / PREFIX).iterdir()
                if p.is_file() and not p.is_symlink()}


def configured():
    """Configuración local únicamente. No afirma que R2 acepte las credenciales."""
    if os.getenv("AREX_SPACE_STORE") == "binding":
        return bool(os.getenv("AREX_SPACE_TOKEN"))
    if os.getenv("AREX_SPACE_STORE") == "local":
        return os.getenv("AREX_ENV") in ("development", "test") and bool(os.getenv("AREX_SPACE_DIR"))
    return bool(os.getenv("AREX_SPACE_STORE") == "r2"
                and re.fullmatch("[0-9a-f]{32}", os.getenv("AREX_R2_ACCOUNT", ""))
                and re.fullmatch("[a-z0-9-]{3,63}", os.getenv("AREX_R2_BUCKET", "arex-data-storage"))
                and os.getenv("AREX_R2_ACCESS_KEY", "").strip()
                and os.getenv("AREX_R2_SECRET_KEY", "").strip())


class BoundObjects:
    """Cloudflare Containers private outbound binding. Never accept a client URL."""
    def request(self, method, key, data=None):
        try:
            response = httpx.request(method, "http://space.internal/" + checked(key),
                                     headers={"X-Arex-Storage": os.environ["AREX_SPACE_TOKEN"]},
                                     content=data, timeout=httpx.Timeout(60, connect=5),
                                     trust_env=False, follow_redirects=False)
        except httpx.HTTPError:
            raise OSError("Almacenamiento privado sin conexión.") from None
        if method == "HEAD" and response.status_code in (200, 404) and response.headers.get("x-arex-store") == "v1":
            return response.status_code == 200
        if response.status_code != {"GET": 200, "PUT": 201, "DELETE": 204}.get(method):
            raise OSError("Respuesta inválida del almacenamiento privado.")
        return response.content

    def get(self, key):
        return self.request("GET", key)

    def put(self, key, data):
        self.request("PUT", key, data)

    def delete(self, key):
        self.request("DELETE", key)
        if self.request("HEAD", key):
            raise OSError("El objeto sigue pendiente de eliminación.")

    def inventory(self):
        # Maintenance uses its own R2 client outside the web container.
        raise StorageError("El inventario requiere la conexión de mantenimiento.")


class R2Objects:
    """Arrow's S3 client with an explicit private R2 endpoint. No default AWS credentials."""
    def __init__(self):
        from pyarrow.fs import S3FileSystem
        account = os.environ["AREX_R2_ACCOUNT"]
        bucket = os.getenv("AREX_R2_BUCKET", "arex-data-storage")
        if not configured() or os.getenv("AREX_SPACE_STORE") != "r2":
            raise StorageError("Configuración R2 no válida.")
        self.prefix = bucket + "/"
        self.fs = S3FileSystem(access_key=os.environ["AREX_R2_ACCESS_KEY"],
                               secret_key=os.environ["AREX_R2_SECRET_KEY"],
                               region="auto", scheme="https", background_writes=False,
                               endpoint_override=account + ".r2.cloudflarestorage.com",
                               connect_timeout=5, request_timeout=60)

    def put(self, key, data):
        with self.fs.open_output_stream(self.prefix + checked(key), compression=None) as stream:
            stream.write(data)

    def get(self, key):
        with self.fs.open_input_file(self.prefix + checked(key)) as stream:
            return stream.read()

    def delete(self, key):
        from pyarrow.fs import FileType
        path = self.prefix + checked(key)
        if self.fs.get_file_info(path).type != FileType.NotFound:
            self.fs.delete_file(path)
        if self.fs.get_file_info(path).type != FileType.NotFound:
            raise StorageError("El objeto sigue pendiente de eliminación.")

    def inventory(self):
        from pyarrow.fs import FileSelector, FileType
        return {f.path.removeprefix(self.prefix): f.size for f in self.fs.get_file_info(
            FileSelector(self.prefix + PREFIX, recursive=True, allow_not_found=True)) if f.type == FileType.File}


def provider() -> Objects:
    mode = os.getenv("AREX_SPACE_STORE")
    try:
        if mode == "binding" and configured():
            return BoundObjects()
        if mode == "local" and os.getenv("AREX_ENV") in ("development", "test"):
            return LocalObjects(os.environ["AREX_SPACE_DIR"])
        if mode == "r2":
            return R2Objects()
    except (OSError, KeyError, ValueError):
        pass
    raise StorageError("Mi Espacio no tiene un almacenamiento privado configurado.")
