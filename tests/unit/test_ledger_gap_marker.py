"""The ledger reports its own gap once it can (#54, option B).

`#1` settled that a failed audit append must not fail the request whose mutation is already
committed, and the swallow-and-log that implemented it made the loss invisible: the event
existed only as a log line with no defined consumer. Option B keeps the swallow and adds the
missing half -- the loss is counted, and the count is reported into the ledger itself on the
next append that succeeds.

The fake here replaces REDIS, not the store, because the logic under test lives in
`RedisUsageStore`. A fake store would only assert that the tests' own stand-in counts.
"""

from __future__ import annotations

import asyncio

import pytest

from llm_auth_gateway.audit import append_console_lifecycle_event
from llm_auth_gateway.schemas import LedgerGapEvent, UsageListResponse
from llm_auth_gateway.usage import (
    RedisUsageStore,
    UsageEvent,
    UsageEventKind,
    _normalize_event,
)

ACTOR = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}


class FlakyRedis:
    """A stream that refuses the first `fail_first` writes, then works."""

    def __init__(self, fail_first: int = 0) -> None:
        self.fail_first = fail_first
        self.calls = 0
        self.entries: list[tuple[str, dict[str, str]]] = []

    async def xadd(self, _key: str, fields: dict[str, str]) -> str:
        self.calls += 1
        if self.fail_first > 0:
            self.fail_first -= 1
            raise RuntimeError("usage stream unavailable")
        entry_id = f"{1757289600000 + self.calls}-0"
        self.entries.append((entry_id, dict(fields)))
        return entry_id

    async def xrange(self, _key: str) -> list[tuple[str, dict[str, str]]]:
        return list(self.entries)


async def _emit(store: RedisUsageStore, action: str, username: str = "bob") -> None:
    await append_console_lifecycle_event(
        store,
        actor=ACTOR,
        action=action,
        route=f"/admin/console/users/{username}",
        correlation_id=f"c-{action}",
        username=username,
        team="wm-team",
    )


def test_a_lost_append_is_counted_and_reported_on_the_next_success() -> None:
    # No pytest-asyncio in this repo; every other test is sync. Driving the
    # coroutine here keeps that so rather than adding a plugin for four tests.
    async def body() -> None:
        redis = FlakyRedis(fail_first=2)
        store = RedisUsageStore(redis, "lagtest")

        await _emit(store, "create")
        await _emit(store, "reset")
        assert store.lost_event_count == 2, "both refusals have to be counted"
        assert redis.entries == [], "nothing reached the stream while it was refusing"

        await _emit(store, "delete")
        kinds = [fields["event_kind"] for _entry_id, fields in redis.entries]
        assert kinds == ["console_lifecycle", "ledger_gap"], kinds
        marker = redis.entries[-1][1]
        assert marker["lost_event_count"] == "2"
        assert marker["lost_window_start"], "the gap has to name when it opened"
        assert marker["route"] == store.stream_key
        assert marker["action"] == "gap"
        assert store.lost_event_count == 0, "a reported gap is no longer pending"


    asyncio.run(body())


def test_no_gap_means_no_marker() -> None:
    # No pytest-asyncio in this repo; every other test is sync. Driving the
    # coroutine here keeps that so rather than adding a plugin for four tests.
    async def body() -> None:
        """The mirror case. Without it, a marker emitted unconditionally would also pass above."""
        redis = FlakyRedis()
        store = RedisUsageStore(redis, "lagtest")

        await _emit(store, "create")
        assert [fields["event_kind"] for _entry_id, fields in redis.entries] == ["console_lifecycle"]
        assert redis.calls == 1, "a marker write would show up here as a second call"
        assert store.lost_event_count == 0


    asyncio.run(body())


def test_a_marker_that_cannot_be_written_leaves_the_gap_pending() -> None:
    # No pytest-asyncio in this repo; every other test is sync. Driving the
    # coroutine here keeps that so rather than adding a plugin for four tests.
    async def body() -> None:
        """Clearing the counter before the marker lands would turn one gap into a silent second.

        The stream refuses two writes: the lifecycle event, then the marker attempted right after
        the next event succeeds. The count must survive that and be reported later.
        """
        redis = FlakyRedis(fail_first=1)
        store = RedisUsageStore(redis, "lagtest")
        await _emit(store, "create")
        assert store.lost_event_count == 1

        # Next event succeeds, but the marker written straight after it does not.
        redis.fail_first = 0
        original_xadd = redis.xadd
        calls = {"n": 0}

        async def xadd_failing_the_marker(key: str, fields: dict[str, str]) -> str:
            calls["n"] += 1
            if fields["event_kind"] == "ledger_gap":
                raise RuntimeError("stream lost again")
            return await original_xadd(key, fields)

        redis.xadd = xadd_failing_the_marker  # type: ignore[method-assign]
        await _emit(store, "reset")
        assert store.lost_event_count == 1, "the gap is still unreported, so it is still pending"

        redis.xadd = original_xadd  # type: ignore[method-assign]
        await _emit(store, "delete")
        assert store.lost_event_count == 0
        assert redis.entries[-1][1]["lost_event_count"] == "1"


    asyncio.run(body())


def test_the_window_start_is_the_first_loss_not_the_last() -> None:
    # No pytest-asyncio in this repo; every other test is sync. Driving the
    # coroutine here keeps that so rather than adding a plugin for four tests.
    async def body() -> None:
        redis = FlakyRedis(fail_first=3)
        store = RedisUsageStore(redis, "lagtest")
        await _emit(store, "create")
        first_window = store._gap_window_start
        await _emit(store, "reset")
        await _emit(store, "delete")
        assert store._gap_window_start == first_window
        assert store.lost_event_count == 3


    asyncio.run(body())


def test_a_gap_event_requires_its_count_and_window() -> None:
    """The write-side invariant, so a marker cannot say "a gap happened" and nothing more."""
    with pytest.raises(ValueError, match="ledger gap events require"):
        UsageEvent(
            event_kind=UsageEventKind.LEDGER_GAP,
            correlation_id="c1",
            route="lagtest:usage:stream",
            action="gap",
        )
    with pytest.raises(ValueError, match="ledger gap events require"):
        UsageEvent(
            event_kind=UsageEventKind.LEDGER_GAP,
            correlation_id="c1",
            route="lagtest:usage:stream",
            action="gap",
            lost_event_count=2,
        )


def test_a_gap_marker_round_trips_through_the_response_model() -> None:
    """`/admin/usage` has to render the marker, or the report is unreadable where it matters.

    A gap marker needs its own normalizer branch, unlike `console_lifecycle`: it carries two
    fields no other kind has, so the lifecycle field set cannot stand in for it.
    """
    fields = UsageEvent(
        event_kind=UsageEventKind.LEDGER_GAP,
        correlation_id="c1",
        route="lagtest:usage:stream",
        action="gap",
        lost_event_count=7,
        lost_window_start="2026-09-09T00:00:00+00:00",
    ).to_redis_fields()

    normalized = _normalize_event("1757289600000-0", fields)
    (event,) = UsageListResponse.model_validate({"events": [normalized]}).events
    assert isinstance(event, LedgerGapEvent)
    assert event.lost_event_count == 7
    assert event.lost_window_start == "2026-09-09T00:00:00+00:00"
    assert event.actor is None and event.kid is None
    assert "status_after" not in event.model_dump()
