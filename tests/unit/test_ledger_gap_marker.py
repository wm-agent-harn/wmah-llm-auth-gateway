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

def _lost_event(action: str = "create") -> UsageEvent:
    return UsageEvent(
        event_kind=UsageEventKind.CONSOLE_LIFECYCLE,
        correlation_id=f"lost-{action}",
        route="/admin/console/users/ghost",
        owner="ghost",
        team="wm-team",
        actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
        action=action,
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
        # A real round trip suspends here. Without this yield `asyncio.gather` below runs
        # each append to completion in turn and the race cannot happen at all.
        await asyncio.sleep(0)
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


def test_a_recovery_reports_the_gap_once_even_when_appends_finish_together() -> None:
    """The state this feature is built for is also the one that races it.

    Redis coming back lets every queued request's append succeed at the same moment, and each
    of them runs the flush. The count is read before an `await` and settled after it, so with
    no lock every one of them reports the whole backlog. Measured on this code before the
    fix: three markers, each claiming 3, nine events reported for three lost.

    This is the axis the twenty-mutation battery could not reach. No single-task mutation
    creates the condition, and before this test no file under `tests/` drove concurrent
    appends at all -- so the gap in coverage was invisible from inside the battery.
    """

    async def body() -> None:
        redis = FlakyRedis(fail_first=3)
        store = RedisUsageStore(redis, "lagtest")
        for action in ("create", "reset", "delete"):
            await _emit(store, action)
        assert store.lost_event_count == 3

        await asyncio.gather(*(_emit(store, "create", f"user{i}") for i in range(3)))

        markers = [fields for _entry, fields in redis.entries if fields["event_kind"] == "ledger_gap"]
        assert len(markers) == 1, f"a gap is reported once; got {len(markers)} markers"
        assert markers[0]["lost_event_count"] == "3"
        assert store.lost_event_count == 0

    asyncio.run(body())


def test_a_loss_arriving_while_the_marker_is_in_flight_stays_pending() -> None:
    """Deduct what was reported; never zero.

    A loss recorded during the marker's own write is not counted in that marker, so clearing
    the counter afterwards erases it -- silently, with the process still alive. That is a
    wider hole than the one `record_loss` documents, which is bounded by "if this process
    dies first", and it is the same silent loss `#54` exists to end.
    """

    async def body() -> None:
        redis = FlakyRedis(fail_first=2)
        store = RedisUsageStore(redis, "lagtest")
        await _emit(store, "create")
        await _emit(store, "reset")
        assert store.lost_event_count == 2

        original_xadd = redis.xadd

        async def xadd_with_a_late_loss(key: str, fields: dict[str, str]) -> str:
            if fields["event_kind"] == "ledger_gap":
                # A third event is refused while this very marker is being written.
                store.record_loss(_lost_event("delete"))
            return await original_xadd(key, fields)

        redis.xadd = xadd_with_a_late_loss  # type: ignore[method-assign]
        await _emit(store, "delete")

        assert store.lost_event_count == 1, "the late loss is unreported, so still pending"
        reported = [
            fields["lost_event_count"]
            for _entry, fields in redis.entries
            if fields["event_kind"] == "ledger_gap"
        ]
        assert reported == ["2"], reported

        redis.xadd = original_xadd  # type: ignore[method-assign]
        await _emit(store, "create", "later")
        reported = [
            fields["lost_event_count"]
            for _entry, fields in redis.entries
            if fields["event_kind"] == "ledger_gap"
        ]
        assert reported == ["2", "1"], "the leftover is reported in its own marker"
        assert store.lost_event_count == 0


    asyncio.run(body())
