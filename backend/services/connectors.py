"""Provider boundary. DataFrames leave providers through the shared AREX pipeline."""
from typing import Protocol
from backend.services import drive_google as google, drive_sources as links


class Connector(Protocol):
    name: str
    def settings(self): ...
    def connect(self, ctx, config, code, verifier): ...
    def disconnect(self, ctx, config): ...
    def status(self, ctx): ...
    def access(self, ctx, config): ...
    def sources(self, ctx): ...
    def metadata(self, token, file_id): ...
    def inspect(self, token, file_id): ...
    def read_frame(self, token, spec, meta): ...
    def refresh(self, ctx, source_id): ...


class Google:
    name = "Google Drive y Google Sheets"
    settings = staticmethod(google.Settings.load)
    disconnect = staticmethod(links.disconnect)
    access = staticmethod(links.access)
    sources = staticmethod(links.catalog)
    inspect = staticmethod(google.inspect)
    read_frame = staticmethod(google.read_frame)
    refresh = staticmethod(links.find)

    def metadata(self, token, file_id):
        return google.metadata(token, file_id)

    def status(self, ctx):
        return links.status(ctx)

    def connect(self, ctx, config, code, verifier):
        return links.connect(ctx, config, code, verifier)


REGISTRY: dict[str, Connector] = {"google": Google()}
