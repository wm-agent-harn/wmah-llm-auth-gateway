from __future__ import annotations

import logging

from fastapi.testclient import TestClient
from redis import Redis

from llm_auth_gateway.console_accounts import hash_password

from llm_auth_gateway.passwords import is_common_password

from tests.integration.test_console_session import create_account, login


# Twelve characters, so the length rule lets it through, and on the bundled list, so the
# common-password check is the only thing that can refuse it. Asserted below rather than
# assumed: a list edit that dropped this entry would otherwise turn every test in this file
# into a test of nothing.
COMMON_NEW_PASSWORD = "qwerty123456"
STRONG_NEW_PASSWORD = "opossum-brigade-velvet-41"


def _change_password(client: TestClient, current: str, new: str):
    return client.post(
        "/console/password",
        json={"current_password": current, "new_password": new},
    )


def test_the_fixtures_are_what_this_file_claims_they_are() -> None:
    assert len(COMMON_NEW_PASSWORD) >= 12
    assert is_common_password(COMMON_NEW_PASSWORD) is True
    assert is_common_password(STRONG_NEW_PASSWORD) is False


def test_a_common_new_password_is_refused_with_a_reason(app_client) -> None:
    client, _upstream, _settings = app_client
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    response = _change_password(client, temporary, COMMON_NEW_PASSWORD)

    assert response.status_code == 422, response.text
    # The caller learns why they were refused and nothing else. No list name, no rank, no
    # count, and no indication of which of the three checks fired.
    assert response.json()["detail"] == {"error": "password_too_common"}


def test_a_refusal_leaves_the_account_exactly_as_it_was(app_client) -> None:
    """A rejected change must be a no-op, not a partial one.

    set_password re-mints auth_epoch, so a change that got as far as writing would silently
    log the user out. The session surviving is the evidence that nothing was written.
    """
    client, _upstream, _settings = app_client
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    assert _change_password(client, temporary, COMMON_NEW_PASSWORD).status_code == 422

    assert client.get("/console/session").status_code == 200
    assert _change_password(client, temporary, STRONG_NEW_PASSWORD).status_code == 204
    assert login(client, "alice", STRONG_NEW_PASSWORD).status_code == 200


def test_a_refusal_costs_no_hash_slot(make_client, capture_upstream) -> None:
    """The budget property from issue #39, driven rather than reasoned about.

    Every scrypt call on the console — including the two this endpoint would otherwise make —
    runs under a shared HashSlots budget that also bounds the unauthenticated login route. If
    the common-password check ran after the current-password verification, this request would
    answer 503 console_busy instead of 422, because the only slot is already taken. The 422 is
    what proves the check runs first and consumes nothing.
    """
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_hash_slots=1,
    )
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True  # occupy the only slot
    try:
        assert slots.free == 0
        response = _change_password(client, temporary, COMMON_NEW_PASSWORD)
        assert slots.free == 0
    finally:
        slots.release()

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"error": "password_too_common"}
    assert slots.free == slots.size


def test_the_slot_budget_control_still_reports_busy_for_an_acceptable_password(
    make_client, capture_upstream
) -> None:
    """The control for the test above. Without it, a 422 on an exhausted budget would be
    consistent with the slot mechanism having been removed from this route entirely."""
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_hash_slots=1,
    )
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True
    try:
        response = _change_password(client, temporary, STRONG_NEW_PASSWORD)
    finally:
        slots.release()

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == "console_busy"


def test_the_login_route_never_consults_the_list(app_client, redis_url) -> None:
    """An account whose password is on the list must still be able to log in.

    Applying the check at login would lock out every account whose password predates the
    control, and would make the login response an oracle for list membership. There is
    deliberately no API that sets a listed password, so the only way to reach this state is to
    plant it: real Redis and real scrypt, with only the HTTP transport bypassed.
    """
    client, _upstream, _settings = app_client
    create_account(client, username="bob", team="wm-team")

    password_hash, password_salt = hash_password(COMMON_NEW_PASSWORD)
    raw = Redis.from_url(redis_url, decode_responses=True)
    try:
        raw.hset(
            client.app.state.console_accounts.user_key("bob"),
            mapping={"password_hash": password_hash, "password_salt": password_salt},
        )
    finally:
        raw.close()

    assert login(client, "bob", COMMON_NEW_PASSWORD).status_code == 200


def test_a_common_password_is_refused_before_the_current_password_is_checked(app_client) -> None:
    """Ordering, stated as behaviour.

    A wrong current_password paired with a listed new_password answers 422, not 401: the
    cheap check runs first so that a request which cannot succeed never buys a scrypt. The
    early answer is safe on this route specifically because require_console_session has
    already established that the caller holds the account.
    """
    client, _upstream, _settings = app_client
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    response = _change_password(client, "definitely-not-the-current-one", COMMON_NEW_PASSWORD)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == {"error": "password_too_common"}


def test_the_refused_password_never_reaches_the_logs(app_client, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="llm_auth_gateway")
    client, _upstream, _settings = app_client
    temporary = create_account(client)
    assert login(client, "alice", temporary).status_code == 200

    response = _change_password(client, temporary, COMMON_NEW_PASSWORD)
    assert response.status_code == 422, response.text

    # caplog.text covers msg and args; the loop covers extra=, which RedactionFilter does not
    # rewrite (see tests/security/test_console_log_redaction.py for why that matters).
    assert COMMON_NEW_PASSWORD not in caplog.text
    assert COMMON_NEW_PASSWORD not in response.text
    for record in caplog.records:
        assert COMMON_NEW_PASSWORD not in str(record.__dict__)
