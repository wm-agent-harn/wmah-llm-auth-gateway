"""The admin app's sign-in throttling and sign-in log (#64, plan §4 #6-#8a, #13, #17).

The lockout is one counter per name. These tests pin what it counts, when it trips, what
it does not depend on (the client address, other names), and that a name which is not an
operator is treated exactly like one that is.
"""

from __future__ import annotations

import itertools
import logging
import time

import pytest
from redis import Redis

from llm_auth_gateway.admin_app.app import SESSION_COOKIE_NAME
from tests.integration.admin_app_harness import (
    ALICE_PASSWORD,
    BOB_PASSWORD,
    login,
    sign_in,
)
from tests.integration.test_console_session import create_account
from tests.integration.test_console_session import login as console_login

LOCKED = {"error": "locked"}
INVALID = {"error": "invalid_credentials"}
BUSY = {"error": "busy"}


def _fail(client, username: str, times: int) -> None:
    for attempt in range(times):
        response = login(client, username, f"wrong-password-{attempt}")
        assert response.status_code == 401, (username, attempt, response.text)
        assert response.json() == INVALID


def _counter(redis_url: str, key: str) -> int:
    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        return int(redis.get(key) or 0)
    finally:
        redis.close()


# --- §4 #6 ----------------------------------------------------------------------------------


def test_the_nth_failure_locks_the_name_even_against_the_right_password(
    make_admin_client,
) -> None:
    client, _settings = make_admin_client(lockout_threshold=3)

    _fail(client, "bob", 3)

    response = login(client, "bob", BOB_PASSWORD)
    assert response.status_code == 429, response.text
    assert response.json() == LOCKED


def test_one_failure_short_of_n_still_lets_the_right_password_in(make_admin_client) -> None:
    client, _settings = make_admin_client(lockout_threshold=3)

    _fail(client, "alice", 2)

    assert login(client, "alice", ALICE_PASSWORD).status_code == 200


def test_a_locked_attempt_is_not_counted(make_admin_client, redis_url, redis_key_prefix) -> None:
    client, _settings = make_admin_client(lockout_threshold=2)
    _fail(client, "alice", 2)

    for _ in range(3):
        assert login(client, "alice", "wrong-again").json() == LOCKED

    assert _counter(redis_url, f"{redis_key_prefix}:admin:lock:u:alice") == 2


def test_failures_under_other_names_never_lock_this_one(make_admin_client) -> None:
    """No all-accounts counter: a stranger cycling names cannot lock every operator."""
    client, _settings = make_admin_client(lockout_threshold=2)

    for name in ("bob", "ghost-1", "ghost-2", "ghost-3", "ghost-4"):
        _fail(client, name, 1)

    assert login(client, "alice", ALICE_PASSWORD).status_code == 200


def test_the_lock_lifts_when_the_window_ends(make_admin_client) -> None:
    client, _settings = make_admin_client(lockout_threshold=2, lockout_window_seconds=1)
    _fail(client, "alice", 2)
    assert login(client, "alice", ALICE_PASSWORD).json() == LOCKED

    time.sleep(2.2)

    assert login(client, "alice", ALICE_PASSWORD).status_code == 200


def test_the_default_threshold_is_fifty(make_admin_client) -> None:
    _client, settings = make_admin_client()

    assert settings.lockout_threshold == 50


# --- §4 #7 ----------------------------------------------------------------------------------


def test_an_operator_and_a_console_user_with_the_same_name_lock_separately(
    make_client, capture_upstream, make_admin_client
) -> None:
    """Both directions, under the same name, with every threshold at 2.

    The console's per-name counter is its secondary one and defaults to 50, so two admin
    failures landing in it would go unnoticed. At 2 they lock the console, which is the
    point: a shared counter has to show as a lock, not only as a key in Redis.
    """
    gateway, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=2,
        console_lockout_global_threshold=2,
    )
    alice_console = create_account(gateway, username="alice")
    bob_console = create_account(gateway, username="bob")
    admin, _settings = make_admin_client(lockout_threshold=2)

    _fail(admin, "alice", 2)
    assert login(admin, "alice", ALICE_PASSWORD).json() == LOCKED
    assert console_login(gateway, "alice", alice_console).status_code == 200

    for _ in range(2):
        assert console_login(gateway, "bob", "wrong-console-password").status_code == 401
    assert console_login(gateway, "bob", bob_console).status_code == 401
    assert login(admin, "bob", BOB_PASSWORD).status_code == 200


def test_an_operator_and_a_console_user_with_the_same_name_hold_separate_sessions(
    make_client, capture_upstream, make_admin_client, redis_url, redis_key_prefix
) -> None:
    gateway, _settings = make_client(provider_base_url=capture_upstream.base_url)
    console_password = create_account(gateway, username="alice")
    admin, _settings = make_admin_client()

    assert console_login(gateway, "alice", console_password).status_code == 200
    sign_in(admin)
    admin_session_id = admin.cookies.get(SESSION_COOKIE_NAME)

    gateway.cookies.clear()
    gateway.cookies.set("lag_console_session", admin_session_id, path="/console")
    assert gateway.get("/console/session").status_code == 401
    assert admin.get("/auth/session").json()["username"] == "alice"
    # Refused above by the epoch check as well, so the namespace is pinned where it lives.
    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        assert redis.exists(f"{redis_key_prefix}:admin:session:{admin_session_id}") == 1
        assert redis.exists(f"{redis_key_prefix}:console:session:{admin_session_id}") == 0
    finally:
        redis.close()


# --- §4 #8 (a) ------------------------------------------------------------------------------


def _rotating_client_address(app):
    """Every request arrives from a different address, as if real addresses reached the app."""
    numbers = itertools.count(1)

    async def wrapped(scope, receive, send):
        if scope["type"] == "http":
            n = next(numbers)
            scope = {**scope, "client": (f"203.0.113.{n}", 40000 + n)}
        await app(scope, receive, send)

    return wrapped


def test_neither_the_client_address_nor_a_forwarded_header_moves_the_lockout(
    make_admin_client, caplog
) -> None:
    client, _settings = make_admin_client(
        lockout_threshold=3, app_wrapper=_rotating_client_address
    )

    with caplog.at_level(logging.DEBUG):
        for n in range(3):
            response = client.post(
                "/auth/login",
                json={"username": "alice", "password": f"wrong-{n}"},
                headers={"x-forwarded-for": f"198.51.100.{n}"},
            )
            assert response.json() == INVALID
        locked = client.post(
            "/auth/login",
            json={"username": "alice", "password": ALICE_PASSWORD},
            headers={"x-forwarded-for": "198.51.100.99"},
        )

    assert locked.json() == LOCKED
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert "198.51.100." not in logged
    assert "203.0.113." not in logged


# --- §4 #13 ---------------------------------------------------------------------------------


def test_when_every_slot_is_taken_an_unknown_name_is_busy_exactly_like_an_operator(
    make_admin_client, redis_url, redis_key_prefix
) -> None:
    client, _settings = make_admin_client(hash_slots=1)
    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True
    try:
        known = login(client, "alice", ALICE_PASSWORD)
        unknown = login(client, "ghost", "whatever-password")
    finally:
        slots.release()

    for response in (known, unknown):
        assert response.status_code == 503, response.text
        assert response.json() == BUSY
    # Busy is not a failed attempt.
    assert _counter(redis_url, f"{redis_key_prefix}:admin:lock:u:ghost") == 0
    assert login(client, "alice", ALICE_PASSWORD).status_code == 200


def test_an_unknown_name_locks_at_the_same_n_with_the_same_answer(make_admin_client) -> None:
    client, _settings = make_admin_client(lockout_threshold=2)

    _fail(client, "ghost", 2)
    _fail(client, "alice", 2)

    unknown = login(client, "ghost", "anything-at-all")
    known = login(client, "alice", ALICE_PASSWORD)
    assert (unknown.status_code, unknown.content) == (known.status_code, known.content)
    assert known.json() == LOCKED


# --- §4 #17 ---------------------------------------------------------------------------------


def _login_lines(caplog) -> list[tuple[str, str]]:
    return [
        (record.lag_admin_login_result, record.lag_admin_user)
        for record in caplog.records
        if record.getMessage() == "lag_admin_login"
    ]


@pytest.mark.parametrize(
    "typed_name",
    [
        "Tr0ub4dor&3-typed-into-the-name-box",
        "alice ",
        "alicee",
        "ali\x07ce",
        "x" * 64,
    ],
)
def test_a_name_that_is_not_an_operator_is_logged_as_unknown_and_never_verbatim(
    make_admin_client, caplog, typed_name
) -> None:
    client, _settings = make_admin_client(lockout_threshold=1)

    with caplog.at_level(logging.INFO, logger="llm_auth_gateway.audit"):
        login(client, typed_name, "some-password-value")
        login(client, typed_name, "some-password-value")

    assert _login_lines(caplog) == [("failure", "unknown"), ("locked", "unknown")]
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert typed_name not in logged
    assert "some-password-value" not in logged


def test_each_sign_in_outcome_is_logged_once_with_the_operator_and_no_secret(
    make_admin_client, caplog
) -> None:
    client, _settings = make_admin_client(lockout_threshold=1, hash_slots=1)

    with caplog.at_level(logging.INFO, logger="llm_auth_gateway.audit"):
        success = login(client, "alice", ALICE_PASSWORD)
        login(client, "bob", "bobs-wrong-password")
        login(client, "bob", BOB_PASSWORD)
        slots = client.app.state.hash_slots
        assert slots.try_acquire() is True
        try:
            login(client, "alice", ALICE_PASSWORD)
        finally:
            slots.release()

    assert _login_lines(caplog) == [
        ("success", "alice"),
        ("failure", "bob"),
        ("locked", "bob"),
        ("busy", "alice"),
    ]
    logged = " ".join(str(record.__dict__) for record in caplog.records)
    session_id = success.cookies.get(SESSION_COOKIE_NAME)
    for secret in (ALICE_PASSWORD, BOB_PASSWORD, "bobs-wrong-password", session_id):
        assert secret not in logged
