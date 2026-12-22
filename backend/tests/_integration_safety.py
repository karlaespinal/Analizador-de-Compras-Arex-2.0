"""Safety checks for the opt-in PostgreSQL integration test target."""

from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import urlsplit


def is_local_postgres_dsn(database_url: str) -> bool:
    """Allow only explicit PostgreSQL URLs whose host is a loopback address."""
    try:
        parsed = urlsplit(database_url)
        host = parsed.hostname
    except ValueError:
        return False

    if parsed.scheme not in {"postgres", "postgresql"} or not host:
        return False
    if host.casefold() == "localhost":
        return True

    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False