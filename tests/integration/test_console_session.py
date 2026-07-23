from __future__ import annotations

import time

from fastapi.testclient import TestClient

from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME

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
