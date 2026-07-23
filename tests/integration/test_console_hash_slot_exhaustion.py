from __future__ import annotations

from tests.conftest import admin_headers
from tests.integration.test_console_session import create_account, login


def test_login_reports_busy_when_every_hash_slot_is_taken(make_client, capture_upstream) -> None:
    """Drives the 503 path for real rather than asserting on its source.

    Without this the console_busy handler never executes anywhere in the suite, so an error
    on that path — the one taken exactly when the service is under load — would go unnoticed.
    """
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_hash_slots=1,
    )
    password = create_account(client)

    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True  # occupy the only slot
    try:
        response = login(client, "alice", password)
    finally:
        slots.release()

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == "console_busy"

    # The refusal must be transient: once the slot frees, the same credentials work.
    assert login(client, "alice", password).status_code == 200


def test_account_creation_reports_busy_when_slots_are_exhausted(
    make_client, capture_upstream
) -> None:
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_hash_slots=1,
    )

    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True
    try:
        response = client.post(
            "/admin/console/users",
            headers=admin_headers(),
            json={"username": "alice", "team": "wm-team"},
        )
    finally:
        slots.release()

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == "console_busy"


def test_a_busy_refusal_does_not_consume_a_login_attempt(make_client, capture_upstream) -> None:
    """A 503 must not count as a failed login.

    Otherwise load alone could lock a user out, and the lockout counter would stop meaning
    "someone is guessing this password".
    """
    client, settings = make_client(
        provider_base_url=capture_upstream.base_url,
        console_hash_slots=1,
        console_lockout_threshold=2,
    )
    password = create_account(client)

    slots = client.app.state.hash_slots
    assert slots.try_acquire() is True
    try:
        for _ in range(5):
            assert login(client, "alice", password).status_code == 503
    finally:
        slots.release()

    assert settings.console_lockout_threshold == 2
    assert login(client, "alice", password).status_code == 200
