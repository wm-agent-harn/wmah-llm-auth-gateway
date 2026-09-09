"""Console ACCOUNT events belong in the ledger, not only in the log (#57).

The ledger used to see account events only as a shadow of the keys they happened to revoke:
offboarding someone who held three keys left three `admin_lifecycle` `revoke` rows, and
offboarding someone who held none left nothing at all. `DELETE` and the password reset left
nothing in either case. So "when did this account go, and who removed it" had no answer in
`/admin/usage` -- or in the permanent copy the sink keeps from the same stream.

The shape chosen is a third `event_kind` rather than a widened `admin_lifecycle` (#57 option
A). An account has no key, so an account event has neither a `SecretRecord` nor a
`status_after`; making those optional on the key events would have cost them the invariant
that every one of them names a key state. The tests below hold both halves of that: the
account events are present, and the key events still look exactly as they did.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import admin_headers, usage_events


def create_account(client: TestClient, username: str = "alice", team: str = "wm-team") -> None:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text


def issue_key(client: TestClient, owner: str, team: str, project: str) -> str:
    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": owner, "team": team, "project": project, "label": "audit-test"},
    )
    assert response.status_code == 201, response.text
    return response.json()["kid"]


def test_offboarding_someone_who_held_no_keys_is_in_the_ledger(app_client) -> None:
    """The defect this issue names, stated as the case that used to leave nothing.

    Asserting the `console_lifecycle` row alone would pass even if the old per-key path had
    somehow produced one, so the count of `admin_lifecycle` rows is asserted too: it is zero,
    which is exactly why the account event had to exist on its own.
    """
    client, _upstream, _settings = app_client
    create_account(client, "nokeys", "wm-team")

    response = client.post("/admin/console/users/nokeys/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"] == [], response.text

    key_events = usage_events(client, event_kind="admin_lifecycle", owner="nokeys")
    assert key_events == [], "no key was held, so no key event can stand in for the account"

    account_events = usage_events(client, event_kind="console_lifecycle", owner="nokeys")
    actions = [event["action"] for event in account_events]
    assert actions == ["offboard", "create"] or actions == ["create", "offboard"], actions
    offboard = next(event for event in account_events if event["action"] == "offboard")
    assert offboard["route"] == "/admin/console/users/nokeys/offboard"
    assert offboard["actor"] == {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}
    assert offboard["team"] == "wm-team"


def test_create_reset_and_delete_are_each_in_the_ledger(app_client) -> None:
    """#57 AC-3: the three other account routes are decided the same way, not left out."""
    client, _upstream, _settings = app_client
    create_account(client, "bob", "ml-platform")
    assert client.post("/admin/console/users/bob/reset", headers=admin_headers()).status_code == 200
    assert client.delete("/admin/console/users/bob", headers=admin_headers()).status_code == 204

    events = usage_events(client, event_kind="console_lifecycle", owner="bob")
    assert sorted(event["action"] for event in events) == ["create", "delete", "reset"]
    for event in events:
        assert event["actor"] == {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}
        assert event["team"] == "ml-platform", event
    routes = {event["action"]: event["route"] for event in events}
    assert routes["create"] == "/admin/console/users"
    assert routes["reset"] == "/admin/console/users/bob/reset"
    assert routes["delete"] == "/admin/console/users/bob"


def test_a_console_event_carries_no_key_state(app_client) -> None:
    """The half of option A that is easy to lose: the new kind must NOT look like a key.

    If a later edit reaches for `admin_lifecycle`'s shape to save a model, this fails -- a
    console row that carries `status_after` is the widening this issue decided against.
    """
    client, _upstream, _settings = app_client
    create_account(client, "carol", "wm-team")

    (event,) = usage_events(client, event_kind="console_lifecycle", owner="carol")
    assert event["kid"] is None
    assert "status_after" not in event, event
    assert "label" not in event, event
    assert event["phase"] is None and event["event_type"] is None


def test_an_offboarding_records_the_account_and_its_keys_under_one_correlation(app_client) -> None:
    """Coexistence, not replacement: #57 leaves the per-key revoke events in place (#29).

    The shared correlation id is what makes the two readable as one act rather than as an
    account event that happens to sit near some revokes.
    """
    client, _upstream, _settings = app_client
    create_account(client, "dave", "wm-team")
    first = issue_key(client, "dave", "wm-team", "p1")
    second = issue_key(client, "dave", "wm-team", "p2")

    response = client.post("/admin/console/users/dave/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text
    assert sorted(response.json()["revoked_kids"]) == sorted([first, second])

    revokes = usage_events(client, event_kind="admin_lifecycle", action="revoke", owner="dave")
    assert len(revokes) == 2, revokes
    account = next(
        event
        for event in usage_events(client, event_kind="console_lifecycle", owner="dave")
        if event["action"] == "offboard"
    )
    assert {event["correlation_id"] for event in revokes} == {account["correlation_id"]}


def test_the_owner_filter_answers_for_the_account_and_for_its_keys(app_client) -> None:
    """Why `owner` carries the username rather than a field of its own.

    A key issued from a console account already records `owner=<username>` (`console.py`),
    so reusing it means one filter covers the person, not two.
    """
    client, _upstream, _settings = app_client
    create_account(client, "erin", "wm-team")
    issue_key(client, "erin", "wm-team", "p1")

    kinds = {event["event_kind"] for event in usage_events(client, owner="erin")}
    assert kinds == {"console_lifecycle", "admin_lifecycle"}, kinds
    assert usage_events(client, owner="someone-else") == []


def test_the_two_existing_kinds_are_unchanged_by_the_third(app_client) -> None:
    """#57 AC-4: an existing /admin/usage consumer sees exactly what it saw before.

    The mixed feed is read unfiltered as well as per kind, because the discriminated union is
    what a third tag breaks: before this change a `console_lifecycle` row made the whole
    response fail validation, so every consumer of the feed -- not only one asking for the new
    kind -- depended on this working.
    """
    client, _upstream, _settings = app_client
    create_account(client, "frank", "wm-team")
    kid = issue_key(client, "frank", "wm-team", "p1")
    issued_for_proxy = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": "frank", "team": "wm-team", "project": "p2", "label": "proxy"},
    )
    assert issued_for_proxy.status_code == 201, issued_for_proxy.text
    proxy = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {issued_for_proxy.json()['secret']}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert proxy.status_code == 200, proxy.text

    issued = usage_events(client, event_kind="admin_lifecycle", action="issue", kid=kid)
    assert len(issued) == 1, issued
    assert issued[0]["status_after"] == "active"
    assert issued[0]["kid"] == kid

    outcomes = [
        event
        for event in usage_events(client, event_kind="proxy_usage")
        if event["phase"] == "outcome"
    ]
    assert outcomes and all(event["result"] == "success" for event in outcomes), outcomes

    mixed = {event["event_kind"] for event in usage_events(client, limit=1000)}
    assert mixed == {"proxy_usage", "admin_lifecycle", "console_lifecycle"}, mixed
