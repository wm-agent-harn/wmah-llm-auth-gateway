"""Model events and the provider of a call, read through `GET /admin/usage`.

Written straight to the stream, as in test_console_actor_schema.py: one row the response model
refuses fails the whole answer, so it has to take these before anything can write them.
"""

from __future__ import annotations

from redis import Redis

from llm_auth_gateway.usage import UsageEvent, UsageEventKind, UsageEventPhase, usage_stream_key

from tests.conftest import usage_events

ACTORS = [
    {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
    {"kind": "admin_ui", "id": "alice"},
    {"kind": "gateway_start", "id": "LAG_MODELS"},
]


def _append(raw_redis: Redis, key_prefix: str, *events: UsageEvent) -> None:
    for event in events:
        raw_redis.xadd(usage_stream_key(key_prefix), event.to_redis_fields())


def _outcome(correlation_id: str, provider: str | None) -> UsageEvent:
    return UsageEvent(
        correlation_id=correlation_id,
        route="/v1/chat/completions",
        phase=UsageEventPhase.OUTCOME,
        action="chat_completions",
        model="demo-small",
        provider=provider,
    )


def test_model_events_are_listed_and_filtered_with_their_actor_model_and_changes(
    app_client, raw_redis: Redis
) -> None:
    client, _upstream, settings = app_client
    changes = {"offered": [True, False]}
    _append(
        raw_redis,
        settings.redis_key_prefix,
        *(
            UsageEvent(
                event_kind=UsageEventKind.MODEL_LIFECYCLE,
                correlation_id="c1",
                route="/admin/models/stop",
                actor=actor,
                action="stop",
                model="demo-small",
                changes=changes,
            )
            for actor in ACTORS
        ),
        _outcome("c2", "azure"),
    )

    listed = usage_events(client, event_kind="model_lifecycle")

    assert [event["actor"] for event in listed] == ACTORS
    assert {event["event_kind"] for event in listed} == {"model_lifecycle"}
    assert {event["route"] for event in listed} == {"/admin/models/stop"}
    assert {event["model"] for event in listed} == {"demo-small"}
    assert [event["changes"] for event in listed] == [changes] * len(ACTORS)
    assert listed == usage_events(client, action="stop")
    assert len(usage_events(client)) == len(ACTORS) + 1


def test_a_call_names_its_provider_only_when_it_was_sent_to_one(
    app_client, raw_redis: Redis
) -> None:
    client, _upstream, settings = app_client
    _append(raw_redis, settings.redis_key_prefix, _outcome("sent", "azure"), _outcome("not", None))

    providers = {event["correlation_id"]: event["provider"] for event in usage_events(client)}

    assert providers == {"sent": "azure", "not": None}
