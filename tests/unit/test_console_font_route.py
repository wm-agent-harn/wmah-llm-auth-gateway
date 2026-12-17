"""The console's bundled font route, and the framing refusal on the page that uses them.

The page's CSP allows nothing off-host, so the gateway serves IBM Plex Sans KR itself, under
`/console`. That path is inside the session cookie's path, so the browser sends the cookie
with every font request: the route must never read it, set one, or say anything in the logs.

The app here is a bare `FastAPI()` with settings and the console router -- no Redis, no vault,
no usage store. The page and the fonts need nothing more, and a test that needs nothing more cannot be
skipped for want of a container.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import re
import shutil
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME, generate_session_id
from llm_auth_gateway.page import (
    CONSOLE_FONT_BASE_PATH,
    CONSOLE_FONT_PATHS,
    CONSOLE_PAGE_HTML,
)
from llm_auth_gateway.routers import console
from tests.security.test_console_page_presentation import assert_header_csp_is_the_meta_policy
from tests.conftest import (
    SENTINEL_CONSOLE_ORIGIN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)


# What data/fonts/IBMPlexSansKR.NOTICE.md records for each redistributed file: its sha256 and
# its length. A different file behind the same immutable URL is exactly what the versioned path
# exists to prevent, and "Plex" is a Reserved Font Name, so a file that is not upstream's own
# bytes may not be shipped under these names at all.
FONT_FILES = {
    "ibm-plex-sans-kr-korean-400-normal.woff2": (
        "e314e0181981858de181984148755444b0bc032874a1096d107a777ad105de5c",
        517_652,
    ),
    "ibm-plex-sans-kr-korean-600-normal.woff2": (
        "e4a83c9c3f101504f9697239fb62b8d29155f6ea151430b32d5d77b6ad0d98ba",
        557_972,
    ),
    "ibm-plex-sans-kr-latin-400-normal.woff2": (
        "071c7c06a3fe2346fd2f4034c762cd0dc79a5021da100ef14401fc07814b279e",
        15_112,
    ),
    "ibm-plex-sans-kr-latin-600-normal.woff2": (
        "b1d9cc1fdc311431a624220aa1d3be36193a2c5165bc658d8467180d2a051455",
        16_592,
    ),
}
NOTICE_RESOURCE = "data/fonts/IBMPlexSansKR.NOTICE.md"
# Issue #78: the wheel carries the fonts with their licence and notice, beside the fonts.
LICENSE_RESOURCE = "data/fonts/IBMPlexSansKR.LICENSE.txt"
LICENSE_SHA256 = "ac79862d95040358b197a7326fb0f94cbe1104fbdd3a65c735e29a7cfd3eabcb"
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

PATH_VERSION = re.compile(r"/ibm-plex-sans-kr-(\d+\.\d+\.\d+)$")
NOTICE_PACKAGE_VERSION = re.compile(
    r"\| Package \| npm `@fontsource/ibm-plex-sans-kr` \*\*(\d+\.\d+\.\d+)\*\*"
)
# Names the gateway does not serve: one the package has and the gateway does not bundle, the
# licence and notice beside the fonts, and ways of asking for a file outside their directory.
UNSERVED_NAMES = (
    "ibm-plex-sans-kr-korean-500-normal.woff2",
    "IBMPlexSansKR.NOTICE.md",
    "..%2Fcommon_passwords.txt",
    "%2E%2E/common_passwords.txt",
    "%2Fetc%2Fpasswd",
    "",
)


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


def test_the_page_names_the_paths_the_router_serves() -> None:
    # AC-17. The @font-face URLs, the paths exempt from no-store, the fonts the router holds and
    # the files the NOTICE describes are the same four, so none can drift from the others.
    assert "__CONSOLE_FONT_BASE_PATH__" not in CONSOLE_PAGE_HTML
    named = re.findall(r'url\("([^"]+)"\)', CONSOLE_PAGE_HTML)
    expected = {f"{CONSOLE_FONT_BASE_PATH}/{name}" for name in FONT_FILES}
    assert len(named) == len(expected) and set(named) == expected
    assert console.CONSOLE_NO_STORE_EXEMPT_PATHS == {"/console", *expected}
    assert console.CONSOLE_FONTS.keys() == FONT_FILES.keys()
    assert f"{CONSOLE_FONT_BASE_PATH}/{{name}}" in {route.path for route in console.router.routes}


@pytest.mark.parametrize("name", FONT_FILES)
def test_the_served_bytes_are_the_file_the_notice_describes(name: str) -> None:
    # AC-18. Read once at import, from the package, under a named resource.
    sha256, length = FONT_FILES[name]
    body = console.CONSOLE_FONTS[name]
    package = files("llm_auth_gateway")

    assert body == package.joinpath(console.CONSOLE_FONT_RESOURCE_DIR, name).read_bytes()
    assert len(body) == length
    assert hashlib.sha256(body).hexdigest() == sha256
    # The row for this file, so a hash recorded against another file does not pass.
    notice = package.joinpath(NOTICE_RESOURCE).read_text(encoding="utf-8")
    assert f"| File | `files/{name}`, sha256 `{sha256}`, {length:,} bytes |" in notice


def test_the_fonts_ship_with_their_licence_and_notice_as_package_resources() -> None:
    # Issue #78: the wheel holds the fonts, LICENSE and NOTICE. Read through
    # importlib.resources -- the way the gateway reads the fonts -- so a resource left out of
    # the package fails here.
    package = files("llm_auth_gateway")
    fonts = [f"{console.CONSOLE_FONT_RESOURCE_DIR}/{name}" for name in FONT_FILES]
    for resource in (*fonts, LICENSE_RESOURCE, NOTICE_RESOURCE):
        assert package.joinpath(resource).is_file(), f"{resource} is not a package resource"
    licence = package.joinpath(LICENSE_RESOURCE).read_bytes()
    assert OFL_HEADING in licence.decode("utf-8")
    assert hashlib.sha256(licence).hexdigest() == LICENSE_SHA256
    assert LICENSE_SHA256 in package.joinpath(NOTICE_RESOURCE).read_text(encoding="utf-8")


def test_a_font_missing_from_the_package_stops_the_gateway_at_import(tmp_path) -> None:
    # The packaging mistake itself: a copy of the package without one font, imported by a new
    # interpreter. The gateway must not start and then answer 500 for a font.
    missing = "ibm-plex-sans-kr-latin-600-normal.woff2"
    package = Path(str(files("llm_auth_gateway")))
    shutil.copytree(
        package, tmp_path / package.name, ignore=shutil.ignore_patterns(missing, "__pycache__")
    )
    imported = subprocess.run(
        [sys.executable, "-c", "import llm_auth_gateway.routers.console"],
        env={"PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert imported.returncode != 0
    assert "FileNotFoundError" in imported.stderr and missing in imported.stderr


@pytest.mark.parametrize("font", FONT_FILES)
def test_the_font_is_served_without_origin_session_cookie_or_log(font: str, caplog) -> None:
    # AC-19. A browser fetching a font sends no Origin; the person may not be signed in yet.
    caplog.set_level(logging.DEBUG)
    path = CONSOLE_FONT_PATHS[font]
    with _client() as client:
        anonymous = client.get(path)
        # The cookie a signed-in browser would attach, since the font sits under its path.
        with_cookie = client.get(
            path,
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={generate_session_id()}"},
        )

    for response in (anonymous, with_cookie):
        assert response.status_code == 200, response.text
        assert hashlib.sha256(response.content).hexdigest() == FONT_FILES[font][0]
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
    # AC-20. The name in the path is all it takes: no Request, no cookie, no header -- the
    # cookie that rides along with every font request is out of reach by construction, not by
    # care. And the name is no way to a file: every font's bytes were read at import.
    routes = [r for r in console.router.routes if r.path.startswith("/console/fonts")]

    assert [route.endpoint for route in routes] == [console.console_font]
    assert routes[0].methods == {"GET"}
    assert console.console_font.__qualname__ == "console_font"
    assert inspect.iscoroutinefunction(console.console_font)
    parameters = inspect.signature(console.console_font, eval_str=True).parameters
    assert {name: p.annotation for name, p in parameters.items()} == {"name": str}
    source = inspect.getsource(console.console_font)
    assert not re.search(r"\b(?:files|open|Path|joinpath|read_bytes|read_text)\b", source), source


@pytest.mark.parametrize("name", UNSERVED_NAMES)
def test_any_other_font_name_is_a_404(name: str) -> None:
    with _client() as client:
        response = client.get(f"{CONSOLE_FONT_BASE_PATH}/{name}")

    assert response.status_code == 404, f"{response.request.url} -> {response.status_code}"
    assert response.headers["content-type"] == "application/json"


def test_the_path_carries_the_version_the_notice_records() -> None:
    # AC-21. Upgrading the files means a new path, a new NOTICE row and new hashes together;
    # a path left behind would serve new bytes under a URL browsers cache as immutable.
    notice = files("llm_auth_gateway").joinpath(NOTICE_RESOURCE).read_text(encoding="utf-8")
    path_version = PATH_VERSION.search(CONSOLE_FONT_BASE_PATH)
    notice_version = NOTICE_PACKAGE_VERSION.search(notice)

    assert path_version is not None, CONSOLE_FONT_BASE_PATH
    assert notice_version is not None, "NOTICE has no `@fontsource/ibm-plex-sans-kr` Package row"
    assert path_version.group(1) == notice_version.group(1)
