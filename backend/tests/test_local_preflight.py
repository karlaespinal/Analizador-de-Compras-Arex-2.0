from urllib.parse import urlsplit

import pytest

from backend.tests.local_preflight import (
    LocalPreflightError,
    browser_destination_allowed,
    browser_request_allowed,
    sanitize_destination,
    validate_local_test_targets,
)


AUTH_URL = "http://127.0.0.1:54321"
DATABASE_URL = "postgresql://runtime:secret@127.0.0.1:54322/postgres?sslmode=disable"
APP_URL = "http://127.0.0.1:18011"


def test_local_preflight_accepts_only_the_dedicated_loopback_targets():
    destinations = validate_local_test_targets(
        auth_url=AUTH_URL, database_url=DATABASE_URL, app_url=APP_URL,
    )

    assert destinations == (
        "http://127.0.0.1:54321", "postgresql://127.0.0.1:54322", "http://127.0.0.1:18011",
    )


@pytest.mark.parametrize("auth_url", [
    "https://production.supabase.co", "http://192.0.2.10:54321", "http://127.0.0.1:54322",
])
def test_local_preflight_rejects_nonlocal_or_wrong_auth_destinations(auth_url):
    with pytest.raises(LocalPreflightError):
        validate_local_test_targets(auth_url=auth_url, database_url=DATABASE_URL, app_url=APP_URL)


@pytest.mark.parametrize("database_url", [
    "postgresql://runtime:secret@db.example.test:5432/postgres",
    "postgresql://runtime:secret@127.0.0.1:5432/postgres",
    "postgresql://runtime:secret@127.0.0.1:54322/other",
    "postgresql://runtime:secret@127.0.0.1:54322/postgres?host=db.example.test",
])
def test_local_preflight_rejects_remote_or_non_dedicated_postgres(database_url):
    with pytest.raises(LocalPreflightError):
        validate_local_test_targets(auth_url=AUTH_URL, database_url=database_url, app_url=APP_URL)


def test_destination_log_never_contains_credentials_paths_or_query_values():
    sanitized = sanitize_destination("https://user:password@example.test:8443/path?token=hidden")

    assert sanitized == "https://example.test:8443"
    assert "password" not in sanitized and "hidden" not in sanitized
    assert urlsplit(sanitized).path == ""


def test_browser_policy_blocks_production_and_unexpected_network_destinations():
    allowed = lambda url: browser_destination_allowed(url, app_url=APP_URL, auth_url=AUTH_URL)

    assert allowed(APP_URL + "/config.js")
    assert allowed(AUTH_URL + "/auth/v1/token")
    assert allowed("https://esm.sh/@supabase/supabase-js@2.49.1")
    assert not allowed("https://project.supabase.co/auth/v1/token")
    assert not allowed("https://api.example.test/dashboard")
    assert not allowed("http://192.0.2.10:18011/api")
    assert not allowed("https://user:secret@esm.sh/library.js")


def test_browser_policy_never_forwards_authentication_headers_to_static_hosts():
    assert browser_request_allowed(
        "https://esm.sh/library.js", {}, app_url=APP_URL, auth_url=AUTH_URL,
    )
    assert not browser_request_allowed(
        "https://esm.sh/library.js", {"Authorization": "Bearer hidden"},
        app_url=APP_URL, auth_url=AUTH_URL,
    )
    assert not browser_request_allowed(
        "https://fonts.googleapis.com/css", {"Cookie": "session=hidden"},
        app_url=APP_URL, auth_url=AUTH_URL,
    )
    assert browser_request_allowed(
        AUTH_URL + "/auth/v1/token", {"Authorization": "Bearer local-test"},
        app_url=APP_URL, auth_url=AUTH_URL,
    )