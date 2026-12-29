"""The task that counts usage every hour (#129): no failure ends it, and one that a Redis failover
explains asks for the new master, as a request's does."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ReadOnlyError, ResponseError

import llm_auth_gateway.app as app_module
from llm_auth_gateway.redis_master import NoRedisMasterError

HOUR = 3600


class _Redis:
    def __init__(self) -> None:
        self.reselects = 0

    async def reselect(self) -> None:
        self.reselects += 1
        # Nor does a failover that is not over yet.
        raise NoRedisMasterError("no master yet")


@pytest.mark.parametrize(
    ("error", "reselects"),
    [(ReadOnlyError, 1), (RedisConnectionError, 1), (ResponseError, 0), (KeyError, 0)],
)
def test_a_failed_count_is_tried_again_an_hour_later(
    error: type[Exception],
    reselects: int,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    outcomes = [error("simulated"), None, None]
    waits: list[float] = []
    redis = _Redis()

    async def count_new() -> None:
        if (failure := outcomes.pop(0)) is not None:
            raise failure

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if not outcomes:
            raise asyncio.CancelledError

    monkeypatch.setattr(app_module.asyncio, "sleep", sleep)
    state = SimpleNamespace(daily_usage=SimpleNamespace(count_new=count_new), redis=redis)

    with caplog.at_level(logging.WARNING), pytest.raises(asyncio.CancelledError):
        asyncio.run(app_module._keep_counting_usage(SimpleNamespace(state=state)))

    assert waits == [HOUR] * 3
    assert redis.reselects == reselects
    # The kind of error, not what it says.
    assert caplog.messages.count(f"lag_daily_usage_failed: {error.__name__}") == 1
    assert "simulated" not in caplog.text
