from dataclasses import dataclass, field
from copy import copy
from backend.services.data_sessions import access_data_session
from backend.services.projected_settings import _client_for_user, _data, ProjectedSettingsError


def company_role(user, company):
    if not company:
        return "personal"
    rows = _data(_client_for_user(user.get("access_token")).rpc("obtener_contexto_usuario"))
    info = rows[0] if rows else {}
    if not info.get("bloqueado"):
        for item in info.get("membresias", []):
            if item["empresa_id"] == company and item["activo"]:
                return item["rol"]["codigo"]
    raise ProjectedSettingsError("No hay membresía activa.", 403)


@dataclass
class Context:
    owner: str
    dataset_id: str | None
    company: str | None
    section: str = ""
    role: str = "personal"
    result_id: str | None = None
    result_version: int | None = None
    dataset_version: int | None = None
    integration_id: str | None = None
    connection_id: str | None = None
    conversation_id: str | None = None
    data_enabled: bool = True
    granularity: str = "Mensual"
    include_transit: bool = False
    mapping: dict = field(default_factory=dict)
    filters: dict = field(default_factory=dict)
    selected: list = field(default_factory=list)
    tab: str = ""
    projection_view: dict | None = None

    def references(self):
        """Solo criterios de esta conversación y cambios vigentes de sus objetos."""
        from .selection import selection
        from .audit import history
        refs = {}
        if not self.data_enabled:
            return refs
        for source, target in (("datos", self.dataset_id), ("proyectado", self.result_id)):
            if target and self.conversation_id:
                try:
                    refs[source] = selection(self, source)
                except ValueError:
                    pass
        versions = {self.dataset_id: self.dataset_version, self.result_id: self.result_version}
        for item in history(self.owner, self.company):
            target = item.get("target")
            if (target and target in versions and item["module"] in {"data", "projected"}
                    and item.get("after") == versions[target] and item["status"] in {"applied", "completed"}):
                refs["last_change"] = {k: item[k] for k in ("module", "operation", "operations", "rows", "after", "at") if k in item}
                break
        return refs

    @property
    def writable(self):
        return self.role in {"admin_empresa", "analista"} if self.company else self.role == "personal"

    def dataset(self):
        if not self.data_enabled or not self.dataset_id:
            raise ValueError("Selecciona una fuente activa.")
        with access_data_session(self.dataset_id, self.owner) as session:
            if session.company_id != self.company:
                raise ValueError("La fuente no pertenece al ámbito activo.")
            if self.dataset_version not in (None, session.edit_version):
                raise ValueError("La fuente cambió. Actualiza la vista.")
            if self.result_id and session.projected_id and session.projected_id != self.result_id:
                raise ValueError("La publicación corresponde a otro resultado.")
            self.dataset_version = session.edit_version
            return copy(session)

    def projected(self):
        if not self.data_enabled or (self.conversation_id and not self.result_id):
            raise ValueError("Selecciona un resultado de Proyectado.")
        from backend.services.projected_sessions import snapshot_projected
        result = snapshot_projected(self.owner, self.company, self.result_id)
        if result.company_id != self.company or self.result_version not in (None, result.edit_version):
            raise ValueError("Resultado ajeno o versión desactualizada.")
        self.result_id, self.result_version = result.result_id, result.edit_version
        return copy(result)
