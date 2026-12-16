from collections import deque
from datetime import datetime, timezone
from threading import Lock

_history = deque(maxlen=2000)
_lock = Lock()


def record(owner, company, module, operation, status, **metadata):
    with _lock:
        _history.append(dict(owner=owner, company=company, module=module, operation=operation,
                             status=status, at=datetime.now(timezone.utc).isoformat(), **metadata))


def history(owner, company):
    with _lock:
        return [row for row in reversed(_history) if row["owner"] == owner and row["company"] == company][:100]
