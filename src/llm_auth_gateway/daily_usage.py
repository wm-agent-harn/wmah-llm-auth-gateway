"""What each person's keys used on each UTC day, for the console (#129).

A person asks about a month, and the usage stream holds about a week: the sink of the audit
database trims it. So the gateway reads its own stream and keeps the sums of every day in Redis:

`{prefix}:usage:daily:{team}:{owner}:{day}`   one hash per person and day, a field per count
`{prefix}:usage:daily:state`                  how far the stream was read, and since when nothing
                                              is missing from the sums

Tokens are kept and amounts are not: they are worked out when they are shown, so a price that is
corrected corrects the past.

Counting is no part of answering a request. It runs when somebody asks and every hour (app.py);
when it fails, what it did not count is still in the stream for the next time.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import NamedTuple
from urllib.parse import quote

from redis.asyncio import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import WatchError

from llm_auth_gateway.cost import TOTAL_TOKENS_MAX, counted_tokens, total_tokens
from llm_auth_gateway.openai_errors import UPSTREAM_TIMEOUT
from llm_auth_gateway.usage import (
    QUERY_BATCH_SIZE,
    UsageEventKind,
    UsageEventPhase,
    usage_stream_key,
)
from llm_auth_gateway.wire_json import read_json

# The longest period the console shows is 30 days, today among them.
KEPT = timedelta(days=31)
# How often in a row a transaction may fail while nobody gets any further.
TRIES = 5

_LOGGER = logging.getLogger("llm_auth_gateway.audit")


class DayUse(NamedTuple):
    """What one key used of one model on one day. Either every request in `counts` that was
    measured wrote to the provider's cache, or none did."""

    day: date
    kid: str
    model: str
    counts: Counter[str]


class RedisDailyUsage:
    def __init__(self, redis: Redis, key_prefix: str) -> None:
        self._redis = redis
        self._stream_key = usage_stream_key(key_prefix)
        self._prefix = f"{key_prefix}:usage:daily"
        # One count at a time: each of several at once would read the same events.
        self._lock = asyncio.Lock()

    @property
    def state_key(self) -> str:
        return f"{self._prefix}:state"

    def day_key(self, team: str, owner: str, day: date) -> str:
        return f"{self._prefix}:{quote(team, safe='')}:{quote(owner, safe='')}:{day}"

    async def count_new(self) -> None:
        """Add what the stream gained since the last time to the sums of its days."""
        async with self._lock:
            more, reached, failed = True, None, 0
            while more:
                try:
                    more = await self._count_batch()
                except WatchError as exc:
                    # Another process counted these first, or the connection went away without
                    # saying whether they were stored. The state says which.
                    before, reached = reached, await self._redis.hget(self.state_key, "last")
                    failed = failed + 1 if reached == before else 1
                    if failed == TRIES:
                        raise RedisConnectionError("lost in every transaction") from exc

    async def _count_batch(self) -> bool:
        """Count the next QUERY_BATCH_SIZE entries. True when there may be more.

        The sums and the state that says they are in go into one transaction, which does not
        happen when the state has changed: an entry is counted once, or not yet."""
        async with self._redis.pipeline(transaction=True) as pipe:
            await pipe.watch(self.state_key)
            if not await pipe.exists(self._stream_key):
                return False
            state = await pipe.hgetall(self.state_key)
            stream = await pipe.xinfo_stream(self._stream_key)
            end, added = stream["last-generated-id"], stream["entries-added"]
            if (state.get("last"), state.get("read")) == (end, str(added)):
                # Nothing new. Writing that down would fail another process's transaction.
                return False
            if not state:
                start = datetime.now(UTC) - KEPT
                first_left = await self._first_left(pipe)
                state = {
                    "last": f"{int(start.timestamp() * 1000)}-0",
                    # Also when nothing was trimmed: the stream may be new because Redis was lost.
                    "since": max(first_left, start).isoformat(),
                }
                if first_left > start:
                    state["read"] = added - stream["length"]
            entries = await pipe.xrange(
                self._stream_key, min=f"({state['last']}", max=end, count=QUERY_BATCH_SIZE
            )
            more = len(entries) == QUERY_BATCH_SIZE
            state["last"] = entries[-1][0] if more else end
            # How many entries the stream had been given by `last`. Redis goes on counting them
            # (`entries-added`) when they are trimmed, so a difference at the end means that some
            # were gone before they were read, or that the stream is another one. While a first
            # count skips entries older than KEPT there is no `read`: nothing says how many
            # those are.
            read = int(state["read"]) + len(entries) if "read" in state else None
            gap = not more and read not in (None, added)
            if gap:
                state["since"] = (await self._first_left(pipe)).isoformat()
            if not more:
                state["read"] = added
            elif read is not None:
                state["read"] = read

            days: dict[tuple[str, str, date], Counter[str]] = {}
            for _entry_id, fields in entries:
                if (counted := _counted(fields)) is not None:
                    key, counts = counted
                    days.setdefault(key, Counter()).update(counts)
            sums: dict[tuple[str, str, date], dict[str, int]] = {}
            for key, counts in days.items():
                before = await pipe.hmget(self.day_key(*key), list(counts))
                # Not HINCRBY, which fails past TOTAL_TOKENS_MAX: a provider may answer any total.
                sums[key] = {
                    name: min(int(stored or 0) + counts[name], TOTAL_TOKENS_MAX)
                    for name, stored in zip(counts, before, strict=True)
                }

            pipe.multi()
            for key, counts in sums.items():
                pipe.hset(self.day_key(*key), mapping=counts)
                started = datetime.combine(key[2], time(0), UTC)
                pipe.expireat(
                    self.day_key(*key), int(started.timestamp() + KEPT.total_seconds())
                )
            pipe.hset(self.state_key, mapping=state)
            await pipe.execute()
        if gap:
            _LOGGER.warning(
                "lag_daily_usage_gap: events left the stream before they were counted. The "
                "console's usage starts at %s",
                state["since"],
            )
        return more

    async def _first_left(self, pipe: Pipeline) -> datetime:
        """When the oldest entry the stream still has was added, or now when it has none."""
        entries = await pipe.xrange(self._stream_key, count=1)
        if not entries:
            return datetime.now(UTC)
        return datetime.fromtimestamp(int(entries[0][0].partition("-")[0]) / 1000, UTC)

    async def between(
        self, *, team: str, owner: str, first: date, last: date
    ) -> tuple[date | None, list[DayUse]]:
        """What the keys of one person used on the days from `first` to `last`, and the day the
        sums begin on when that is one of them. They begin during that day, not at its start."""
        since = await self._redis.hget(self.state_key, "since")
        counted_from = None
        if since is not None and (begun := datetime.fromisoformat(since).date()) >= first:
            first = counted_from = begun
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        pipe = self._redis.pipeline(transaction=False)
        for day in days:
            pipe.hgetall(self.day_key(team, owner, day))
        used: list[DayUse] = []
        for day, stored in zip(days, await pipe.execute(), strict=True):
            groups: dict[tuple[str, ...], Counter[str]] = {}
            for name, value in stored.items():
                # From both ends: a model's name may have a bar in it.
                kid, _, rest = name.partition("|")
                model, wrote, count = rest.rsplit("|", 2)
                groups.setdefault((kid, model, wrote), Counter())[count] = int(value)
            used += [DayUse(day, kid, model, counts) for (kid, model, _), counts in groups.items()]
        return counted_from, used


def _counted(
    fields: Mapping[str, str],
) -> tuple[tuple[str, str, date], dict[str, int]] | None:
    """The person and day an entry counts for, and what it adds; None when it counts for nobody.

    A refused key's request does not count: its owner is the owner of the kid it claimed, so
    anybody could add to another person's requests."""
    if (
        fields.get("event_kind") != UsageEventKind.PROXY_USAGE
        or fields.get("phase") != UsageEventPhase.OUTCOME
        or fields.get("result") == "auth_failure"
    ):
        return None
    try:
        day = datetime.fromisoformat(fields["occurred_at"]).astimezone(UTC).date()
        person = (fields["team"], fields["owner"], day)
        kid = fields["kid"]
        usage = read_json(fields.get("provider_usage") or "{}")
        tokens = counted_tokens(usage)
        counts = {"requests": 1, "total_tokens": total_tokens(usage)}
        answered = int(fields.get("provider_status_code") or 400) < 400
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        # Nothing the gateway writes. It must not hold up what comes after it.
        return None
    if tokens is not None:
        counts |= {"measured": 1, **tokens}
    elif answered or fields.get("result") == UPSTREAM_TIMEOUT:
        counts["unmeasured"] = 1
    wrote = int(tokens is not None and tokens["cache_write"] > 0)
    # Only a model a provider was asked for: any other name is whatever the caller made up, and
    # each one would be a field.
    asked = "provider" in fields or "provider_usage" in fields
    model = fields.get("model", "") if asked else ""
    return person, {f"{kid}|{model}|{wrote}|{name}": n for name, n in counts.items() if n}
