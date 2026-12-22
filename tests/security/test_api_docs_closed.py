"""Neither app serves FastAPI's API description pages: /docs, /redoc, /openapi.json.

FastAPI serves them unless it is told not to, to anyone who asks, and the description names
every route the app has -- on the gateway, /admin/* among them. Neither app publishes its
surface to callers that have not signed in, so both are built with all three turned off. The
gateway's were left on until this was pinned; the admin app's were already off, and are
pinned here with it.

Both apps come from their own create_app() and are never started: the routes that need Redis
or PostgreSQL cannot answer, but routing can, and that is where these pages would be.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.admin_app.app import create_app as create_admin_app
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from llm_auth_gateway.app import create_app
from tests.conftest import (
    ADMIN_PORT,
    SENTINEL_CONSOLE_ORIGIN,
    SENTINEL_PEPPER,
    UNUSED_DSN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)

# FastAPI's defaults (FastAPI.__init__): the description, the two pages that render it, and the
# Swagger UI's OAuth2 redirect page, which FastAPI adds beside /docs.
DOCS_PATHS = ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect")
OPERATOR = format_operator("alice", "alice-password-for-security-tests")


def _gateway() -> tuple[TestClient, str]:
    settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    # The control: a route that needs nothing, so a 404 below is routing's, not a refusal.
    return TestClient(create_app(settings), base_url=SENTINEL_CONSOLE_ORIGIN), "/healthz"


def _admin(ui_dist: Path) -> tuple[TestClient, str]:
    (ui_dist / "index.html").write_text("<!doctype html><title>LAG admin</title>")
    settings = AdminAppSettings(
        operators=OPERATOR,
        secret_pepper=SENTINEL_PEPPER,
        redis_url=UNUSED_REDIS_URL,
        database_url=UNUSED_DSN,
        ui_dist=ui_dist,
        port=ADMIN_PORT,
    )
    # Its own loopback address as Host, or the allowlist answers 400 before routing. The
    # control is the UI's index page, which is served from the same mount a 404 comes from.
    return TestClient(create_admin_app(settings), base_url=f"https://127.0.0.1:{ADMIN_PORT}"), "/"


@pytest.mark.parametrize("app", ["gateway", "admin"])
def test_neither_app_serves_its_api_description_or_the_pages_that_render_it(
    app: str, tmp_path: Path
) -> None:
    client, control = _gateway() if app == "gateway" else _admin(tmp_path)

    assert client.get(control).status_code == 200
    answers = {path: client.get(path).status_code for path in DOCS_PATHS}

    assert answers == dict.fromkeys(DOCS_PATHS, 404)
