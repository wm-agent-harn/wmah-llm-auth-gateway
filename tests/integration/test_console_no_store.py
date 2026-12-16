"""Cache-Control on what the console answers (#83).

Every answer under /console but the page and its fonts is about one person's session and keys
-- a one-time secret among them -- so each one carries no-store: refusals included, and the
failover 503 that app.py's exception handlers render. The page does not, so the back/forward
cache can keep it (admin-ui/console-e2e/bfcache.spec.ts holds the browser side of that).

These run the whole gateway over real Redis. The header comes from middleware app.py installs,
so a bare app around the router (tests/unit/test_console_font_route.py) would not show it.

The failover case demotes that Redis with REPLICAOF, which changes the whole server, not the
keys of one test. So this module always runs on a Redis this run started itself -- never on
one LAG_TEST_REDIS_URL or LAG_REDIS_URL names, which others may share (#85 review).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest
from fastapi.routing import APIRoute
from redis import Redis

from llm_auth_gateway.page import CONSOLE_FONT_PATHS
from llm_auth_gateway.routers import console
from tests.conftest import UNUSED_REDIS_URL
from tests.integration.test_console_keys import issue, sign_in
from tests.integration.test_console_origin import without_origin
from tests.integration.test_console_session import create_account, login


# The wire contract, written out rather than read back from the router's constants.
NO_STORE = "no-store"
FONT_CACHE_CONTROL = "public, max-age=31536000, immutable"
# The page and its fonts: the only answers under /console that are not no-store.
EXEMPT_PATHS = {"/console", *CONSOLE_FONT_PATHS.values()}
# Fills a route's path parameters: a kid nobody holds, so the route refuses it.
UNKNOWN_KID = "kid0000000000001"
PATH_PARAMETER = re.compile(r"\{[^}]+\}")
WRONG_PASSWORD = "not-the-password-0"
TOO_SHORT = "short"
# A Redis URL that is not the one under test: what the guard below compares against.
SOME_OTHER_REDIS_URL = "redis://127.0.0.1:2/0"


def _cache_control(response) -> str | None:
    return response.headers.get("cache-control")


def _assert_no_store(response, what: str) -> None:
    assert _cache_control(response) == NO_STORE, (
        f"{what} answered {response.status_code} with cache-control {_cache_control(response)!r}"
    )


@pytest.fixture(scope="module")
def redis_url(redis_container_url: str) -> str:
    """Overrides the suite's redis_url for this module: the Redis this run started itself, the
    only kind _demoted may take. With no external Redis named, it is the suite's own one."""
    return redis_container_url


@contextmanager
def _demoted(redis_url: str, *, started: str) -> Iterator[None]:
    """The test Redis demoted to a replica of a master that does not exist, then promoted back.

    A real Redis refusing writes the way a failed-over master does: every write answers
    READONLY until it is the master again. Its data stays, because a replica replaces its data
    only after a sync with its master, and this master never answers. REPLICAOF changes the
    whole server, so only `started` -- the Redis this run started itself -- is taken; any other
    URL, however it names a server, is refused before anything is sent to it.
    """
    if redis_url != started:
        raise RuntimeError(
            "refusing REPLICAOF on a Redis this run did not start: others may share it"
        )
    unreachable = urlsplit(UNUSED_REDIS_URL)
    client = Redis.from_url(redis_url)
    try:
        client.execute_command("REPLICAOF", unreachable.hostname, str(unreachable.port))
        yield
    finally:
        client.execute_command("REPLICAOF", "NO", "ONE")
        client.close()


def test_every_console_route_answers_no_store_even_when_it_refuses(app_client) -> None:
    """Derived from the router, so a route added later is covered without an edit here. Each
    route is called with no session, which every one of them refuses or answers. The font route
    is called with a name that is no font's: only the fonts' own paths are exempt."""
    client, _upstream, _settings = app_client
    seen: dict[str, int] = {}
    for route in console.router.routes:
        assert isinstance(route, APIRoute), route
        if route.path in EXEMPT_PATHS:
            continue
        path = PATH_PARAMETER.sub(UNKNOWN_KID, route.path)
        for method in sorted(route.methods - {"HEAD"}):
            response = client.request(method, path, json={})
            _assert_no_store(response, f"{method} {route.path}")
            seen[f"{method} {route.path}"] = response.status_code
    # The page is the one route skipped above.
    assert len(seen) >= len(console.router.routes) - 1, seen
    assert any(status >= 400 for status in seen.values()), seen


def test_every_answer_a_signed_in_console_gets_is_no_store(app_client) -> None:
    """Success and refusal alike, one of each status the console answers with."""
    client, _upstream, _settings = app_client
    statuses: dict[int, str] = {}

    def check(response, what: str, status: int) -> None:
        assert response.status_code == status, f"{what}: {response.status_code} {response.text}"
        _assert_no_store(response, what)
        statuses[status] = what

    password = create_account(client, username="carol")
    check(login(client, "carol", WRONG_PASSWORD), "a wrong password", 401)
    check(login(client, "carol", password), "signing in", 200)
    check(client.get("/console/session"), "the session", 200)
    check(client.get("/console/keys"), "the key list", 200)
    created = issue(client, project="cache")
    check(created, "issuing", 201)
    check(issue(client, project="cache"), "issuing into a taken scope", 409)
    check(client.post(f"/console/keys/{UNKNOWN_KID}/revoke"), "revoking an unknown kid", 404)
    check(
        client.post(f"/console/keys/{created.json()['kid']}/revoke"), "revoking a key", 200
    )
    check(
        client.post("/console/keys", content="{}", headers={"Content-Type": "text/plain"}),
        "a body that is not JSON",
        415,
    )
    check(
        client.post(
            "/console/password",
            json={"current_password": password, "new_password": TOO_SHORT},
        ),
        "a new password under the policy",
        422,
    )
    with without_origin(client):
        check(client.post("/console/logout"), "a request with no Origin", 403)
    check(client.post("/console/logout"), "signing out", 204)
    check(client.get("/console/keys"), "the key list after signing out", 401)
    assert set(statuses) == {200, 201, 204, 401, 403, 404, 409, 415, 422}, statuses


def test_a_busy_console_answers_no_store(make_client, capture_upstream) -> None:
    client, _ = make_client(provider_base_url=capture_upstream.base_url, console_hash_slots=1)
    password = create_account(client)
    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True  # occupy the only slot
    try:
        response = login(client, "alice", password)
    finally:
        slots.release()
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == "console_busy"
    _assert_no_store(response, "a busy login")


def test_demoting_refuses_a_redis_this_run_did_not_start() -> None:
    """The guard, not the module's fixture, is what keeps REPLICAOF off a shared Redis should
    a later test here take the suite's redis_url again: it takes only the Redis this run
    started, and refuses anything else before connecting."""
    # Anything raised is caught, so that without the guard the connection error REPLICAOF
    # meets on this unused port is reported as the attempt it is.
    refused = _demoted(UNUSED_REDIS_URL, started=SOME_OTHER_REDIS_URL)
    with pytest.raises(Exception) as raised, refused:
        pass
    assert isinstance(raised.value, RuntimeError), f"REPLICAOF was attempted: {raised.value!r}"
    assert "this run did not start" in str(raised.value)


def test_the_failover_answer_app_py_renders_is_no_store(
    app_client, redis_url, redis_container_url
) -> None:
    """The 503 a Redis failover produces is rendered by an app-level exception handler, not by
    the route -- the case a per-route header would miss."""
    client, _upstream, _settings = app_client
    sign_in(client)
    with _demoted(redis_url, started=redis_container_url):
        response = client.post("/console/logout")
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["condition"] == "temporary"
    _assert_no_store(response, "a logout during a failover")


def test_the_page_and_its_fonts_are_not_no_store(app_client) -> None:
    """The page stays out of no-store so the back/forward cache can keep it; pagehide is what
    clears it on the way in (#81). The fonts keep their year-long immutable caching."""
    client, _upstream, _settings = app_client
    sign_in(client)
    with without_origin(client):
        page = client.get("/console")
        fonts = [client.get(path) for path in CONSOLE_FONT_PATHS.values()]
    assert page.status_code == 200, page.text
    assert NO_STORE not in (_cache_control(page) or ""), _cache_control(page)
    for font in fonts:
        assert font.status_code == 200
        assert _cache_control(font) == FONT_CACHE_CONTROL
