"""Building the admin app (#64) against the real Redis the gateway tests use.

The app is reached the way nginx reaches it: HTTPS outside, and a Host header naming its
own loopback address. The cookie is `__Host-` + Secure, so the base URL is https.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.admin_app.app import CSRF_HEADER_NAME, create_app
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from tests.conftest import SENTINEL_PEPPER

ADMIN_PORT = 18006
ADMIN_BASE_URL = f"https://127.0.0.1:{ADMIN_PORT}"
# Never connected to unless a test asks for the audit database.
UNUSED_DSN = "postgresql://wm_user:unused@127.0.0.1:1/wm_db"

ALICE_PASSWORD = "alice-admin-password-for-tests"
BOB_PASSWORD = "bob-admin-password-for-tests"
# Formatted once per test process: each one is a scrypt run.
ALICE = format_operator("alice", ALICE_PASSWORD)
BOB = format_operator("bob", BOB_PASSWORD)


def admin_settings(
    *,
    redis_url: str,
    redis_key_prefix: str,
    ui_dist: Path,
    operators: str = f"{ALICE};{BOB}",
    database_url: str = UNUSED_DSN,
    **overrides: Any,
) -> AdminAppSettings:
    return AdminAppSettings(
        operators=operators,
        secret_pepper=SENTINEL_PEPPER,
        redis_url=redis_url,
        redis_key_prefix=redis_key_prefix,
        database_url=database_url,
        ui_dist=ui_dist,
        port=ADMIN_PORT,
        **overrides,
    )


@pytest.fixture
def ui_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "admin-ui-dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>LAG admin</title>")
    return dist


@pytest.fixture
def make_admin_client(redis_url: str, redis_key_prefix: str, ui_dist: Path):
    """Build an admin app on the same Redis and key prefix as `make_client`'s gateway."""
    clients: list[TestClient] = []

    def factory(*, app_wrapper=None, **overrides: Any) -> tuple[TestClient, AdminAppSettings]:
        settings = admin_settings(
            **{
                "redis_url": redis_url,
                "redis_key_prefix": redis_key_prefix,
                "ui_dist": ui_dist,
                **overrides,
            }
        )
        app = create_app(settings)
        client = TestClient(app_wrapper(app) if app_wrapper else app, base_url=ADMIN_BASE_URL)
        client.__enter__()
        clients.append(client)
        return client, settings

    yield factory

    for client in reversed(clients):
        client.__exit__(None, None, None)


@pytest.fixture
def admin_client(make_admin_client) -> TestClient:
    client, _settings = make_admin_client()
    return client


def login(client: TestClient, username: str, password: str):
    return client.post("/auth/login", json={"username": username, "password": password})


def sign_in(client: TestClient, username: str = "alice", password: str = ALICE_PASSWORD) -> str:
    """Sign in and return the session's CSRF token. The cookie stays in the client's jar."""
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


def csrf(token: str) -> dict[str, str]:
    return {CSRF_HEADER_NAME: token}
