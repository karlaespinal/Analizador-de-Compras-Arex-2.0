from collections import deque
from datetime import datetime, timezone
from threading import Lock
from uuid import uuid4

_history = deque(maxlen=2000)
_lock = Lock()


def record(owner, company, module, operation, status, **metadata):
    from . import storage
    from .policy import settings
    from .orchestrator import safe
    from .values import _json_safe
    event = dict(operation_id=metadata.get("proposal_id") or uuid4().hex, owner=owner, company=company,
                 module=module, operation=operation, status=status, at=datetime.now(timezone.utc).isoformat(),
                 **safe(_json_safe(metadata)))
    if storage.enabled():
        with storage.transaction(owner, company):
            if settings(owner, company).history:
                storage.append(owner, company, event)
        return
    if settings(owner, company).history:
        with _lock:
            _history.append(event)


def history(owner, company):
    from . import storage
    if storage.enabled():
        return storage.history(owner, company)
    with _lock:
        return [row for row in reversed(_history) if row["owner"] == owner and row["company"] == company][:100]
