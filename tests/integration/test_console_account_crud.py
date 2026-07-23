from __future__ import annotations

from tests.conftest import admin_headers


def _create(client, username: str = "alice", team: str = "wm-agent-harness"):
    return client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )


def test_create_returns_the_temporary_password_exactly_once(app_client) -> None:
    # AC-1.
    client, _upstream, _settings = app_client

    created = _create(client)
    assert created.status_code == 201, created.text
    body = created.json()
    temporary_password = body["temporary_password"]
    assert temporary_password.startswith("lag_tp_")

    fetched = client.get("/admin/console/users/alice", headers=admin_headers())
    assert fetched.status_code == 200, fetched.text
    assert "temporary_password" not in fetched.json()
    assert temporary_password not in fetched.text

    listed = client.get("/admin/console/users", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    assert temporary_password not in listed.text


def test_no_read_surface_ever_exposes_hash_or_salt(app_client) -> None:
    client, _upstream, _settings = app_client
    _create(client)

    for response in (
        client.get("/admin/console/users/alice", headers=admin_headers()),
        client.get("/admin/console/users", headers=admin_headers()),
    ):
        assert response.status_code == 200, response.text
        assert "password_hash" not in response.text
        assert "password_salt" not in response.text
        assert "auth_epoch" not in response.text


def test_duplicate_username_is_rejected(app_client) -> None:
    # AC-3.
    client, _upstream, _settings = app_client
    assert _create(client).status_code == 201

    duplicate = _create(client, team="another-team")

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["error"] == "console_user_exists"


def test_delete_then_get_is_not_found(app_client) -> None:
    # AC-4.
    client, _upstream, _settings = app_client
    assert _create(client).status_code == 201

    deleted = client.delete("/admin/console/users/alice", headers=admin_headers())
    assert deleted.status_code == 204, deleted.text

    fetched = client.get("/admin/console/users/alice", headers=admin_headers())
    assert fetched.status_code == 404, fetched.text

    listed = client.get("/admin/console/users", headers=admin_headers())
    assert listed.json()["users"] == []


def test_delete_of_a_missing_account_is_not_found(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.delete("/admin/console/users/nobody", headers=admin_headers())

    assert response.status_code == 404, response.text


def test_reset_issues_a_new_temporary_password(app_client) -> None:
    client, _upstream, _settings = app_client
    original = _create(client).json()["temporary_password"]

    reset = client.post("/admin/console/users/alice/reset", headers=admin_headers())

    assert reset.status_code == 200, reset.text
    replacement = reset.json()["temporary_password"]
    assert replacement.startswith("lag_tp_")
    assert replacement != original


def test_reset_of_a_missing_account_is_not_found(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.post("/admin/console/users/nobody/reset", headers=admin_headers())

    assert response.status_code == 404, response.text


def test_unknown_fields_are_rejected_rather_than_ignored(app_client) -> None:
    # extra="forbid" is what makes a server-controlled value impossible to smuggle in: it is
    # a parse error, not a check in a handler that a later edit could drop.
    client, _upstream, _settings = app_client

    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": "alice", "team": "t", "owner": "someone-else"},
    )

    assert response.status_code == 422, response.text


def test_invalid_usernames_are_rejected_before_reaching_redis(app_client) -> None:
    client, _upstream, _settings = app_client

    for username in ("Upper", "with space", "with:colon", ".leading"):
        response = client.post(
            "/admin/console/users",
            headers=admin_headers(),
            json={"username": username, "team": "t"},
        )
        assert response.status_code == 422, f"{username}: {response.text}"


def test_two_apps_hold_independent_hash_slot_pools(make_client, capture_upstream) -> None:
    # The reason HashSlots lives on app.state rather than at module level: the suite builds
    # several apps (and event loops) in one process.
    first, _ = make_client(provider_base_url=capture_upstream.base_url)
    second, _ = make_client(provider_base_url=capture_upstream.base_url)

    first_slots = first.app.state.hash_slots
    second_slots = second.app.state.hash_slots

    assert first_slots is not second_slots
    while first_slots.try_acquire():
        pass
    assert first_slots.free == 0
    assert second_slots.free == second_slots.size
