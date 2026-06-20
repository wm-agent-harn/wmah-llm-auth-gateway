from __future__ import annotations

import asyncio

from llm_auth_gateway.usage import (
    RedisUsageStore,
    UsageEvent,
    UsageEventKind,
    UsageEventPhase,
)


class FakeRedis:
    def __init__(self, entries: list[tuple[str, dict[str, str]]]) -> None:
        self._entries = entries

    async def xrange(self, _stream_key: str):
        return self._entries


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
