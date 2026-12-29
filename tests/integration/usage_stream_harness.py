"""Usage events as the stream holds them, for the tests of the console's usage (#129)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from redis import Redis

from llm_auth_gateway.usage import UsageEvent, UsageEventPhase

WROTE = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
         "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 200}}
READ = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
        "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 0}}


def day(days_ago: int) -> date:
    """Read when it is asked for: a run that collects its tests before a UTC midnight and runs
    them after it would count from yesterday."""
    return datetime.now(UTC).date() - timedelta(days=days_ago)


def noon(days_ago: int) -> datetime:
    return datetime.combine(day(days_ago), time(12), UTC)


def outcome(at: datetime, usage: dict[str, Any] | None = READ, **fields: Any) -> UsageEvent:
    """The outcome of a call answered with `usage`, by default one of alice's."""
    answered = {
        "kid": "kid-1", "owner": "alice", "team": "wm-team", "model": "demo-small",
        "provider": "alpha", "provider_status_code": 200, "result": "success",
    }
    return UsageEvent(
        correlation_id="c",
        route="/v1/chat/completions",
        phase=UsageEventPhase.OUTCOME,
        occurred_at=at.isoformat(),
        provider_usage=usage,
        **answered | fields,
    )


def entry_id(at: datetime) -> str:
    """The least id an entry added at `at` can have."""
    return str(int(at.timestamp() * 1000))


def add_events(
    redis: Redis, prefix: str, events: list[UsageEvent], *, added: datetime | None = None
) -> None:
    """Append `events`, each as if it was added when it occurred, or all of them at `added`.
    A stream takes them in the order of those times only."""
    pipeline = redis.pipeline()
    for event in events:
        at = added or datetime.fromisoformat(event.occurred_at)
        pipeline.xadd(f"{prefix}:usage:stream", event.to_redis_fields(), id=f"{entry_id(at)}-*")
    pipeline.execute()
