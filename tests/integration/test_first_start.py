"""What a start does with the model table (#127): LAG_MODELS fills an empty one once, warnings say
what callers will be refused, and the admin app is told which providers are connected.

Started here without `make_client`, which empties the key prefix first and writes the suite's
models after: these tests start more than once on one table.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ResponseError

from llm_auth_gateway.app import create_app
from llm_auth_gateway.config import ProviderSettings
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_SECOND_PROVIDER_KEY,
    UNUSED_PROVIDER_BASE_URL,
    gateway_headers,
    issue_gateway_secret,
    make_settings,
    usage_events,
)

SECOND_PROVIDER = {
    SECOND_PROVIDER_NAME: ProviderSettings(
        base_url=UNUSED_PROVIDER_BASE_URL, api_key=SENTINEL_SECOND_PROVIDER_KEY
    )
}
Start = Callable[..., AbstractContextManager[TestClient]]


@pytest.fixture
def start(redis_url: str, redis_key_prefix: str, capture_upstream) -> Start:
    """One run of the gateway, from its start to its end, on whatever the last one left."""

    @contextmanager
    def _start(**settings: Any) -> Iterator[TestClient]:
        app = create_app(
            make_settings(
                redis_url=redis_url,
                redis_key_prefix=redis_key_prefix,
                provider_base_url=capture_upstream.base_url,
                **settings,
            )
        )
        with TestClient(app) as client:
            yield client

    return _start


def _entry(name: str, **fields: Any) -> str:
    entry = {"name": name, "provider": PROVIDER_NAME, "provider_model": name, "offered": True}
    return json.dumps(entry | {"revision": 1} | fields)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]


def test_the_names_in_lag_models_work_after_one_start_with_the_body_unchanged(
    start: Start, capture_upstream, caplog: pytest.LogCaptureFixture
) -> None:
    with start(models="demo-small Demo/Large demo-small") as client:
        headers = gateway_headers(issue_gateway_secret(client)["secret"])
        listed = client.get(MODELS_ROUTE, headers=headers).json()["data"]
        assert [model["id"] for model in listed] == ["Demo/Large", "demo-small"]
        for route in (CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE):
            for name in ("demo-small", "Demo/Large"):
                body = {"input": "안녕", "model": name, "temperature": 0.10, "metadata": {"model": 1}}
                response = client.post(route, headers=headers, json=body)
                assert response.status_code == 200, response.text
                sent = capture_upstream.state.last_request
                assert (sent.path, sent.raw_body) == (route, response.request.content.decode())

        events = usage_events(client, event_kind="model_lifecycle")

    assert [(event["action"], event["model"]) for event in events] == [
        ("import", "demo-small"), ("import", "Demo/Large")
    ]
    actor = {"kind": "gateway_start", "id": "LAG_MODELS"}
    assert [event["actor"] for event in events] == [actor] * 2
    assert {event["route"] for event in events} == {"LAG_MODELS"}
    assert len({event["correlation_id"] for event in events}) == 1
    for event in events:
        assert event["changes"]["provider"] == [None, PROVIDER_NAME]
        assert event["changes"]["provider_model"] == [None, event["model"]]
        assert event["changes"]["offered"] == [None, True]
    assert _warnings(caplog) == []


def test_a_second_start_changes_nothing(
    start: Start, raw_redis: Redis, redis_key_prefix: str
) -> None:
    models_key, stream_key = f"{redis_key_prefix}:models", f"{redis_key_prefix}:usage:stream"
    with start(models="demo-small demo-large"):
        pass
    # What an operator did since then stays as well.
    raw_redis.hset(models_key, "demo-small", _entry("demo-small", offered=False, revision=2))
    before = raw_redis.hgetall(models_key), raw_redis.xrange(stream_key)
    assert (len(before[0]), len(before[1])) == (2, 2)

    with start(models="demo-small demo-large demo-new"):
        pass

    assert (raw_redis.hgetall(models_key), raw_redis.xrange(stream_key)) == before


def test_with_two_providers_lag_models_is_left_alone_and_a_warning_says_so(
    start: Start, raw_redis: Redis, redis_key_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    with start(models="demo-small", more_providers=SECOND_PROVIDER) as client:
        headers = gateway_headers(issue_gateway_secret(client)["secret"])
        assert client.get(MODELS_ROUTE, headers=headers).json()["data"] == []
        refused = client.post(CHAT_COMPLETIONS_ROUTE, headers=headers, json={"model": "demo-small"})
        assert refused.status_code == 404

    assert not raw_redis.exists(f"{redis_key_prefix}:models")
    ignored, empty = _warnings(caplog)
    assert "LAG_MODELS" in ignored and "exactly one provider" in ignored
    assert "every request is refused until a model is added" in empty


def test_an_empty_table_without_lag_models_starts_with_one_warning(
    start: Start, caplog: pytest.LogCaptureFixture
) -> None:
    with start() as client:
        assert client.get("/healthz").status_code == 200

    (empty,) = _warnings(caplog)
    assert "every request is refused until a model is added" in empty


def test_a_start_names_the_offered_models_whose_provider_is_not_connected(
    start: Start, raw_redis: Redis, redis_key_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    raw_redis.hset(
        f"{redis_key_prefix}:models",
        mapping={
            "demo-served": _entry("demo-served"),
            "demo-a": _entry("demo-a", provider="gone"),
            "demo-b": _entry("demo-b", provider="renamed"),
            "demo-stopped": _entry("demo-stopped", provider="gone", offered=False),
        },
    )

    # With names that would be new: a table that is not empty is no reason to mention them.
    with start(models="demo-new"):
        pass

    (warning,) = _warnings(caplog)
    assert warning.endswith(": demo-a (gone), demo-b (renamed)")


@pytest.mark.parametrize("broken", [b"{", b"\xff\xfe{"])
def test_a_start_with_an_unreadable_entry_names_it_and_serves_the_others(
    start: Start,
    raw_redis: Redis,
    redis_key_prefix: str,
    caplog: pytest.LogCaptureFixture,
    broken: bytes,
) -> None:
    models = {"demo-broken": broken, "demo-small": _entry("demo-small")}
    raw_redis.hset(f"{redis_key_prefix}:models", mapping=models)

    with start() as client:
        (error,) = [record for record in caplog.records if record.levelname == "ERROR"]
        assert "demo-broken" in error.getMessage()
        headers = gateway_headers(issue_gateway_secret(client)["secret"])
        listed = client.get(MODELS_ROUTE, headers=headers).json()["data"]
        assert [model["id"] for model in listed] == ["demo-small"]

    assert raw_redis.hkeys(f"{redis_key_prefix}:providers") == [PROVIDER_NAME]


def test_the_published_providers_replace_those_of_the_previous_start(
    start: Start, raw_redis: Redis, redis_key_prefix: str
) -> None:
    key = f"{redis_key_prefix}:providers"
    raw_redis.hset(key, "gone", "openai-compatible")
    seen = []
    for more_providers in (SECOND_PROVIDER, None):
        with start(more_providers=more_providers):
            seen.append(raw_redis.hgetall(key))

    assert seen == [
        {PROVIDER_NAME: "openai-compatible", SECOND_PROVIDER_NAME: "openai-compatible"},
        {PROVIDER_NAME: "openai-compatible"},
    ]


def test_the_published_list_says_of_which_kind_each_provider_is(
    start: Start, raw_redis: Redis, redis_key_prefix: str
) -> None:
    claude = ProviderSettings(
        kind="anthropic", base_url=UNUSED_PROVIDER_BASE_URL, api_key=SENTINEL_SECOND_PROVIDER_KEY
    )
    with start(more_providers={"claude": claude}):
        published = raw_redis.hgetall(f"{redis_key_prefix}:providers")

    assert published == {PROVIDER_NAME: "openai-compatible", "claude": "anthropic"}


@pytest.mark.parametrize("broken", ["usage:stream", "models"])
def test_a_start_that_fails_on_the_table_has_not_published_its_providers(
    start: Start, raw_redis: Redis, redis_key_prefix: str, broken: str
) -> None:
    # A key of another type fails the filling (the stream) or the reading for the warnings (the
    # table), so the list is written after both.
    raw_redis.hset(f"{redis_key_prefix}:providers", "previous", "openai-compatible")
    raw_redis.set(f"{redis_key_prefix}:{broken}", "not of this type")

    with pytest.raises(ResponseError):
        with start(models="demo-small"):
            pass

    assert raw_redis.hkeys(f"{redis_key_prefix}:providers") == ["previous"]
