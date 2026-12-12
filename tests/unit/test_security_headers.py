"""The security-header middleware both apps share (#87), on a bare app.

What a rule does to the headers a response already carries, which responses it leaves alone,
which paths `under` takes, and the path a rule is judged on under a root_path. What each app
declares is held by that app's own tests: the console's in
tests/unit/test_console_no_store_app.py and tests/integration/test_console_no_store.py, the
admin app's in tests/integration/test_admin_app_auth.py.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from starlette._utils import get_route_path
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from llm_auth_gateway.security_headers import (
    HeaderRule,
    SecurityHeaders,
    every_path,
    route_path,
    under,
)


PRIVATE = "/private"
# A root_path as `uvicorn --root-path` would set it.
ROOT_PATH = "/lag"
FRAME_ANCESTORS_NONE = "frame-ancestors 'none'"
NO_STORE = "no-store"
# What the app answers with before the middleware: the two names the rules set, each in a case
# other than the rule's, Cache-Control twice -- between headers no rule names.
INNER_HEADERS = [
    (b"x-before", b"1"),
    (b"Cache-Control", b"public, max-age=60"),
    (b"CONTENT-SECURITY-POLICY", b"default-src *"),
    (b"cache-control", b"max-age=0"),
    (b"x-after", b"2"),
]


class _Rules(SecurityHeaders):
    rules = (
        HeaderRule("content-security-policy", FRAME_ANCESTORS_NONE, every_path),
        HeaderRule("cache-control", NO_STORE, lambda path: under(path, PRIVATE)),
    )


class _PrivateOnly(SecurityHeaders):
    rules = (HeaderRule("cache-control", NO_STORE, lambda path: under(path, PRIVATE)),)


def _inner() -> Response:
    response = PlainTextResponse("ok")
    response.raw_headers.extend(INNER_HEADERS)
    return response


async def _answer(_request: Request) -> Response:
    return _inner()


def _raw(
    middleware: type[SecurityHeaders], path: str, root_path: str = ""
) -> list[tuple[bytes, bytes]]:
    app = Starlette(
        routes=[Route("/{path:path}", _answer)],
        middleware=[Middleware(middleware)],
    )
    # Entered, so the lifespan goes through the middleware too: it is not http, and passes.
    with TestClient(app, root_path=root_path) as client:
        response = client.get(path)
    assert response.status_code == 200, response.text
    return response.headers.raw


def _without(*names: bytes) -> list[tuple[bytes, bytes]]:
    return [(name, value) for name, value in _inner().raw_headers if name.lower() not in names]


def test_a_rule_replaces_every_header_of_its_name_and_comes_last_in_rule_order() -> None:
    assert _raw(_Rules, f"{PRIVATE}/keys") == [
        *_without(b"content-security-policy", b"cache-control"),
        (b"content-security-policy", FRAME_ANCESTORS_NONE.encode()),
        (b"cache-control", NO_STORE.encode()),
    ]


def test_a_rule_leaves_the_paths_it_does_not_apply_to_as_the_app_answered() -> None:
    # Only the every-path rule applies here: both Cache-Control headers stay, where they were.
    assert _raw(_Rules, "/public") == [
        *_without(b"content-security-policy"),
        (b"content-security-policy", FRAME_ANCESTORS_NONE.encode()),
    ]
    # No rule applies at all: the response goes out untouched.
    assert _raw(_PrivateOnly, f"{PRIVATE}x") == _without()


def test_under_is_the_prefix_itself_or_a_path_below_it() -> None:
    assert under("/console", "/console")
    assert under("/console/keys", "/console")
    assert under("/console/keys/kid/revoke", "/console")
    assert not under("/consolex", "/console")
    assert not under("/consol", "/console")
    assert not under("/", "/console")
    assert not under("/admin/console", "/console")


def test_route_path_takes_the_root_path_off_at_a_segment_boundary_only() -> None:
    def scope(path: str, root_path: str | None) -> dict[str, str]:
        return {"path": path} if root_path is None else {"path": path, "root_path": root_path}

    assert route_path(scope(f"{ROOT_PATH}/x", ROOT_PATH)) == "/x"
    assert route_path(scope(f"{ROOT_PATH}/x/y", ROOT_PATH)) == "/x/y"
    assert route_path(scope(ROOT_PATH, ROOT_PATH)) == "/"
    assert route_path(scope(f"{ROOT_PATH}x", ROOT_PATH)) == f"{ROOT_PATH}x"
    assert route_path(scope("/x", ROOT_PATH)) == "/x"
    assert route_path(scope(f"{ROOT_PATH}/x", "")) == f"{ROOT_PATH}/x"
    assert route_path(scope(f"{ROOT_PATH}/x", None)) == f"{ROOT_PATH}/x"
    # As routing takes it off -- for every path but the root itself, which routing makes "".
    for path, root in ((f"{ROOT_PATH}/x", ROOT_PATH), (f"{ROOT_PATH}x", ROOT_PATH), ("/x", "")):
        assert route_path(scope(path, root)) == get_route_path(scope(path, root)), path


def test_a_rule_is_judged_on_the_path_routing_matches_under_a_root_path() -> None:
    # uvicorn puts the root_path in front of the path the browser asked for.
    assert _raw(_PrivateOnly, f"{ROOT_PATH}{PRIVATE}/keys", ROOT_PATH) == [
        *_without(b"cache-control"),
        (b"cache-control", NO_STORE.encode()),
    ]
    # Not under the root at a segment boundary: nothing comes off, and /lagx/private is not
    # under /private.
    assert _raw(_PrivateOnly, f"{ROOT_PATH}x{PRIVATE}", ROOT_PATH) == _without()
