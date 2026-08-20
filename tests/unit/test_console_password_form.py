from __future__ import annotations

import re

import pytest
from pydantic import ValidationError

from llm_auth_gateway.page import CONSOLE_PAGE_HTML
from llm_auth_gateway.schemas import (
    CONSOLE_PASSWORD_MAX_LENGTH,
    CONSOLE_PASSWORD_MIN_LENGTH,
    ConsolePasswordChangeRequest,
)


# Everything before <script> is markup the browser has before a single line of JS runs. The
# accessibility assertions below search only this slice on purpose: a role attached later by
# script is not the same guarantee, and #36 audits the page as delivered.
STATIC_MARKUP = CONSOLE_PAGE_HTML.split("<script>", 1)[0]

PASSWORD_FIELDS = ("current-password", "new-password", "new-password-confirm")


def _open_tag(markup: str, element: str, element_id: str) -> str:
    """The opening tag carrying this id, so an attribute is asserted *on that element*.

    Substring checks against the whole page pass as soon as the attribute exists anywhere —
    the login form already carries autocomplete="current-password", which would satisfy a
    naive assertion about the change-password form without that form having it at all.
    """
    match = re.search(
        rf"<{element}\b[^>]*\bid=\"{re.escape(element_id)}\"[^>]*>", markup
    )
    assert match is not None, f"no <{element} id={element_id}> in the console page"
    return match.group(0)


def test_the_page_calls_the_password_endpoint() -> None:
    # The whole point of the issue: the endpoint existed and nothing on the page reached it.
    assert '"/console/password"' in CONSOLE_PAGE_HTML


@pytest.mark.parametrize("field_id", PASSWORD_FIELDS)
def test_every_password_field_has_its_own_label(field_id: str) -> None:
    assert f'<label for="{field_id}">' in STATIC_MARKUP
    _open_tag(STATIC_MARKUP, "input", field_id)


@pytest.mark.parametrize("field_id", PASSWORD_FIELDS)
def test_every_password_field_is_masked(field_id: str) -> None:
    assert 'type="password"' in _open_tag(STATIC_MARKUP, "input", field_id)


def test_the_autocomplete_tokens_match_what_each_field_is_for() -> None:
    # A password manager offers to save the new credential only when the new fields are
    # tagged new-password; tagging all three current-password makes it offer the old one.
    assert 'autocomplete="current-password"' in _open_tag(
        STATIC_MARKUP, "input", "current-password"
    )
    for field_id in ("new-password", "new-password-confirm"):
        assert 'autocomplete="new-password"' in _open_tag(STATIC_MARKUP, "input", field_id)


def test_the_error_and_status_regions_are_declared_in_the_markup() -> None:
    assert 'role="alert"' in _open_tag(STATIC_MARKUP, "p", "password-error")
    assert 'role="status"' in _open_tag(STATIC_MARKUP, "p", "page-status")
    # A live region announces an update only if it was already in the accessibility tree, so
    # the script must not be the thing that creates the role.
    assert 'setAttribute("role"' not in CONSOLE_PAGE_HTML


def test_the_page_renders_the_policy_the_server_actually_enforces() -> None:
    with pytest.raises(ValidationError):
        ConsolePasswordChangeRequest(
            current_password="x", new_password="x" * (CONSOLE_PASSWORD_MIN_LENGTH - 1)
        )
    ConsolePasswordChangeRequest(
        current_password="x", new_password="x" * CONSOLE_PASSWORD_MIN_LENGTH
    )

    tag = _open_tag(STATIC_MARKUP, "input", "new-password")
    assert f'minlength="{CONSOLE_PASSWORD_MIN_LENGTH}"' in tag
    assert f'maxlength="{CONSOLE_PASSWORD_MAX_LENGTH}"' in tag
    assert f"at least {CONSOLE_PASSWORD_MIN_LENGTH} characters" in STATIC_MARKUP
    # Every placeholder has to be substituted, or the screen shows the token to the user.
    assert "__PASSWORD_" not in CONSOLE_PAGE_HTML


def test_a_successful_change_sends_the_user_back_to_sign_in() -> None:
    # set_password re-mints auth_epoch, so leaving the signed-in view up would show a screen
    # whose every subsequent request 401s.
    change_handler = CONSOLE_PAGE_HTML.split('"/console/password"', 1)[1]
    success_branch = change_handler.split("response.status === 204", 1)[1].split(
        "response.status === 422", 1
    )[0]

    assert "returnToSignIn(" in success_branch
    assert "signed out" in success_branch
    assert "sign in again" in success_branch.lower()


def test_the_two_meanings_of_401_are_told_apart() -> None:
    # A wrong current password keeps the user on the form; a dead session must not.
    assert '"invalid_credentials"' in CONSOLE_PAGE_HTML
    assert '"unauthenticated"' in CONSOLE_PAGE_HTML
    assert "Current password is not correct." in CONSOLE_PAGE_HTML


def test_the_two_meanings_of_422_are_told_apart() -> None:
    """The length policy and the common-password list share status 422 (#39).

    Branching on the status alone would tell someone to lengthen a password that was
    refused for being well known — advice that cannot work, since the refusal had nothing
    to do with its length.
    """
    assert '"password_too_common"' in CONSOLE_PAGE_HTML
    assert '"invalid_request"' in CONSOLE_PAGE_HTML

    length_message = (
        f"New password must be between {CONSOLE_PASSWORD_MIN_LENGTH} and "
        f"{CONSOLE_PASSWORD_MAX_LENGTH} characters."
    )
    common_message = "That password is too widely known to use. Pick a less common one."
    assert length_message in CONSOLE_PAGE_HTML
    assert common_message in CONSOLE_PAGE_HTML
    assert length_message != common_message


def test_an_unreadable_error_body_claims_no_reason() -> None:
    # errorCode resolves to null rather than throwing, so a proxy error page produces the
    # generic message instead of an unhandled rejection or a reason the page cannot know.
    parts = CONSOLE_PAGE_HTML.split("function errorCode(response) {", 1)
    assert len(parts) == 2, "the shared error-code reader is gone"
    reader = parts[1].split("\n  }", 1)[0]

    assert "function () { return null; }" in reader
    assert "Could not change the password." in CONSOLE_PAGE_HTML


def test_the_page_never_writes_a_password_to_the_console_log() -> None:
    assert "console.log" not in CONSOLE_PAGE_HTML
    assert "console.error" not in CONSOLE_PAGE_HTML
