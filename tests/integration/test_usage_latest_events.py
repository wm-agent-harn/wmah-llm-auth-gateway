"""GET /admin/usage returns the newest events that match, not the oldest (#111).

The store used to read the stream from its start and cut the first `limit` matches, so a
window holding more than `limit` of them never showed its latest events, whatever the limit.
Within the answer the order is the stream's own, oldest first, as it always was.
"""
from __future__ import annotations

from collections.abc import Iterable

import pytest
from redis import Redis

from llm_auth_gateway.usage import QUERY_BATCH_SIZE, UsageEvent, UsageEventPhase
from tests.conftest import (
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
)


@pytest.fixture
def fill_stream(app_client, redis_url: str):
    """Append one attempt per kid given, in order, straight to the app's usage stream."""
    client, _upstream, _settings = app_client
    stream_key = client.app.state.usage_store.stream_key

    def fill(kids: Iterable[str]) -> None:
        redis = Redis.from_url(redis_url, decode_responses=True)
        try:
            pipeline = redis.pipeline(transaction=False)
            for position, kid in enumerate(kids):
                event = UsageEvent(
                    correlation_id=f"c-{position}",
                    route="/v1/chat/completions",
                    phase=UsageEventPhase.ATTEMPT,
                    kid=kid,
                )
                pipeline.xadd(stream_key, event.to_redis_fields())
            pipeline.execute()
        finally:
            redis.close()

    return client, fill


def _correlation_ids(events: list[dict[str, object]]) -> list[object]:
    return [event["correlation_id"] for event in events]


def test_the_latest_calls_are_returned_when_more_than_limit_match(app_client) -> None:
    client, _upstream, _settings = app_client
    headers = gateway_headers(issue_gateway_secret(client)["secret"])
    for number in range(5):
        response = client.post(
            "/v1/chat/completions", headers=headers, json=chat_payload(model=f"model-{number}")
        )
        assert response.status_code == 200, response.text

    # An attempt and an outcome per call.
    latest = usage_events(client, event_kind="proxy_usage", limit=4)

    assert [(event["model"], event["phase"]) for event in latest] == [
        ("model-3", "attempt"),
        ("model-3", "outcome"),
        ("model-4", "attempt"),
        ("model-4", "outcome"),
    ]


def test_the_highest_limit_still_reaches_the_newest_event(fill_stream) -> None:
    client, fill = fill_stream
    total = 1000 + QUERY_BATCH_SIZE + 1
    fill("k" for _ in range(total))

    events = usage_events(client, limit=1000)

    assert _correlation_ids(events) == [f"c-{n}" for n in range(total - 1000, total)]


def test_matches_are_collected_across_batches_without_a_gap_or_a_repeat(fill_stream) -> None:
    client, fill = fill_stream
    # One match on each side of every batch boundary, counted from the newest event, and one
    # at each end of the stream.
    total = 3 * QUERY_BATCH_SIZE + 2
    boundaries = [total - QUERY_BATCH_SIZE * batch for batch in (1, 2, 3)]
    wanted = sorted({0, total - 1, *boundaries, *(position - 1 for position in boundaries)})
    fill("wanted" if position in wanted else "other" for position in range(total))

    every = usage_events(client, kid="wanted", limit=1000)
    latest = usage_events(client, kid="wanted", limit=3)

    assert _correlation_ids(every) == [f"c-{position}" for position in wanted]
    assert _correlation_ids(latest) == [f"c-{position}" for position in wanted[-3:]]


@pytest.mark.parametrize("count", [0, 1, QUERY_BATCH_SIZE])
def test_a_window_within_the_limit_is_returned_whole_and_oldest_first(
    fill_stream, count: int
) -> None:
    client, fill = fill_stream
    fill("k" for _ in range(count))

    events = usage_events(client, limit=1000)

    assert _correlation_ids(events) == [f"c-{position}" for position in range(count)]
