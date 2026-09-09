"""A reported gap has to be readable where the ledger is read (#54).

The unit tests around `RedisUsageStore` prove the marker is written. This one proves it
survives the trip an operator actually takes: real Redis, real stream, and out through
`/admin/usage`, whose discriminated union and `event_kind` filter both have to know the kind
or the report is written and unreadable.
"""

from __future__ import annotations

from llm_auth_gateway.usage import UsageEvent, UsageEventKind
from tests.conftest import admin_headers, usage_events

ACTOR = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}


def _lost_event(action: str) -> UsageEvent:
    return UsageEvent(
        event_kind=UsageEventKind.CONSOLE_LIFECYCLE,
        correlation_id=f"lost-{action}",
        route="/admin/console/users/ghost",
        owner="ghost",
        team="wm-team",
        actor=ACTOR,
        action=action,
    )


def test_a_gap_is_reported_into_the_stream_and_read_back_from_admin_usage(app_client) -> None:
    client, _upstream, _settings = app_client
    store = client.app.state.usage_store

    # Stand in for the failover window: two lifecycle events the stream refused.
    store.record_loss(_lost_event("create"))
    store.record_loss(_lost_event("delete"))
    assert store.lost_event_count == 2
    assert usage_events(client, event_kind="ledger_gap") == [], "nothing reported yet"

    # Any successful append is the trigger; this one is an ordinary account creation.
    created = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": "after-gap", "team": "wm-team"},
    )
    assert created.status_code == 201, created.text

    (marker,) = usage_events(client, event_kind="ledger_gap")
    assert marker["lost_event_count"] == 2
    assert marker["lost_window_start"]
    assert marker["route"] == store.stream_key
    assert marker["action"] == "gap"
    assert marker["actor"] is None and marker["kid"] is None
    assert store.lost_event_count == 0, "reported gaps are not reported twice"

    # And the mixed feed still renders with a fourth tag in it.
    kinds = {event["event_kind"] for event in usage_events(client, limit=1000)}
    assert kinds == {"console_lifecycle", "ledger_gap"}, kinds


def test_a_second_gap_after_a_reported_one_gets_its_own_marker(app_client) -> None:
    """The counter is state, so the case that catches a cleared-but-not-reset bug."""
    client, _upstream, _settings = app_client
    store = client.app.state.usage_store

    store.record_loss(_lost_event("create"))
    client.post(
        "/admin/console/users", headers=admin_headers(), json={"username": "one", "team": "t"}
    )
    store.record_loss(_lost_event("reset"))
    store.record_loss(_lost_event("delete"))
    client.post(
        "/admin/console/users", headers=admin_headers(), json={"username": "two", "team": "t"}
    )

    counts = [event["lost_event_count"] for event in usage_events(client, event_kind="ledger_gap")]
    assert sorted(counts) == [1, 2], counts
