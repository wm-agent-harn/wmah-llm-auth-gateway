"""A request goes to the one provider the model table names for its `model`, or to none (#127).

The table is changed here through the running gateway's own store, as the management API does,
so each change is met by the next request of an app that has already started.
"""

from __future__ import annotations

import json
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from llm_auth_gateway.model_table import (
    ModelDefinition,
    ModelEdit,
    ModelEvent,
    added,
    edited,
    parse_input,
    resumed,
    stopped,
)
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from llm_auth_gateway.usage import ModelLifecycleAction
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_PROVIDER_KEY,
    SENTINEL_SECOND_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)

PROXY_ROUTES = [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE]
CONNECTED = [PROVIDER_NAME, SECOND_PROVIDER_NAME]


@pytest.fixture
def client(two_provider_client: TestClient) -> TestClient:
    return two_provider_client


@pytest.fixture
def key(client: TestClient) -> dict[str, Any]:
    return issue_gateway_secret(client)


def _write(client: TestClient, name: str, change: Any) -> None:
    event = ModelEvent(
        ModelLifecycleAction.UPDATE, actor={"kind": "admin_ui", "id": "alice"}, route="/test"
    )
    client.portal.call(client.app.state.model_store.write, name, change, event)


def _add(client: TestClient, name: str, provider: str, connected=CONNECTED, **fields: Any) -> None:
    definition = {"name": name, "provider": provider, "provider_model": f"{name}-up"} | fields
    parsed = parse_input(ModelDefinition, json.dumps(definition))
    _write(client, name, partial(added, definition=parsed, connected=connected))


def _call(client: TestClient, key: dict[str, Any], route: str, body: dict[str, Any]):
    # Encoded here, in ASCII: httpx cannot send half a surrogate pair, but JSON can spell it.
    return client.post(
        route,
        headers=gateway_headers(key["secret"]) | {"content-type": "application/json"},
        content=json.dumps(body),
    )


def _filed(client: TestClient, request_id: str) -> list[dict[str, Any]]:
    return [event for event in usage_events(client) if event["correlation_id"] == request_id]


def _listed(client: TestClient, key: dict[str, Any]) -> list[str]:
    response = client.get(MODELS_ROUTE, headers=gateway_headers(key["secret"]))
    assert response.status_code == 200, response.text
    return [model["id"] for model in response.json()["data"]]


# --- to the provider the table names ----------------------------------------------------------


@pytest.mark.parametrize("route", PROXY_ROUTES)
def test_each_model_reaches_only_its_provider_with_that_providers_key_and_model_name(
    client: TestClient, key: dict[str, Any], capture_upstream, second_upstream, route: str
) -> None:
    providers = {
        "demo-small": (PROVIDER_NAME, capture_upstream, SENTINEL_PROVIDER_KEY),
        "team/demo-large": (SECOND_PROVIDER_NAME, second_upstream, SENTINEL_SECOND_PROVIDER_KEY),
    }
    for name, (provider, _upstream, _api_key) in providers.items():
        _add(client, name, provider)

    for name, (provider, upstream, api_key) in providers.items():
        sent_before = capture_upstream.state.request_count + second_upstream.state.request_count
        body = {"temperature": 0.5, "model": name, "metadata": {"model": name}, "n": None}

        response = _call(client, key, route, body)

        assert response.status_code == 200, response.text
        assert response.json() == upstream.state.response_body
        assert upstream.state.request_count == 1
        sent = capture_upstream.state.request_count + second_upstream.state.request_count
        assert sent == sent_before + 1
        request = upstream.state.last_request
        assert request.path == route
        assert request.headers["authorization"] == f"Bearer {api_key}"
        # Only the top-level name is replaced, where it stood.
        assert list(request.body.items()) == list((body | {"model": f"{name}-up"}).items())
        attempt, outcome = _filed(client, response.headers["x-request-id"])
        assert [event["event_type"] for event in (attempt, outcome)] == ["attempt", "outcome"]
        assert (attempt["model"], outcome["model"]) == (name, name)
        assert (attempt["provider"], outcome["provider"]) == (None, provider)
        assert outcome["result"] == "success"


@pytest.mark.parametrize("route", PROXY_ROUTES)
def test_the_outcome_names_the_provider_whenever_the_request_was_handed_to_it(
    client: TestClient, key: dict[str, Any], second_upstream, route: str
) -> None:
    _add(client, "demo-small", SECOND_PROVIDER_NAME)
    outcomes = []
    for status_code in (400, 401):
        second_upstream.state.status_code = status_code
        response = _call(client, key, route, {"model": "demo-small"})
        outcomes.append(_filed(client, response.headers["x-request-id"])[-1])
    second_upstream.close()
    response = _call(client, key, route, {"model": "demo-small"})
    outcomes.append(_filed(client, response.headers["x-request-id"])[-1])

    assert [event["http_status"] for event in outcomes] == [400, 502, 502]
    assert [event["error_category"] for event in outcomes] == [
        None, "upstream_auth_error", "upstream_network_error"
    ]
    assert [event["provider"] for event in outcomes] == [SECOND_PROVIDER_NAME] * 3


# --- a change applies to the next request -----------------------------------------------------


@pytest.mark.parametrize("route", PROXY_ROUTES)
def test_an_added_model_is_listed_and_callable_at_once_and_a_stopped_one_is_neither(
    client: TestClient, key: dict[str, Any], capture_upstream, second_upstream, route: str
) -> None:
    body = {"model": "demo-small"}
    before = _listed(client, key)
    assert "demo-small" not in before
    assert _call(client, key, route, body).status_code == 404

    _add(client, "demo-small", PROVIDER_NAME)
    assert _listed(client, key) == sorted([*before, "demo-small"])
    assert _call(client, key, route, body).status_code == 200

    moved = {"name": "demo-small", "provider": SECOND_PROVIDER_NAME, "provider_model": "moved"}
    edit = parse_input(ModelEdit, json.dumps(moved | {"revision": 1}))
    _write(client, "demo-small", partial(edited, edit=edit, connected=CONNECTED))
    assert _call(client, key, route, body).status_code == 200
    assert second_upstream.state.last_request.body == {"model": "moved"}

    _write(client, "demo-small", stopped)
    assert _listed(client, key) == before
    assert _call(client, key, route, body).status_code == 404
    assert [capture_upstream.state.request_count, second_upstream.state.request_count] == [1, 1]

    _write(client, "demo-small", partial(resumed, connected=CONNECTED))
    assert "demo-small" in _listed(client, key)
    assert _call(client, key, route, body).status_code == 200


# --- to no provider ---------------------------------------------------------------------------


def _assert_refused_as_not_found(
    client: TestClient, response, model: str | None, cause: str
) -> None:
    request_id = response.headers["x-request-id"]
    assert response.status_code == 404
    assert response.json() == {"error": v1_error("model_not_found", request_id)}
    attempt, outcome = _filed(client, request_id)
    assert (attempt["event_type"], attempt["result"]) == ("attempt", None)
    assert outcome["event_type"] == "outcome"
    assert (outcome["result"], outcome["http_status"]) == ("model_not_found", 404)
    assert outcome["error_category"] == cause
    assert (attempt["model"], outcome["model"]) == (model, model)
    assert (outcome["provider"], outcome["provider_status_code"]) == (None, None)


@pytest.mark.parametrize("route", PROXY_ROUTES)
@pytest.mark.parametrize(
    ("body", "recorded"),
    [
        pytest.param({"model": "demo-unknown"}, "demo-unknown", id="unknown"),
        pytest.param({"model": "Local-Model"}, "Local-Model", id="another case"),
        pytest.param({}, None, id="missing"),
        pytest.param({"model": None}, None, id="null"),
        pytest.param({"model": ""}, None, id="empty"),
        pytest.param({"model": 7}, None, id="number"),
        pytest.param({"model": ["local-model"]}, None, id="list"),
        # Names the table never holds.
        pytest.param({"model": "local-model "}, "local-model ", id="space"),
        pytest.param({"model": "local-mod\u00e9l"}, "local-mod\u00e9l", id="not ASCII"),
        pytest.param({"model": "local-model\x00"}, None, id="NUL"),
        pytest.param({"model": "m" * 200}, "m" * 200, id="as long as a name can be"),
        # Not recorded: the stream would keep any length of it, twice, for days.
        pytest.param({"model": "m" * 201}, None, id="too long"),
        # Half a surrogate pair, which is no text that Redis or an event could hold.
        pytest.param({"model": "\ud800"}, None, id="surrogate"),
        pytest.param({"model": "local-model\udfff"}, None, id="surrogate at the end"),
    ],
)
def test_a_model_the_gateway_does_not_know_is_a_404_and_reaches_no_provider(
    client: TestClient,
    key: dict[str, Any],
    capture_upstream,
    second_upstream,
    route: str,
    body: dict[str, Any],
    recorded: str | None,
) -> None:
    response = _call(client, key, route, body)

    _assert_refused_as_not_found(client, response, recorded, "model_not_found")
    assert capture_upstream.state.request_count == second_upstream.state.request_count == 0


@pytest.mark.parametrize("route", PROXY_ROUTES)
@pytest.mark.parametrize(
    ("provider", "stop", "cause"),
    [
        pytest.param(PROVIDER_NAME, True, "model_not_found", id="stopped"),
        pytest.param("gone", False, "provider_not_connected", id="provider not connected"),
        # Connecting the provider would not serve it.
        pytest.param("gone", True, "model_not_found", id="stopped, provider not connected"),
    ],
)
def test_a_model_that_is_not_served_is_a_404_and_its_cause_is_recorded(
    client: TestClient,
    key: dict[str, Any],
    capture_upstream,
    second_upstream,
    route: str,
    provider: str,
    stop: bool,
    cause: str,
) -> None:
    _add(client, "demo-small", provider, connected=[*CONNECTED, "gone"])
    if stop:
        _write(client, "demo-small", stopped)

    response = _call(client, key, route, {"model": "demo-small"})

    _assert_refused_as_not_found(client, response, "demo-small", cause)
    assert "demo-small" not in _listed(client, key)
    assert capture_upstream.state.request_count == second_upstream.state.request_count == 0


@pytest.mark.parametrize("broken", [b"{", b"\xff\xfe{"])
def test_an_unreadable_entry_is_a_404_and_leaves_the_others_served(
    client: TestClient,
    key: dict[str, Any],
    capture_upstream,
    raw_redis: Redis,
    redis_key_prefix: str,
    broken: bytes,
) -> None:
    raw_redis.hset(f"{redis_key_prefix}:models", "demo-broken", broken)

    refused = _call(client, key, CHAT_COMPLETIONS_ROUTE, {"model": "demo-broken"})
    served = _call(client, key, CHAT_COMPLETIONS_ROUTE, chat_payload())

    _assert_refused_as_not_found(client, refused, "demo-broken", "model_not_found")
    assert served.status_code == 200
    listed = _listed(client, key)
    assert "local-model" in listed and "demo-broken" not in listed
    assert capture_upstream.state.request_count == 1


@pytest.mark.parametrize("route", PROXY_ROUTES)
def test_streaming_is_refused_before_an_unknown_model_and_after_a_missing_key(
    client: TestClient, key: dict[str, Any], capture_upstream, route: str
) -> None:
    body = {"model": "demo-unknown", "stream": True}

    streaming = _call(client, key, route, body)
    no_key = client.post(route, json=body)

    assert streaming.status_code == 400
    assert streaming.json()["error"]["type"] == "streaming_unsupported"
    assert no_key.status_code == 401
    assert capture_upstream.state.request_count == 0


@pytest.mark.parametrize("route", PROXY_ROUTES)
@pytest.mark.parametrize(
    "model", ["\ud800", "m" * 201, "local-model\x00"], ids=["surrogate", "too long", "NUL"]
)
def test_what_can_be_no_name_is_a_401_without_a_key_and_not_recorded(
    client: TestClient, route: str, model: str
) -> None:
    response = client.post(
        route,
        headers={"content-type": "application/json"},
        content=json.dumps({"model": model}),
    )

    assert response.status_code == 401
    attempt, outcome = _filed(client, response.headers["x-request-id"])
    assert outcome["error_category"] == "missing_bearer"
    assert (attempt["model"], outcome["model"]) == (None, None)
