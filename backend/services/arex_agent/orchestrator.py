"""Plan secuencial acotado por turno, sin ejecución automática del SDK."""
import json
import re
from time import monotonic
from .registry import dispatch, TOOLS

_PRIVATE = re.compile(r"password|contrase[nñ]a|secret|api[_ -]?key|token|credencial|connection_string|clave de acceso", re.I)
_SECRET = re.compile(r"(?i)(?:\w+(?:\+\w+)?://\S+|(?:AIza|AQ\.|sk-)[\w-]{20,}|bearer\s+\S+|eyJ[\w-]+\.[\w.-]+|(?:password|api_key|token)\s*[:=]\s*\S+)")


def redact(value):
    return _SECRET.sub("[reservado]", value)


def safe(value):
    if isinstance(value, dict):
        return {str(k)[:150]: safe(v) for k, v in list(value.items())[:100] if not _PRIVATE.search(str(k)) and redact(str(k)) == str(k)}
    if isinstance(value, (tuple, list)):
        return [safe(v) for v in value[:40]]
    if isinstance(value, str):
        return redact(value)[:500]
    return value


def public_frame(df):
    allowed = [not _PRIVATE.search(str(c)) and redact(str(c)) == str(c) for c in df.columns]
    return df if all(allowed) else df.loc[:, allowed]


class Plan:
    def __init__(self, context):
        self.context = context
        self.steps = set()
        self.deadline = monotonic() + 120
        self.events = []
        self.pending = False

    def run(self, name, args):
        from .values import _json_safe
        key = (name, json.dumps(args, sort_keys=True))
        if key in self.steps or len(self.steps) >= 12 or monotonic() > self.deadline or self.pending:
            raise ValueError("Límite del plan alcanzado.")
        self.steps.add(key)
        if name not in TOOLS:
            return dispatch(self.context, name, args)
        if TOOLS[name].module == "business" and sum(TOOLS[t].module == "business" for t, _ in self.steps) > 5:
            raise ValueError("Límite de consultas publicadas.")
        result = _json_safe(dispatch(self.context, name, args))
        if TOOLS[name].module == "business":
            local = result.pop("local", {})
            card = safe({**result, **local})
            if len(json.dumps(card, ensure_ascii=False)) > 48000:
                raise ValueError("Acota los resultados.")
            self.events.append({"type": "ui", "ui": {"type": "business", "data": card}})
        if TOOLS[name].confirmation:
            self.pending = True
            self.events.append({"type": "action", "action": result})
            result = {k: result[k] for k in ("summary", "operations", "affected_rows", "warnings", "impact")}
        elif "ui" in result and TOOLS[name].response in {"chart", "table", "pdf", "export", "json"}:
            ui = result.pop("ui")
            if not isinstance(ui, dict) or (ui.get("type") in {"navigate", "forecast", "projection"} and TOOLS[name].kind != "NAVIGATE"):
                raise ValueError("Acción visual inválida.")
            if "rows" in ui:
                ui["rows"] = safe(ui["rows"])
            self.events.append({"type": "ui", "ui": ui})
        payload = safe(result)
        encoded = json.dumps(payload, ensure_ascii=False)
        if len(encoded) > 24000:
            return {"extracto": encoded[:23000], "truncado": True}
        return payload
