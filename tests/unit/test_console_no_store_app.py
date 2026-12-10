"""no-store on the console's answers, without Redis (#83).

The whole app from create_app(), never started: the routes that need Redis cannot answer, but
the Origin check (settings only) and the router's own 404 can, and the page and its font need
nothing. So the middleware that sets the header is checked here too, and a missing one fails
even where no container can start. tests/integration/test_console_no_store.py runs every
status, the failover 503 included, over real Redis.
"""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from llm_auth_gateway.app import create_app
from llm_auth_gateway.page import CONSOLE_FONT_PATH
from llm_auth_gateway.routers import console
from tests.conftest import (
    SENTINEL_CONSOLE_ORIGIN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)


NO_STORE = "no-store"
FONT_CACHE_CONTROL = "public, max-age=31536000, immutable"
UNKNOWN_CONSOLE_PATH = "/console/no-such-route"
# Fills a route's path parameters; the Origin check refuses before anything reads it.
UNKNOWN_KID = "kid0000000000001"
PATH_PARAMETER = re.compile(r"\{[^}]+\}")


def _client() -> TestClient:
    settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    app = create_app(settings)
    # Set by the lifespan, which never runs here: the Origin check reads nothing else.
    app.state.settings = settings
    return TestClient(app, base_url=SENTINEL_CONSOLE_ORIGIN)


def test_a_refusal_before_any_route_runs_is_no_store() -> None:
    """The Origin check refuses every state-changing route before it reaches Redis, so each
    POST route answers 403 here -- and carries no-store, read from the router so a route added
    later is in the list."""
    client = _client()
    posts = [
        route.path
        for route in console.router.routes
        if "POST" in getattr(route, "methods", set())
    ]
    assert posts, "the console router has no POST route"
    for path in posts:
        response = client.post(PATH_PARAMETER.sub(UNKNOWN_KID, path), json={})
        assert response.status_code == 403, f"{path}: {response.status_code}"
        assert response.headers.get("cache-control") == NO_STORE, path
    missing = client.get(UNKNOWN_CONSOLE_PATH)
    assert missing.status_code == 404
    assert missing.headers.get("cache-control") == NO_STORE


def test_the_page_and_the_font_are_left_to_be_cached() -> None:
    client = _client()
    page = client.get("/console")
    font = client.get(CONSOLE_FONT_PATH)
    assert page.status_code == 200 and font.status_code == 200
    assert NO_STORE not in page.headers.get("cache-control", "")
    assert font.headers.get("cache-control") == FONT_CACHE_CONTROL


def test_the_answers_outside_the_console_are_left_alone() -> None:
    """Scoped to /console: the admin and proxy families decide their own caching."""
    client = _client()
    assert client.get("/healthz").headers.get("cache-control") is None
