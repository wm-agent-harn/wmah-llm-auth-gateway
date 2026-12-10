"""The console's bundled font route, and the framing refusal on the page that uses it.

The page's CSP allows nothing off-host, so the gateway serves Pretendard itself, under
`/console`. That path is inside the session cookie's path, so the browser sends the cookie
with every font request: the route must never read it, set one, or say anything in the logs.

The app here is a bare `FastAPI()` with settings and the console router -- no Redis, no vault,
no usage store. Both routes need nothing more, and a test that needs nothing more cannot be
skipped for want of a container.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import re
from importlib.resources import files

from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME, generate_session_id
from llm_auth_gateway.page import CONSOLE_FONT_PATH, CONSOLE_PAGE_HTML
from llm_auth_gateway.routers import console
from tests.security.test_console_page_presentation import assert_header_csp_is_the_meta_policy
from tests.conftest import (
    SENTINEL_CONSOLE_ORIGIN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)


# What data/fonts/PretendardStd.NOTICE.md records for the redistributed file. A different
# file behind the same immutable URL is exactly what the versioned path exists to prevent.
FONT_SHA256 = "64a2b7110454edf0e5f555785273b5817d7e3a0a107a55acf8e4150e09a31557"
FONT_LENGTH = 291_680
NOTICE_RESOURCE = "data/fonts/PretendardStd.NOTICE.md"
# Issue #78: the wheel carries the font with its licence and notice, beside the font itself.
LICENSE_RESOURCE = "data/fonts/PretendardStd.LICENSE.txt"
# The licence the NOTICE and the README name, as the LICENSE file's own heading states it.
OFL_HEADING = "SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007"

# The wire contract, written out rather than read back from the router's constants: a test
# that compared the response to the constants it was built from could not see them change.
EXPECTED_FONT_HEADERS = {
    "content-type": "font/woff2",
    "cache-control": "public, max-age=31536000, immutable",
    "x-content-type-options": "nosniff",
}
# The page's CSP header is held to the meta policy of the same response (#83): see
# assert_header_csp_is_the_meta_policy.
EXPECTED_FRAME_HEADERS = {
    "x-frame-options": "DENY",
}

PATH_VERSION = re.compile(r"/pretendard-std-(\d+\.\d+\.\d+)\.woff2$")
NOTICE_PACKAGE_VERSION = re.compile(r"\| Package \| npm `pretendard-std` \*\*(\d+\.\d+\.\d+)\*\*")


def _client() -> TestClient:
    app = FastAPI()
    # The routes under test never touch Redis or the provider; the settings only have to build.
    app.state.settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    app.include_router(console.router)
    return TestClient(app, base_url=SENTINEL_CONSOLE_ORIGIN)


def test_the_page_names_the_route_the_router_serves() -> None:
    # AC-17. One constant feeds both sides, so the @font-face URL and the route cannot drift.
    assert CONSOLE_FONT_PATH in CONSOLE_PAGE_HTML
    assert "__CONSOLE_FONT_PATH__" not in CONSOLE_PAGE_HTML
    assert CONSOLE_FONT_PATH in {route.path for route in console.router.routes}


def test_the_served_bytes_are_the_file_the_notice_describes() -> None:
    # AC-18. Read once at import, from the package, under a named resource.
    packaged = files("llm_auth_gateway").joinpath(console.CONSOLE_FONT_RESOURCE).read_bytes()

    assert console.CONSOLE_FONT_BYTES == packaged
    assert len(console.CONSOLE_FONT_BYTES) == FONT_LENGTH
    assert hashlib.sha256(console.CONSOLE_FONT_BYTES).hexdigest() == FONT_SHA256
    notice = files("llm_auth_gateway").joinpath(NOTICE_RESOURCE).read_text(encoding="utf-8")
    assert FONT_SHA256 in notice


def test_the_font_ships_with_its_licence_and_notice_as_package_resources() -> None:
    # Issue #78: the wheel holds the font, LICENSE and NOTICE. Read through importlib.resources
    # -- the way the gateway reads the font -- so a resource left out of the package fails here.
    package = files("llm_auth_gateway")
    for resource in (console.CONSOLE_FONT_RESOURCE, LICENSE_RESOURCE, NOTICE_RESOURCE):
        assert package.joinpath(resource).is_file(), f"{resource} is not a package resource"
    licence = package.joinpath(LICENSE_RESOURCE).read_text(encoding="utf-8")
    assert OFL_HEADING in licence


def test_the_font_is_served_without_origin_session_cookie_or_log(caplog) -> None:
    # AC-19. A browser fetching a font sends no Origin; the person may not be signed in yet.
    caplog.set_level(logging.DEBUG)
    with _client() as client:
        anonymous = client.get(CONSOLE_FONT_PATH)
        # The cookie a signed-in browser would attach, since the font sits under its path.
        with_cookie = client.get(
            CONSOLE_FONT_PATH,
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={generate_session_id()}"},
        )

    for response in (anonymous, with_cookie):
        assert response.status_code == 200, response.text
        assert response.content == console.CONSOLE_FONT_BYTES
        for name, value in EXPECTED_FONT_HEADERS.items():
            assert response.headers.get(name) == value, name
        assert "set-cookie" not in response.headers
    assert SESSION_COOKIE_NAME in with_cookie.request.headers.get("cookie", "")
    gateway_records = [r for r in caplog.records if r.name.startswith("llm_auth_gateway")]
    assert gateway_records == []


def test_the_console_page_refuses_to_be_framed() -> None:
    # AC-19 / AC-22 without Redis: the page route needs only settings, so the framing headers
    # are checked here too and a missing one fails even where no container can start.
    with _client() as client:
        response = client.get("/console")

    assert response.status_code == 200, response.text
    for name, value in EXPECTED_FRAME_HEADERS.items():
        assert response.headers.get(name) == value, name
    assert_header_csp_is_the_meta_policy(
        response.headers.get("content-security-policy"), response.text
    )


def test_the_font_endpoint_cannot_reach_the_request() -> None:
    # AC-20. No parameters means no Request, no cookie, no header -- the cookie that rides
    # along with every font request is out of reach by construction, not by care.
    route = next(r for r in console.router.routes if r.path == CONSOLE_FONT_PATH)

    assert route.endpoint is console.console_font
    assert console.console_font.__qualname__ == "console_font"
    assert inspect.iscoroutinefunction(console.console_font)
    assert dict(inspect.signature(console.console_font).parameters) == {}


def test_the_path_carries_the_version_the_notice_records() -> None:
    # AC-21. Upgrading the file means a new path, a new NOTICE row and a new hash together;
    # a path left behind would serve new bytes under a URL browsers cache as immutable.
    notice = files("llm_auth_gateway").joinpath(NOTICE_RESOURCE).read_text(encoding="utf-8")
    path_version = PATH_VERSION.search(CONSOLE_FONT_PATH)
    notice_version = NOTICE_PACKAGE_VERSION.search(notice)

    assert path_version is not None, CONSOLE_FONT_PATH
    assert notice_version is not None, "NOTICE has no `pretendard-std` Package row"
    assert path_version.group(1) == notice_version.group(1)
