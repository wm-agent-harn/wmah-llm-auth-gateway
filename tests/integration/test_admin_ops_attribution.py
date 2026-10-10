"""Every event a shared admin operation writes carries the actor and route it was given (#63).

Through the bearer routes the actor is always the bootstrap principal, so a test driven over
`/admin/*` cannot tell "recorded the actor it was given" from "recorded the bootstrap
constant" -- the two are the same value. The admin app (#64) is the first caller with a
different actor and different paths, so the operations are called directly here with both,
against the real stores the app holds, and the events are read back through `/admin/usage`.
"""

from __future__ import annotations

import logging
from functools import partial

from fastapi.testclient import TestClient

from llm_auth_gateway import admin_ops
from llm_auth_gateway.console_accounts import hash_password
from tests.conftest import usage_events

OPERATOR = {"kind": "admin_ui", "id": "operator-1"}


def run(client: TestClient, operation, **kwargs):
    """Run a shared operation on the app's own event loop, where its Redis clients live."""
    return client.portal.call(partial(operation, **kwargs))


def stores(client: TestClient) -> dict:
    state = client.app.state
    return {"vault": state.vault, "usage_store": state.usage_store}


def assert_attributed(events: list[dict], route: str, expected_count: int) -> None:
    # The count first: an attribution check over an empty list passes vacuously.
    assert len(events) == expected_count, events
    for event in events:
        assert event["actor"] == OPERATOR, event
        assert event["route"] == route, event


def issue(client: TestClient, settings, owner: str, project: str) -> str:
    record, _secret = run(
        client,
        admin_ops.issue_secret,
        **stores(client),
        pepper=settings.secret_pepper,
        actor=OPERATOR,
        route="/api/keys",
        owner=owner,
        team="wm-team",
        project=project,
        label="attribution",
        ttl_seconds=None,
    )
    return record.kid


def create_account(client: TestClient, username: str) -> None:
    password_hash, password_salt = hash_password("attribution-password-1")
    run(
        client,
        admin_ops.create_console_account,
        accounts=client.app.state.console_accounts,
        usage_store=client.app.state.usage_store,
        actor=OPERATOR,
        route="/api/accounts",
        username=username,
        team="wm-team",
        password_hash=password_hash,
        password_salt=password_salt,
    )


def test_issue_records_the_given_actor_and_route(app_client) -> None:
    client, _upstream, settings = app_client

    kid = issue(client, settings, "ivy", "p1")

    assert_attributed(
        usage_events(client, event_kind="admin_lifecycle", kid=kid), "/api/keys", 1
    )


def test_revoke_records_the_given_actor_and_route(app_client) -> None:
    client, _upstream, settings = app_client
    kid = issue(client, settings, "ivy", "p1")
    route = f"/api/keys/{kid}/revoke"

    record = run(
        client, admin_ops.revoke_secret, **stores(client), actor=OPERATOR, route=route, kid=kid
    )

    assert record is not None and record.kid == kid
    assert_attributed(
        usage_events(client, event_kind="admin_lifecycle", action="revoke", kid=kid), route, 1
    )


def test_reissue_records_both_halves_with_the_given_actor_and_route(app_client) -> None:
    client, _upstream, settings = app_client
    kid = issue(client, settings, "ivy", "p1")
    route = f"/api/keys/{kid}/reissue"

    result, _secret = run(
        client,
        admin_ops.reissue_secret,
        **stores(client),
        pepper=settings.secret_pepper,
        actor=OPERATOR,
        route=route,
        kid=kid,
        ttl_seconds=None,
    )

    supersede = usage_events(client, event_kind="admin_lifecycle", action="supersede", kid=kid)
    reissued = usage_events(
        client, event_kind="admin_lifecycle", action="issue", kid=result.new_record.kid
    )
    assert_attributed(supersede + reissued, route, 2)
    assert supersede[0]["correlation_id"] == reissued[0]["correlation_id"]


def test_account_create_reset_and_delete_record_the_given_actor_and_route(app_client) -> None:
    client, _upstream, _settings = app_client
    accounts = client.app.state.console_accounts
    usage_store = client.app.state.usage_store
    create_account(client, "jun")
    password_hash, password_salt = hash_password("attribution-password-2")

    run(
        client,
        admin_ops.reset_console_password,
        accounts=accounts,
        usage_store=usage_store,
        actor=OPERATOR,
        route="/api/accounts/jun/reset",
        username="jun",
        password_hash=password_hash,
        password_salt=password_salt,
    )
    deleted = run(
        client,
        admin_ops.delete_console_account,
        accounts=accounts,
        usage_store=usage_store,
        actor=OPERATOR,
        route="/api/accounts/jun",
        username="jun",
    )

    assert deleted is True
    events = {
        event["action"]: event
        for event in usage_events(client, event_kind="console_lifecycle", owner="jun")
    }
    assert sorted(events) == ["create", "delete", "reset"], events
    assert_attributed([events["create"]], "/api/accounts", 1)
    assert_attributed([events["reset"]], "/api/accounts/jun/reset", 1)
    assert_attributed([events["delete"]], "/api/accounts/jun", 1)


class IssuesOneKeyDuringTheFirstSweep:
    """A vault that issues one more key for the holder right after the first revoke, so the
    second sweep has a revoke of its own to record."""

    def __init__(self, inner, *, owner: str, pepper: str) -> None:
        self._inner = inner
        self._owner, self._pepper = owner, pepper
        self._armed = True
        self.issued_kid: str | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def revoke_secret(self, kid: str):
        result = await self._inner.revoke_secret(kid)
        if self._armed:
            self._armed = False
            from llm_auth_gateway.secrets import generate_gateway_secret

            record = await self._inner.create_secret_record(
                parts=generate_gateway_secret(),
                pepper=self._pepper,
                owner=self._owner,
                team="wm-team",
                project="late",
                label="first-sweep-window",
                ttl_seconds=3600,
            )
            self.issued_kid = record.kid
        return result


def test_offboarding_records_both_sweeps_and_the_ledger_with_the_given_actor_and_route(
    app_client, caplog
) -> None:
    client, _upstream, settings = app_client
    create_account(client, "kai")
    early_kid = issue(client, settings, "kai", "p1")
    racing = IssuesOneKeyDuringTheFirstSweep(
        client.app.state.vault, owner="kai", pepper=settings.secret_pepper
    )
    route = "/api/accounts/kai/offboard"

    with caplog.at_level(logging.INFO, logger="llm_auth_gateway.audit"):
        result = run(
            client,
            admin_ops.offboard_console_account,
            accounts=client.app.state.console_accounts,
            vault=racing,
            usage_store=client.app.state.usage_store,
            actor=OPERATOR,
            route=route,
            username="kai",
        )

    assert racing.issued_kid is not None, "the probe never issued a key inside the window"
    assert sorted(result.revoked_kids) == sorted([early_kid, racing.issued_kid])
    revokes = usage_events(client, event_kind="admin_lifecycle", action="revoke", owner="kai")
    assert {event["kid"] for event in revokes} == {early_kid, racing.issued_kid}
    assert_attributed(revokes, route, 2)
    ledger = [
        event
        for event in usage_events(client, event_kind="console_lifecycle", owner="kai")
        if event["action"] == "offboard"
    ]
    assert_attributed(ledger, route, 1)

    (line,) = [
        record
        for record in caplog.records
        if record.getMessage() == "lag_console_account_offboarded"
    ]
    assert line.lag_route == route
