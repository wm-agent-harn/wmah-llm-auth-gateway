from __future__ import annotations

import asyncio

from llm_auth_gateway.usage import (
    QUERY_BATCH_SIZE,
    RedisUsageStore,
    UsageEvent,
    UsageEventKind,
    UsageEventPhase,
)


class FakeRedis:
    """XREVRANGE over fixed entries whose ids are `<n>-0`, oldest first."""

    def __init__(self, entries: list[tuple[str, dict[str, str]]]) -> None:
        self._entries = entries
        self.reads = 0

    async def xrevrange(self, _stream_key: str, max: str = "+", *, count: int):
        self.reads += 1
        newest_first = self._entries[::-1]
        if max != "+":
            assert max.startswith("("), "an inclusive bound would repeat the last entry read"
            before = int(max.removeprefix("(").partition("-")[0])
            newest_first = [
                entry for entry in newest_first if int(entry[0].partition("-")[0]) < before
            ]
        return newest_first[:count]


async def _query_with_mixed_feed() -> None:
    entries = [
        (
            "1-0",
            UsageEvent(
                correlation_id="corr-admin-issue",
                route="/admin/secrets",
                event_kind=UsageEventKind.ADMIN_LIFECYCLE,
                kid="lag_kid_issue",
                owner="alice",
                team="team-a",
                project="proj-a",
                actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
                action="issue",
                status_after="active",
                occurred_at="2026-06-20T00:00:00+00:00",
            ).to_redis_fields(),
        ),
        (
            "2-0",
            UsageEvent(
                correlation_id="corr-proxy-attempt",
                route="/v1/chat/completions",
                event_kind=UsageEventKind.PROXY_USAGE,
                phase=UsageEventPhase.ATTEMPT,
                kid="lag_kid_issue",
                owner="alice",
                team="team-a",
                project="proj-a",
                action="chat_completions",
                model="gpt-test",
                occurred_at="2026-06-20T00:00:01+00:00",
            ).to_redis_fields(),
        ),
        (
            "3-0",
            UsageEvent(
                correlation_id="corr-proxy-outcome",
                route="/v1/chat/completions",
                event_kind=UsageEventKind.PROXY_USAGE,
                phase=UsageEventPhase.OUTCOME,
                kid="lag_kid_issue",
                owner="alice",
                team="team-a",
                project="proj-a",
                action="chat_completions",
                model="gpt-test",
                result="provider_error",
                http_status=401,
                provider_status_code=401,
                occurred_at="2026-06-20T00:00:02+00:00",
            ).to_redis_fields(),
        ),
        (
            "4-0",
            UsageEvent(
                correlation_id="corr-admin-revoke",
                route="/admin/secrets/lag_kid_issue/revoke",
                event_kind=UsageEventKind.ADMIN_LIFECYCLE,
                kid="lag_kid_issue",
                owner="alice",
                team="team-a",
                project="proj-a",
                actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
                action="revoke",
                status_after="revoked",
                occurred_at="2026-06-20T00:00:03+00:00",
            ).to_redis_fields(),
        ),
    ]
    store = RedisUsageStore(FakeRedis(entries), "lagtest")

    chat_events = await store.query(action="chat_completions")
    assert [(event["event_kind"], event["action"], event.get("phase")) for event in chat_events] == [
        ("proxy_usage", "chat_completions", "attempt"),
        ("proxy_usage", "chat_completions", "outcome"),
    ]

    issue_events = await store.query(action="issue")
    assert [(event["event_kind"], event["action"]) for event in issue_events] == [
        ("admin_lifecycle", "issue"),
    ]

    mismatch_events = await store.query(event_kind="admin_lifecycle", action="chat_completions")
    assert mismatch_events == []

    unknown_action_events = await store.query(action="unknown-action")
    assert unknown_action_events == []


def test_query_filters_action_across_mixed_feed() -> None:
    asyncio.run(_query_with_mixed_feed())


def test_a_query_by_correlation_id_returns_that_requests_events_alone() -> None:
    def entry(number: int, correlation_id: str, phase: UsageEventPhase):
        event = UsageEvent(correlation_id=correlation_id, route="/v1/responses", phase=phase, kid="k")
        return f"{number}-0", event.to_redis_fields()

    attempt, outcome = UsageEventPhase.ATTEMPT, UsageEventPhase.OUTCOME
    entries = [
        entry(1, "asked", attempt),
        entry(2, "other", attempt),
        entry(3, "asked", outcome),
        entry(4, "other", outcome),
    ]
    store = RedisUsageStore(FakeRedis(entries), "lagtest")

    def found(**filters: str) -> list[object]:
        return [event["id"] for event in asyncio.run(store.query(**filters))]

    assert found(correlation_id="asked") == ["1-0", "3-0"]
    assert found(correlation_id="asked", kid="another") == found(correlation_id="ask") == []


def _attempts(count: int) -> list[tuple[str, dict[str, str]]]:
    fields = UsageEvent(
        correlation_id="corr",
        route="/v1/chat/completions",
        phase=UsageEventPhase.ATTEMPT,
        kid="lag_kid",
    ).to_redis_fields()
    return [(f"{number}-0", fields) for number in range(1, count + 1)]


def test_a_query_stops_reading_once_it_has_the_newest_limit_matches() -> None:
    redis = FakeRedis(_attempts(3 * QUERY_BATCH_SIZE))
    newest = 3 * QUERY_BATCH_SIZE

    events = asyncio.run(RedisUsageStore(redis, "lagtest").query(limit=2))

    assert [event["id"] for event in events] == [f"{newest - 1}-0", f"{newest}-0"]
    assert redis.reads == 1


def test_a_query_with_no_match_ends_at_the_start_of_the_stream() -> None:
    # A whole number of batches: only an empty read tells that the stream has ended.
    redis = FakeRedis(_attempts(2 * QUERY_BATCH_SIZE))

    events = asyncio.run(RedisUsageStore(redis, "lagtest").query(kid="unknown"))

    assert events == []
    assert redis.reads == 3
