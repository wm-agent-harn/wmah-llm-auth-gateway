"""What the tests of the model table share (#127)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from redis import Redis

PRICE = {
    "effective_from": "2001-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "output_per_1m": "4.00",
}


@pytest.fixture
def raw_redis(redis_url: str) -> Iterator[Redis]:
    client = Redis.from_url(redis_url, decode_responses=True)
    yield client
    client.close()
