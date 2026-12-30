from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import WatchError

from llm_auth_gateway.console_accounts import hash_password
from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME
from llm_auth_gateway.dependencies import get_console_accounts

from tests.conftest import admin_headers


def create_account(client: TestClient, username: str = "alice", team: str = "wm-team") -> str:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text
    return response.json()["temporary_password"]


def login(client: TestClient, username: str, password: str):
    return client.post("/console/login", json={"username": username, "password": password})


def test_successful_login_sets_a_hardened_cookie(app_client) -> None:
    # AC-7.
    client, _upstream, _settings = app_client
    password = create_account(client)

    response = login(client, "alice", password)

    assert response.status_code == 200, response.text
    assert response.json() == {"username": "alice", "team": "wm-team"}

    raw_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in raw_cookie
    assert "Secure" in raw_cookie
    assert "SameSite=strict" in raw_cookie.replace("SameSite=Strict", "SameSite=strict")
    assert "Path=/console" in raw_cookie
    # The sid must carry the redactable prefix, or logging.py cannot match it.
    assert client.cookies.get(SESSION_COOKIE_NAME, path="/console").startswith("lag_cs_")


def test_protected_route_without_a_session_is_unauthorised(app_client) -> None:
    # AC-8.
    client, _upstream, _settings = app_client

    response = client.post(
        "/console/password",
        json={"current_password": "whatever", "new_password": "a-much-longer-password"},
    )

    assert response.status_code == 401, response.text


def test_a_forged_cookie_is_rejected(app_client) -> None:
    client, _upstream, _settings = app_client
    client.cookies.set(SESSION_COOKIE_NAME, "lag_cs_" + "f" * 43, path="/console")

    response = client.post(
        "/console/password",
        json={"current_password": "x", "new_password": "a-much-longer-password"},
    )

    assert response.status_code == 401, response.text


def test_a_malformed_cookie_never_reaches_a_redis_key(app_client) -> None:
    # The sid is externally supplied, so it is validated before interpolation.
    client, _upstream, _settings = app_client
    client.cookies.set(SESSION_COOKIE_NAME, "not-a-valid-sid", path="/console")

    response = client.post(
        "/console/password",
        json={"current_password": "x", "new_password": "a-much-longer-password"},
    )

    assert response.status_code == 401, response.text


def test_logout_invalidates_the_session(app_client) -> None:
    # AC-9.
    client, _upstream, _settings = app_client
    password = create_account(client)
    assert login(client, "alice", password).status_code == 200
    session_id = client.cookies.get(SESSION_COOKIE_NAME, path="/console")

    assert client.post("/console/logout").status_code == 204

    client.cookies.set(SESSION_COOKIE_NAME, session_id, path="/console")
    replay = client.post(
        "/console/password",
        json={"current_password": password, "new_password": "a-much-longer-password"},
    )
    assert replay.status_code == 401, replay.text


def test_session_expires_with_its_ttl(make_client, capture_upstream) -> None:
    # AC-12. A real Redis EXPIRE makes this a two-second test rather than a mocked clock.
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_session_ttl_seconds=1,
    )
    password = create_account(client)
    assert login(client, "alice", password).status_code == 200

    time.sleep(1.5)

    response = client.post(
        "/console/password",
        json={"current_password": password, "new_password": "a-much-longer-password"},
    )
    assert response.status_code == 401, response.text


def test_password_change_retires_the_old_password_and_the_live_session(app_client) -> None:
    # AC-13, plus the epoch property: the session used to make the change stops resolving.
    client, _upstream, _settings = app_client
    original = create_account(client)
    assert login(client, "alice", original).status_code == 200
    session_id = client.cookies.get(SESSION_COOKIE_NAME, path="/console")

    changed = client.post(
        "/console/password",
        json={"current_password": original, "new_password": "a-much-longer-password"},
    )
    assert changed.status_code == 204, changed.text

    assert login(client, "alice", original).status_code == 401
    assert login(client, "alice", "a-much-longer-password").status_code == 200

    # The pre-change session is dead even though its TTL has not elapsed.
    client.post("/console/logout")
    client.cookies.set(SESSION_COOKIE_NAME, session_id, path="/console")
    replay = client.post(
        "/console/password",
        json={"current_password": "a-much-longer-password", "new_password": "yet-another-pass"},
    )
    assert replay.status_code == 401, replay.text


def test_password_change_requires_the_current_password(app_client) -> None:
    client, _upstream, _settings = app_client
    password = create_account(client)
    assert login(client, "alice", password).status_code == 200

    response = client.post(
        "/console/password",
        json={"current_password": "wrong", "new_password": "a-much-longer-password"},
    )

    assert response.status_code == 401, response.text
    assert login(client, "alice", password).status_code == 200


class SessionEndsBeforeTheWrite:
    """An account store through which the caller's session ends once their password change has
    passed every check of the route, and before the new password is stored."""

    def __init__(self, inner, end) -> None:
        self._inner = inner
        self._end = end

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def set_password(self, username: str, **new):
        await self._end()
        return await self._inner.set_password(username, **new)


def _assert_the_change_was_refused(refused, client: TestClient, set_by_admin: str | None) -> None:
    assert refused.status_code == 401, refused.text
    assert refused.json()["detail"] == {"error": "unauthenticated"}
    assert login(client, "alice", "a-much-longer-password").status_code == 401
    if set_by_admin is not None:
        assert login(client, "alice", set_by_admin).status_code == 200


@pytest.mark.parametrize("how", ["reset", "deleted", "recreated"])
def test_a_password_change_is_refused_once_the_account_was_reset_or_deleted(app_client, how) -> None:
    client, _upstream, _settings = app_client
    accounts = client.app.state.console_accounts
    original = create_account(client)
    assert login(client, "alice", original).status_code == 200
    set_by_admin = "the-one-the-admin-set"
    password_hash, password_salt = hash_password(set_by_admin)

    async def end() -> None:
        new = {"password_hash": password_hash, "password_salt": password_salt}
        if how == "reset":
            await accounts.set_password("alice", **new)
            return
        await accounts.delete("alice")
        if how == "recreated":
            await accounts.create(username="alice", team="wm-team", **new)

    client.app.dependency_overrides[get_console_accounts] = lambda: SessionEndsBeforeTheWrite(
        accounts, end
    )
    try:
        refused = client.post(
            "/console/password",
            json={"current_password": original, "new_password": "a-much-longer-password"},
        )
    finally:
        client.app.dependency_overrides.pop(get_console_accounts)

    _assert_the_change_was_refused(
        refused, client, None if how == "deleted" else set_by_admin
    )


def test_a_reset_during_the_write_of_a_password_change_wins(
    app_client, redis_url, monkeypatch
) -> None:
    """The reset lands after the change has read the account and before it stores: the
    transaction fails, and the second try has to look at the session again."""
    client, _upstream, _settings = app_client
    accounts = client.app.state.console_accounts
    original = create_account(client)
    assert login(client, "alice", original).status_code == 200
    set_by_admin = "the-one-the-admin-set"
    password_hash, password_salt = hash_password(set_by_admin)
    mapping = accounts._mapping
    resets = 0

    def reset_once(account):
        nonlocal resets
        if not resets:
            resets += 1
            with Redis.from_url(redis_url) as other:
                other.hset(
                    accounts.user_key("alice"),
                    mapping={
                        "password_hash": password_hash,
                        "password_salt": password_salt,
                        "auth_epoch": "after-the-reset",
                    },
                )
        return mapping(account)

    monkeypatch.setattr(accounts, "_mapping", reset_once)
    refused = client.post(
        "/console/password",
        json={"current_password": original, "new_password": "a-much-longer-password"},
    )

    assert resets == 1, "the reset never happened"
    _assert_the_change_was_refused(refused, client, set_by_admin)


def test_a_password_change_that_was_stored_but_not_answered_succeeds(
    app_client, monkeypatch
) -> None:
    """The second try finds the auth_epoch the first one wrote. That is this change's own, not
    the end of its session."""
    client, _upstream, _settings = app_client
    original = create_account(client)
    assert login(client, "alice", original).status_code == 200
    execute = Pipeline.execute
    lost: list[object] = []

    async def stored_but_unanswered(self, *args, **options):
        answer = await execute(self, *args, **options)
        if not lost:
            lost.append(answer)
            # What redis-py makes of a connection that goes away in a watched transaction.
            raise WatchError("A ConnectionError occurred while watching one or more keys")
        return answer

    monkeypatch.setattr(Pipeline, "execute", stored_but_unanswered)
    changed = client.post(
        "/console/password",
        json={"current_password": original, "new_password": "a-much-longer-password"},
    )

    assert len(lost) == 1, "no answer was lost"
    assert changed.status_code == 204, changed.text
    assert login(client, "alice", "a-much-longer-password").status_code == 200
    assert login(client, "alice", original).status_code == 401


def test_deleting_an_account_kills_its_live_sessions(app_client) -> None:
    # The account is re-read on every request precisely so offboarding is instant and needs
    # no session index.
    client, _upstream, _settings = app_client
    password = create_account(client)
    assert login(client, "alice", password).status_code == 200

    assert client.delete("/admin/console/users/alice", headers=admin_headers()).status_code == 204

    response = client.post(
        "/console/password",
        json={"current_password": password, "new_password": "a-much-longer-password"},
    )
    assert response.status_code == 401, response.text


def test_console_mutations_require_a_json_content_type(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.post(
        "/console/login",
        content="username=alice&password=x",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 415, response.text
