"""How the gateway counts its own usage stream into days (#129), against a real Redis: each event
once, whoever counts and whatever fails, and what left the stream uncounted is noticed.

One test demotes that Redis, which changes the whole server. So this module, like
test_console_no_store.py, always runs on a Redis this run started itself.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time as clock
from collections import Counter
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
import redis.asyncio as redis_async
from fastapi.testclient import TestClient
from redis import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ReadOnlyError, WatchError

import llm_auth_gateway.app as app_module
from llm_auth_gateway import daily_usage
from llm_auth_gateway.app import create_app
from llm_auth_gateway.cost import TOTAL_TOKENS_MAX
from llm_auth_gateway.daily_usage import RedisDailyUsage
from llm_auth_gateway.redis_master import MasterAwareRedis
from llm_auth_gateway.usage import QUERY_BATCH_SIZE
from tests.conftest import (
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    make_settings,
)
from tests.integration.test_console_no_store import _demoted
from tests.integration.usage_stream_harness import (
    READ,
    add_events,
    day,
    entry_id,
    noon,
    outcome,
)

GAP_WARNING = "lag_daily_usage_gap"
FAILED_WARNING = "lag_daily_usage_failed"


@pytest.fixture(scope="module")
def redis_url(redis_container_url: str) -> str:
    return redis_container_url


@pytest.fixture
def stream(raw_redis: Redis, redis_key_prefix: str) -> str:
    return f"{redis_key_prefix}:usage:stream"


@pytest.fixture
def add(raw_redis: Redis, redis_key_prefix: str):
    return lambda *events, **options: add_events(
        raw_redis, redis_key_prefix, list(events), **options
    )


@pytest.fixture
def run(redis_url: str, redis_key_prefix: str) -> Callable[..., Any]:
    """Runs `use(counter, ...)` with counters that share nothing but Redis, as processes do."""

    def _run(use: Callable[..., Awaitable[Any]], counters: int = 1) -> Any:
        async def body() -> Any:
            clients = [
                redis_async.from_url(redis_url, decode_responses=True) for _ in range(counters)
            ]
            try:
                return await use(*(RedisDailyUsage(client, redis_key_prefix) for client in clients))
            finally:
                for client in clients:
                    await client.aclose()

        return asyncio.run(body())

    return _run


@pytest.fixture
def count(run) -> Callable[[], None]:
    return lambda: run(lambda counter: counter.count_new())


@pytest.fixture
def used(run) -> Callable[..., tuple[date | None, dict[tuple[int, str], int]]]:
    """Where alice's last 30 days begin, when that is later, and her requests by (days ago, kid)."""

    def _used() -> tuple[date | None, dict[tuple[int, str], int]]:
        begun, days = run(
            lambda counter: counter.between(
                team="wm-team", owner="alice", first=day(29), last=day(0)
            )
        )
        requests: Counter[tuple[int, str]] = Counter()
        for use in days:
            requests[(day(0) - use.day).days, use.kid] += use.counts["requests"]
        return begun, dict(requests)

    return _used


def _trim(redis: Redis, stream: str, days_ago: int) -> None:
    """Drop what was added before noon that many days ago, as the audit sink trims the stream."""
    redis.xtrim(stream, minid=entry_id(noon(days_ago)), approximate=False)


def _stored(redis: Redis, prefix: str) -> dict[str, dict[str, str]]:
    return {key: redis.hgetall(key) for key in redis.scan_iter(f"{prefix}:usage:daily:*")}


# --- once each --------------------------------------------------------------------------------


def test_counted_by_many_at_once_each_event_counts_once(
    run, used, add, monkeypatch: pytest.MonkeyPatch
) -> None:
    events = 2 * QUERY_BATCH_SIZE + 200
    add(*(outcome(noon(2)) for _ in range(events)))
    batch, running, most = RedisDailyUsage._count_batch, Counter(), Counter()

    async def watched(self: RedisDailyUsage) -> bool:
        running[id(self)] += 1
        most[id(self)] = max(most[id(self)], running[id(self)])
        try:
            return await batch(self)
        finally:
            running[id(self)] -= 1

    monkeypatch.setattr(RedisDailyUsage, "_count_batch", watched)

    async def all_at_once(*counters: RedisDailyUsage) -> None:
        await asyncio.gather(*(counter.count_new() for counter in counters for _ in range(8)))

    run(all_at_once, counters=3)

    assert used() == (day(2), {(2, "kid-1"): events})
    # In one process they take turns instead of each reading the same events.
    assert set(most.values()) == {1}


def test_what_another_process_counted_in_between_is_not_counted_again(
    run, used, add, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(outcome(noon(2)), outcome(noon(2)))
    read_sums, others = Pipeline.hmget, []

    async def after_the_other(self: Pipeline, *args: Any) -> Any:
        # The entries are read by now, and nothing of them is stored.
        if others:
            await others.pop().count_new()
        return await read_sums(self, *args)

    monkeypatch.setattr(Pipeline, "hmget", after_the_other)

    async def one_overtakes(counter: RedisDailyUsage, other: RedisDailyUsage) -> None:
        others.append(other)
        await counter.count_new()

    run(one_overtakes, counters=2)

    assert others == []
    assert used() == (day(2), {(2, "kid-1"): 2})


def test_a_count_that_others_overtake_again_and_again_goes_on(
    run, used, add, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(outcome(noon(2)))
    times = 3 * daily_usage.TRIES
    read_sums, others, overtaken = Pipeline.hmget, [], []

    async def after_the_other(self: Pipeline, *args: Any) -> Any:
        if others and len(overtaken) < times:
            other = others.pop()
            await other.count_new()
            others.append(other)
            overtaken.append(None)
            add(outcome(noon(1)))
        return await read_sums(self, *args)

    monkeypatch.setattr(Pipeline, "hmget", after_the_other)

    async def always_late(counter: RedisDailyUsage, other: RedisDailyUsage) -> None:
        others.append(other)
        await counter.count_new()

    run(always_late, counters=2)

    assert len(overtaken) == times
    assert used() == (day(2), {(2, "kid-1"): 1, (1, "kid-1"): times})


def test_a_count_with_nothing_new_writes_nothing(
    count, used, add, redis_url: str, redis_container_url: str
) -> None:
    add(outcome(noon(2)))
    count()

    # A Redis that takes no writes. One would also fail the transaction of another process.
    with _demoted(redis_url, started=redis_container_url):
        count()

    assert used() == (day(2), {(2, "kid-1"): 1})


def test_what_does_not_count_holds_up_nothing_behind_it(
    count, used, add, raw_redis: Redis, stream: str, redis_key_prefix: str
) -> None:
    refused = {"result": "auth_failure", "usage": None, "provider": None,
               "provider_status_code": None}
    add(*(outcome(noon(3), **refused) for _ in range(QUERY_BATCH_SIZE + 100)))
    whole = outcome(noon(3), kid="broken").to_redis_fields()
    for change in (
        {"occurred_at": "yesterday"},
        {"occurred_at": "0001-01-01T00:00:00+09:00"},
        {"provider_usage": "{"},
        {"provider_usage": "[1]"},
        {"provider_usage": '{"total_tokens": 1e999}'},
        {"provider_status_code": "OK"},
    ):
        raw_redis.xadd(stream, whole | change, id=f"{entry_id(noon(3))}-*")
    for missing in ("owner", "team", "kid", "occurred_at"):
        rest = {name: value for name, value in whole.items() if name != missing}
        raw_redis.xadd(stream, rest, id=f"{entry_id(noon(3))}-*")
    raw_redis.xadd(stream, {"unlike": "any event"}, id=f"{entry_id(noon(3))}-*")
    attempt = whole | {"phase": "attempt", "event_type": "attempt"}
    raw_redis.xadd(stream, attempt, id=f"{entry_id(noon(3))}-*")
    add(outcome(noon(3)))

    count()

    assert used() == (day(3), {(3, "kid-1"): 1})
    # And for nobody else either.
    assert len(_stored(raw_redis, redis_key_prefix)) == 2


def test_a_day_keeps_each_key_and_model_apart_until_31_days_later(
    count, run, add, raw_redis: Redis, redis_key_prefix: str
) -> None:
    add(
        outcome(noon(4), model="demo|small|1", owner="a:b/c", team="팀 1"),
        outcome(noon(4), model="demo|small|1", owner="a:b/c", team="팀 1", kid="kid-2"),
        # Of before events named the provider: that it answered says that it was asked.
        outcome(noon(4), model="older", owner="a:b/c", team="팀 1", provider=None),
        # Asked for by the caller, and by nobody of a provider.
        outcome(noon(4), None, model="made-up", owner="a:b/c", team="팀 1", provider=None,
                provider_status_code=None, result="model_not_found"),
    )

    count()

    _begun, days = run(
        lambda counter: counter.between(team="팀 1", owner="a:b/c", first=day(5), last=day(3))
    )
    measured = {"requests": 1, "total_tokens": 1050, "measured": 1, "input": 1000,
                "cached_input": 300, "output": 50}
    assert sorted((use.day, use.kid, use.model, dict(use.counts)) for use in days) == [
        (day(4), "kid-1", "", {"requests": 1}),
        (day(4), "kid-1", "demo|small|1", measured),
        (day(4), "kid-1", "older", measured),
        (day(4), "kid-2", "demo|small|1", measured),
    ]
    (key,) = raw_redis.keys(f"{redis_key_prefix}:usage:daily:*{day(4)}")
    assert key == f"{redis_key_prefix}:usage:daily:%ED%8C%80%201:a%3Ab%2Fc:{day(4)}"
    kept_until = datetime.combine(day(4) + timedelta(days=31), time(0), UTC)
    assert raw_redis.expiretime(key) == int(kept_until.timestamp())


def test_totals_no_integer_holds_stop_at_the_largest(count, run, add) -> None:
    huge = READ | {"total_tokens": TOTAL_TOKENS_MAX}
    for _ in range(2):
        add(outcome(noon(0), huge), outcome(noon(0), huge))
        count()

    _begun, (use,) = run(
        lambda counter: counter.between(team="wm-team", owner="alice", first=day(0), last=day(0))
    )

    assert (use.counts["requests"], use.counts["total_tokens"]) == (4, TOTAL_TOKENS_MAX)


# --- when it fails ----------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["demoted", "disconnected"])
def test_a_count_that_fails_changes_nothing_and_the_next_one_has_it_all(
    failure: str,
    run,
    count,
    used,
    add,
    raw_redis: Redis,
    redis_key_prefix: str,
    redis_url: str,
    redis_container_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add(outcome(noon(5)))
    count()
    add(*(outcome(noon(ago)) for ago in (4, 3)))
    before = _stored(raw_redis, redis_key_prefix)

    if failure == "demoted":
        with _demoted(redis_url, started=redis_container_url), pytest.raises(ReadOnlyError):
            count()
    else:
        async def gone(self: Pipeline, *_args: Any) -> None:
            raise RedisConnectionError("gone")

        with monkeypatch.context() as patched, pytest.raises(RedisConnectionError):
            patched.setattr(Pipeline, "execute", gone)
            count()

    assert _stored(raw_redis, redis_key_prefix) == before
    count()
    assert used() == (day(5), {(5, "kid-1"): 1, (4, "kid-1"): 1, (3, "kid-1"): 1})


def test_a_connection_lost_with_the_answer_counts_nothing_twice(
    count, used, add, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(outcome(noon(5)))
    execute, lost = Pipeline.execute, []

    async def stored_but_unanswered(self: Pipeline, *args: Any) -> Any:
        answer = await execute(self, *args)
        if not lost:
            lost.append(answer)
            # What redis-py makes of a connection that goes away in a watched transaction.
            raise WatchError("A ConnectionError occurred while watching one or more keys")
        return answer

    monkeypatch.setattr(Pipeline, "execute", stored_but_unanswered)

    count()

    assert len(lost) == 1
    assert used() == (day(5), {(5, "kid-1"): 1})


@pytest.mark.parametrize("counted", [False, True], ids=["the first count", "a later count"])
def test_a_connection_that_is_lost_every_time_ends_the_count(
    counted: bool, count, used, add, monkeypatch: pytest.MonkeyPatch
) -> None:
    add(outcome(noon(5)))
    if counted:
        count()
        add(outcome(noon(4)))
    tries: list[None] = []

    async def never(self: Pipeline, *_args: Any, **_options: Any) -> None:
        tries.append(None)
        raise WatchError("A ConnectionError occurred while watching one or more keys")

    # As a lost connection, which a failover may explain.
    with monkeypatch.context() as patched, pytest.raises(RedisConnectionError):
        patched.setattr(Pipeline, "xrange", never)
        count()

    assert len(tries) == daily_usage.TRIES
    count()
    assert used() == (day(5), {(5, "kid-1"): 1} | ({(4, "kid-1"): 1} if counted else {}))


# --- what left the stream ---------------------------------------------------------------------


def test_what_was_counted_stays_when_the_stream_is_trimmed(
    count, used, add, raw_redis: Redis, stream: str, caplog: pytest.LogCaptureFixture
) -> None:
    # Older than the days that are kept: skipped, and how many of them is not known.
    add(outcome(noon(40)), outcome(noon(35)))
    raw_redis.xadd(stream, outcome(noon(19)).to_redis_fields(), id=f"{entry_id(noon(35))}-*")
    add(outcome(noon(20)), outcome(noon(6)))
    count()
    _trim(raw_redis, stream, 10)
    add(outcome(noon(2)))
    count()
    _trim(raw_redis, stream, -1)

    with caplog.at_level(logging.WARNING):
        count()

    assert used() == (None, {(20, "kid-1"): 1, (6, "kid-1"): 1, (2, "kid-1"): 1})
    assert GAP_WARNING not in caplog.text
    assert raw_redis.keys(f"{stream.removesuffix('stream')}daily:*{day(35)}") == []


@pytest.mark.parametrize("left", ["some", "none", "another stream"])
def test_events_trimmed_before_they_were_counted_move_the_start(
    left: str, count, used, add, raw_redis: Redis, stream: str, caplog: pytest.LogCaptureFixture
) -> None:
    add(outcome(noon(20)), outcome(noon(12)))
    count()
    add(outcome(noon(8)), outcome(noon(5), kid="kid-2"), outcome(noon(4)))
    if left == "some":
        _trim(raw_redis, stream, 6)
    elif left == "none":
        _trim(raw_redis, stream, -1)
    else:
        # As many entries as were ever read, and not one of them the same.
        raw_redis.delete(stream)
        add(outcome(noon(5), kid="kid-2"), outcome(noon(4)))

    with caplog.at_level(logging.WARNING):
        count()
        begun, requests = used()

    if left == "none":
        assert (begun, requests) == (datetime.now(UTC).date(), {})
    else:
        # Nothing of before: an earlier day would look like one with little use.
        assert (begun, requests) == (day(5), {(5, "kid-2"): 1, (4, "kid-1"): 1})
        assert f"starts at {noon(5).isoformat()}" in caplog.text
    assert caplog.text.count(GAP_WARNING) == 1
    # Once said, it is settled.
    count()
    assert used() == (begun, requests)
    assert caplog.text.count(GAP_WARNING) == 1


def test_a_stream_trimmed_before_the_first_count_begins_where_it_does(
    count, run, used, add, raw_redis: Redis, stream: str
) -> None:
    add(*(outcome(noon(ago)) for ago in (9, 8, 7)))
    _trim(raw_redis, stream, 8)

    count()

    assert used() == (day(8), {(8, "kid-1"): 1, (7, "kid-1"): 1})
    # Of that day only a part was counted, so a period that starts with it says so as well.
    for first, begun in ((day(9), day(8)), (day(8), day(8)), (day(7), None)):
        assert run(
            lambda counter, first=first: counter.between(
                team="wm-team", owner="alice", first=first, last=day(0)
            )
        )[0] == begun


@pytest.mark.parametrize("lost", [False, True], ids=["nothing lost", "one lost"])
@pytest.mark.parametrize("first", [True, False], ids=["the first count", "a later count"])
def test_a_trim_in_the_middle_of_a_count_is_told_from_a_loss(
    first: bool, lost: bool, run, count, used, add, raw_redis: Redis, stream: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(daily_usage, "QUERY_BATCH_SIZE", 2)
    if not first:
        add(outcome(noon(9)))
        count()
    add(*(outcome(noon(ago)) for ago in (8, 7, 6, 5, 4)))

    async def interrupted(counter: RedisDailyUsage) -> None:
        assert await counter._count_batch() is True

    run(interrupted)  # 8 and 7
    _trim(raw_redis, stream, 6)
    run(interrupted)  # 6 and 5
    every = {(ago, "kid-1"): 1 for ago in ((8, 7, 6, 5, 4) if first else (9, 8, 7, 6, 5, 4))}
    add(outcome(noon(3)), outcome(noon(2)))
    if lost:
        _trim(raw_redis, stream, 3)  # 4 was never read.
    count()
    rest = {(3, "kid-1"): 1, (2, "kid-1"): 1}
    assert used() == ((day(3), rest) if lost else (day(8 if first else 9), every | rest))


# --- while the gateway runs -------------------------------------------------------------------


@pytest.fixture
def start(redis_url: str, redis_key_prefix: str, capture_upstream):
    """A gateway on what Redis already holds, which make_client's clears first."""
    return lambda: TestClient(
        create_app(
            make_settings(
                redis_url=redis_url,
                redis_key_prefix=redis_key_prefix,
                provider_base_url=capture_upstream.base_url,
            )
        ),
        base_url="https://testserver",
    )


def _until(condition: Callable[[], Any], what: str) -> None:
    deadline = clock.monotonic() + 5
    while not condition():
        assert clock.monotonic() < deadline, what
        clock.sleep(0.02)


def test_the_gateway_counts_when_it_starts_with_no_console_open(
    start, used, add, raw_redis: Redis, redis_key_prefix: str
) -> None:
    add(outcome(noon(1)))

    with start():
        _until(
            lambda: raw_redis.exists(f"{redis_key_prefix}:usage:daily:state"), "it never counted"
        )

    assert used() == (day(1), {(1, "kid-1"): 1})


def test_a_count_that_always_fails_leaves_the_calls_alone(
    start, raw_redis: Redis, redis_key_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    entry = {"name": "local-model", "provider": "alpha", "provider_model": "local-model",
             "prices": [], "offered": True, "features": None, "revision": 1}
    raw_redis.hset(f"{redis_key_prefix}:models", "local-model", json.dumps(entry))
    raw_redis.set(f"{redis_key_prefix}:usage:daily:state", "no hash")
    raw_redis.xadd(f"{redis_key_prefix}:usage:stream", outcome(noon(1)).to_redis_fields())

    with caplog.at_level(logging.WARNING), start() as client:
        _until(lambda: FAILED_WARNING in caplog.text, "it never failed")
        secret = issue_gateway_secret(client)["secret"]
        answers = [
            client.post(
                "/v1/chat/completions", headers=gateway_headers(secret), json=chat_payload()
            )
            for _ in range(2)
        ]

    assert [answer.status_code for answer in answers] == [200, 200]
    assert f"{FAILED_WARNING}: ResponseError" in caplog.text


def test_counting_ends_before_redis_is_closed(start, monkeypatch: pytest.MonkeyPatch) -> None:
    ended: list[str] = []
    close = MasterAwareRedis.aclose

    async def endless(_self: RedisDailyUsage) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            # Long enough for a Redis that is not waiting for this to be closed first.
            await asyncio.sleep(0.05)
            ended.append("count")

    async def closing(self: MasterAwareRedis) -> None:
        ended.append("redis")
        await close(self)

    monkeypatch.setattr(RedisDailyUsage, "count_new", endless)
    monkeypatch.setattr(MasterAwareRedis, "aclose", closing)

    with start() as client:
        assert client.get("/healthz").status_code == 200

    assert ended == ["count", "redis"]


def test_a_count_that_does_not_end_keeps_the_gateway_from_nothing(
    start, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended: list[str] = []
    close = MasterAwareRedis.aclose

    async def waiting_for_redis(_self: RedisDailyUsage) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            # A Redis that hangs answers no UNWATCH either.
            await asyncio.sleep(2)
            ended.append("count")

    async def closing(self: MasterAwareRedis) -> None:
        ended.append("redis")
        await close(self)

    monkeypatch.setattr(app_module, "END_COUNT_WITHIN_SECONDS", 0.05)
    monkeypatch.setattr(RedisDailyUsage, "count_new", waiting_for_redis)
    monkeypatch.setattr(MasterAwareRedis, "aclose", closing)

    with start() as client:
        assert client.get("/healthz").status_code == 200

    assert ended[0] == "redis"
