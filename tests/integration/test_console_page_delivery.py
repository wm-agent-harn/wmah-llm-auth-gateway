"""What the whole gateway sends with the console page and its fonts.

The unit tests in tests/unit/test_console_font_route.py build a bare app around the console
router. These run the real one, Redis included, so the router-level Origin check, a real
sign-in cookie and every other router mounted beside it are in the path.
"""

from __future__ import annotations

from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME
from llm_auth_gateway.page import CONSOLE_FONT_PATHS
from llm_auth_gateway.routers.console import CONSOLE_FONTS

from tests.integration.test_console_keys import sign_in
from tests.integration.test_console_origin import without_origin
from tests.security.test_console_page_presentation import assert_header_csp_is_the_meta_policy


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


def test_the_console_page_refuses_to_be_framed(app_client) -> None:
    # AC-22. A top-level navigation sends no Origin; the meta CSP cannot say frame-ancestors.
    # The header carries the page's whole policy with it (#83).
    client, _upstream, _settings = app_client

    with without_origin(client):
        response = client.get("/console")

    assert response.status_code == 200, response.text
    for name, value in EXPECTED_FRAME_HEADERS.items():
        assert response.headers.get(name) == value, name
    assert_header_csp_is_the_meta_policy(
        response.headers.get("content-security-policy"), response.text
    )


def test_the_fonts_are_served_to_a_browser_that_is_not_signed_in(app_client) -> None:
    # AC-22 / AC-19. A font request carries no Origin either.
    client, _upstream, _settings = app_client

    for name, path in CONSOLE_FONT_PATHS.items():
        with without_origin(client):
            response = client.get(path)

        assert response.status_code == 200, response.text
        assert response.content == CONSOLE_FONTS[name], path
        for header, value in EXPECTED_FONT_HEADERS.items():
            assert response.headers.get(header) == value, f"{path}: {header}"
        assert "set-cookie" not in response.headers, path


def test_the_font_route_leaves_a_signed_in_session_alone(app_client) -> None:
    # AC-22. The session cookie's path is /console, so it rides along with the font request;
    # the route answers without setting, clearing or refreshing it.
    client, _upstream, _settings = app_client
    sign_in(client)

    for name, path in CONSOLE_FONT_PATHS.items():
        with without_origin(client):
            response = client.get(path)

        assert SESSION_COOKIE_NAME in response.request.headers.get("cookie", ""), (
            "the font request went out without the session cookie, so this test proves nothing"
        )
        assert response.status_code == 200, response.text
        assert response.content == CONSOLE_FONTS[name], path
        assert "set-cookie" not in response.headers, path
    assert client.get("/console/session").status_code == 200
