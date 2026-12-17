"""no-store on the console's answers, without Redis (#83).

The whole app from create_app(), never started: the routes that need Redis cannot answer, but
the Origin check (settings only) and the router's own 404 can, and the page and its fonts need
nothing. So the middleware that sets the header is checked here too, and a missing one fails
even where no container can start. tests/integration/test_console_no_store.py runs every
status, the failover 503 included, over real Redis.
"""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from llm_auth_gateway.app import create_app
from llm_auth_gateway.page import CONSOLE_FONT_BASE_PATH, CONSOLE_FONT_PATHS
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
# Beside the fonts, whose own paths are the exempt ones: a name nothing serves.
UNKNOWN_FONT_PATH = f"{CONSOLE_FONT_BASE_PATH}/no-such-font.woff2"
# Fills a route's path parameters; the Origin check refuses before anything reads it.
UNKNOWN_KID = "kid0000000000001"
PATH_PARAMETER = re.compile(r"\{[^}]+\}")
# A root_path as `uvicorn --root-path` would set it (#86, PR #88 review).
ROOT_PATH = "/lag"
# A root_path that /console starts with, but not at a "/": it is not the console's prefix.
PARTIAL_SEGMENT_ROOT_PATH = "/con"


def _client(root_path: str = "") -> TestClient:
    settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    app = create_app(settings)
    # Set by the lifespan, which never runs here: the Origin check reads nothing else.
    app.state.settings = settings
    return TestClient(app, base_url=SENTINEL_CONSOLE_ORIGIN, root_path=root_path)


def _assert_refusals_are_no_store(client: TestClient, root_path: str = "") -> None:
    posts = [
        route.path
        for route in console.router.routes
        if "POST" in getattr(route, "methods", set())
    ]
    assert posts, "the console router has no POST route"
    for path in posts:
        response = client.post(root_path + PATH_PARAMETER.sub(UNKNOWN_KID, path), json={})
        assert response.status_code == 403, f"{root_path}{path}: {response.status_code}"
        assert response.headers.get("cache-control") == NO_STORE, root_path + path
    for path in (UNKNOWN_CONSOLE_PATH, UNKNOWN_FONT_PATH):
        missing = client.get(root_path + path)
        assert missing.status_code == 404
        assert missing.headers.get("cache-control") == NO_STORE


def _assert_page_and_fonts_are_cacheable(client: TestClient, root_path: str = "") -> None:
    page = client.get(f"{root_path}/console")
    assert page.status_code == 200
    assert NO_STORE not in page.headers.get("cache-control", "")
    for path in CONSOLE_FONT_PATHS.values():
        font = client.get(root_path + path)
        assert font.status_code == 200, path
        assert font.headers.get("cache-control") == FONT_CACHE_CONTROL, path


def test_a_refusal_before_any_route_runs_is_no_store() -> None:
    """The Origin check refuses every state-changing route before it reaches Redis, so each
    POST route answers 403 here -- and carries no-store, read from the router so a route added
    later is in the list."""
    _assert_refusals_are_no_store(_client())


def test_the_page_and_the_fonts_are_left_to_be_cached() -> None:
    _assert_page_and_fonts_are_cacheable(_client())


def test_a_root_path_does_not_take_no_store_off() -> None:
    """uvicorn --root-path puts the root_path in front of scope["path"] (uvicorn/protocols/
    http/h11_impl.py and httptools_impl.py), and routing takes it off again, so the console
    still answers under it. ConsoleNoStore takes it off the same way, so the same answers keep
    no-store and the page and the fonts are still left alone. Requested as uvicorn builds the
    path: the root_path, then the path the browser asked for."""
    client = _client(ROOT_PATH)
    _assert_refusals_are_no_store(client, ROOT_PATH)
    _assert_page_and_fonts_are_cacheable(client, ROOT_PATH)


def test_a_root_path_comes_off_only_at_a_path_segment() -> None:
    """Routing takes the root_path off only where it ends at a "/" (starlette._utils.
    get_route_path), so under a root_path of /con a request for /console/... is still the
    console's -- and ConsoleNoStore has to read it the same way, not as "sole/..." (#86, PR #88
    delta review). Asked unprefixed: TestClient, unlike uvicorn, does not put the root_path in
    front of the path."""
    client = _client(PARTIAL_SEGMENT_ROOT_PATH)
    _assert_refusals_are_no_store(client)
    _assert_page_and_fonts_are_cacheable(client)


def test_only_the_page_carries_framing_headers() -> None:
    """The page's CSP and X-Frame-Options are its route's own (CONSOLE_PAGE_HEADERS). The
    console's no-store middleware is the same implementation as the admin app's (#87), and that
    app refuses framing on every answer -- the console does not: a refusal, an unknown path and
    the fonts carry neither header."""
    client = _client()
    page = client.get("/console")
    assert page.status_code == 200
    assert page.headers.get("x-frame-options") == "DENY"
    assert "frame-ancestors 'none'" in page.headers.get("content-security-policy", "")
    posts = [
        route.path
        for route in console.router.routes
        if "POST" in getattr(route, "methods", set())
    ]
    others = [client.post(PATH_PARAMETER.sub(UNKNOWN_KID, path), json={}) for path in posts]
    others += [client.get(path) for path in (UNKNOWN_CONSOLE_PATH, *CONSOLE_FONT_PATHS.values())]
    for response in others:
        path = response.request.url.path
        assert "content-security-policy" not in response.headers, path
        assert "x-frame-options" not in response.headers, path


def test_the_answers_outside_the_console_are_left_alone() -> None:
    """Scoped to /console: the admin and proxy families decide their own caching."""
    client = _client()
    assert client.get("/healthz").headers.get("cache-control") is None
