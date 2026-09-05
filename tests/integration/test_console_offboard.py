"""Offboarding a console account has to end the keys it issued, not just the sessions.

Deleting the account already invalidates every session -- `require_console_session` re-reads
the account on each request -- but the `lag_sk_*` keys the person already holds stay valid
until their own TTL, roughly thirty days. Accounts and keys are separate on purpose, so this
is a route of its own (#29 option C) rather than a change to `DELETE`: an account renamed by
delete-and-recreate must not lose its holder's working keys, and at the endpoint the two
intentions are indistinguishable.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import admin_headers


def create_account(client: TestClient, username: str = "alice", team: str = "wm-team") -> str:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text
    return response.json()["temporary_password"]


def issue_key(client: TestClient, owner: str, team: str, project: str) -> str:
    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": owner, "team": team, "project": project, "label": "offboard-test"},
    )
    assert response.status_code == 201, response.text
    return response.json()["secret"]


def test_a_key_issued_before_the_offboarding_stops_working(app_client) -> None:
    """The whole point, measured at the proxy rather than at the vault.

    Reading `status: revoked` back out of /admin/secrets would only say the record changed;
    what the person keeps is the raw secret, and the question is whether it still opens the
    door.
    """
    client, _upstream, _settings = app_client
    create_account(client)
    secret = issue_key(client, "alice", "wm-team", "p1")

    before = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert before.status_code == 200, before.text

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"], response.text

    after = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert after.status_code == 401, after.text


def test_every_key_of_that_owner_goes_not_only_the_first(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)
    secrets = [issue_key(client, "alice", "wm-team", f"p{index}") for index in range(3)]

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    assert response.status_code == 200, response.text
    assert len(response.json()["revoked_kids"]) == 3, response.text
    for secret in secrets:
        refused = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {secret}"},
            json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
        )
        assert refused.status_code == 401, refused.text


def test_another_persons_keys_are_untouched(app_client) -> None:
    """Owner is the axis, and it has to be the only one.

    A sweep that took the team would end the keys of everyone the person worked with.
    """
    client, _upstream, _settings = app_client
    create_account(client, "alice")
    create_account(client, "bob")
    alice_secret = issue_key(client, "alice", "wm-team", "p1")
    bob_secret = issue_key(client, "bob", "wm-team", "p1")

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text

    assert (
        client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {alice_secret}"},
            json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
        ).status_code
        == 401
    )
    kept = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {bob_secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert kept.status_code == 200, kept.text


def test_the_account_is_gone_afterwards(app_client) -> None:
    client, _upstream, _settings = app_client
    password = create_account(client)

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text

    assert client.get("/admin/console/users/alice", headers=admin_headers()).status_code == 404
    refused = client.post("/console/login", json={"username": "alice", "password": password})
    assert refused.status_code == 401, refused.text


def test_a_plain_delete_still_leaves_the_keys_alone(app_client) -> None:
    """The separation this route exists to preserve.

    DELETE is how an account is renamed -- removed and recreated -- and making it revoke keys
    would kill the working keys of someone who is not leaving at all.
    """
    client, _upstream, _settings = app_client
    create_account(client)
    secret = issue_key(client, "alice", "wm-team", "p1")

    assert client.delete("/admin/console/users/alice", headers=admin_headers()).status_code == 204

    kept = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert kept.status_code == 200, kept.text


def test_offboarding_someone_who_is_not_there_is_a_404(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.post("/admin/console/users/nobody/offboard", headers=admin_headers())

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"error": "console_user_not_found"}


def test_the_revocations_are_recorded_against_the_offboard_route(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)
    issue_key(client, "alice", "wm-team", "p1")

    client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    events = client.get(
        "/admin/usage",
        headers=admin_headers(),
        params={"event_kind": "admin_lifecycle", "action": "revoke"},
    )
    assert events.status_code == 200, events.text
    routes = [event["route"] for event in events.json()["events"]]
    assert "/admin/console/users/alice/offboard" in routes, events.text


def test_an_offboarding_with_no_keys_still_removes_the_account(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"] == []
    assert client.get("/admin/console/users/alice", headers=admin_headers()).status_code == 404
