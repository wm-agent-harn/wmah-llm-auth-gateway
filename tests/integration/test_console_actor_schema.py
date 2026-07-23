from __future__ import annotations

from redis import Redis

from llm_auth_gateway.usage import UsageEvent, UsageEventKind, new_correlation_id, usage_stream_key

from tests.conftest import admin_headers


CONSOLE_ACTOR = {"kind": "console_user", "id": "hoonly01"}


def _append_raw_event(redis_url: str, key_prefix: str, event: UsageEvent) -> None:
    """Write straight to the stream, bypassing every router.

    This is deliberate: the guard must hold before any console router exists, so the
    event cannot be produced through an endpoint.
    """
    client = Redis.from_url(redis_url, decode_responses=True)
    try:
        client.xadd(usage_stream_key(key_prefix), event.to_redis_fields())
    finally:
        client.close()


def test_console_user_actor_survives_the_admin_usage_response_model(
    app_client, redis_url: str
) -> None:
    """PM1 guard.

    A console-issued lifecycle event carries actor.kind == "console_user". If AuditActor
    still pinned kind/id to the bootstrap literals, response_model validation would reject
    the row and 500 the whole /admin/usage endpoint — and because the sink replicates the
    stream into PG lag_audit, reverting the code would not undo the poisoned row. So this
    must be provable before anything can mint such an event.
    """
    client, _upstream, settings = app_client

    _append_raw_event(
        redis_url,
        settings.redis_key_prefix,
        UsageEvent(
            event_kind=UsageEventKind.ADMIN_LIFECYCLE,
            correlation_id=new_correlation_id(),
            route="/console/keys",
            kid="consolekid0000001",
            owner="hoonly01",
            team="wm-agent-harness",
            project="wmah-agent",
            actor=CONSOLE_ACTOR,
            action="issue",
            status_after="active",
        ),
    )

    response = client.get("/admin/usage", headers=admin_headers(), params={"limit": 10})

    assert response.status_code == 200, response.text
    events = response.json()["events"]
    assert len(events) == 1
    assert events[0]["actor"] == CONSOLE_ACTOR
    assert events[0]["event_kind"] == "admin_lifecycle"
    assert events[0]["action"] == "issue"


def test_admin_and_console_actors_coexist_and_stay_distinguishable(
    app_client, redis_url: str
) -> None:
    """A real /admin/secrets issue and a console-shaped event in one feed (AC-25 groundwork)."""
    client, _upstream, settings = app_client

    issued = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": "admin-owner", "team": "admin-team", "label": "mixed-feed"},
    )
    assert issued.status_code == 201, issued.text

    _append_raw_event(
        redis_url,
        settings.redis_key_prefix,
        UsageEvent(
            event_kind=UsageEventKind.ADMIN_LIFECYCLE,
            correlation_id=new_correlation_id(),
            route="/console/keys",
            kid="consolekid0000002",
            owner="hoonly01",
            team="wm-agent-harness",
            project=None,
            actor=CONSOLE_ACTOR,
            action="revoke",
            status_after="revoked",
        ),
    )

    response = client.get("/admin/usage", headers=admin_headers(), params={"limit": 10})

    assert response.status_code == 200, response.text
    actors = [event["actor"] for event in response.json()["events"]]
    assert {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"} in actors
    assert CONSOLE_ACTOR in actors
