"""The app-level Redis handlers actually reach the per-family failover envelope (issue #35).

Failover is reproduced by swapping the store the route touches first for one that raises the
two exceptions app.py registers handlers for - ReadOnlyError (the elected master demoted
under us) and ConnectionError (it went away). The unit tests pin the rendering; these pin
that a live request through the real app arrives at it, and that the request is still failed
whole rather than retried.
"""
from __future__ import annotations

from typing import Any, Callable

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError, ReadOnlyError

from llm_auth_gateway.failover import FAILOVER_ERROR_CODE, RETRY_AFTER_SECONDS
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from llm_auth_gateway.usage import UsageEventType

from tests.conftest import (
    admin_headers,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
)


REDIS_FAILOVER_ERRORS = [ReadOnlyError, RedisConnectionError]


class RaisingStore:
    """Duck-typed stand-in whose every async call raises one Redis failure and counts it."""

    def __init__(self, error: type[Exception]) -> None:
        self._error = error
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name.startswith("_"):
            raise AttributeError(name)

        async def _raise(*_args: Any, **_kwargs: Any) -> Any:
            self.calls.append(name)
            raise self._error("simulated redis failover")

        return _raise


@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_proxy_failover_keeps_the_openai_envelope(app_client, error: type[Exception]) -> None:
    client, capture_upstream, _settings = app_client
    secret = issue_gateway_secret(client)["secret"]
    store = RaisingStore(error)
    client.app.state.vault = store

    response = client.post(
        CHAT_COMPLETIONS_ROUTE, headers=gateway_headers(secret), json=chat_payload()
    )

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["type"] == FAILOVER_ERROR_CODE
    assert body["error"]["code"] == FAILOVER_ERROR_CODE
    assert body["error"]["param"] is None
    assert body["error"]["condition"] == "temporary"
    assert body["error"]["correlation_id"]
    assert response.headers["x-request-id"] == body["error"]["correlation_id"]
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)
    # No auto-retry (RFC 9110 9.2.2): one attempt at the store, and the provider was never
    # reached, so nothing upstream was charged for a request the gateway had to drop.
    assert store.calls == ["get_secret_record"]
    assert capture_upstream.state.request_count == 0


def _assert_failover_503(response) -> None:
    error_body = response.json()["error"]
    assert response.status_code == 503
    assert error_body["type"] == error_body["code"] == FAILOVER_ERROR_CODE
    assert response.headers["x-request-id"] == error_body["correlation_id"]
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)


@pytest.mark.parametrize("route", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_a_model_lookup_that_meets_a_failover_reaches_no_provider(
    app_client, error: type[Exception], route: str
) -> None:
    client, capture_upstream, _settings = app_client
    secret = issue_gateway_secret(client)["secret"]
    store = RaisingStore(error)
    client.app.state.model_store = store

    response = client.post(route, headers=gateway_headers(secret), json=chat_payload())
    listing = client.get(MODELS_ROUTE, headers=gateway_headers(secret))

    _assert_failover_503(response)
    _assert_failover_503(listing)
    assert store.calls == ["get", "table"]
    assert capture_upstream.state.request_count == 0


@pytest.mark.parametrize("route", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_a_model_read_from_a_node_that_takes_no_writes_reaches_no_provider(
    app_client, error: type[Exception], route: str
) -> None:
    # A demoted node still answers the key read and the lookup, from what may be an old table.
    client, capture_upstream, _settings = app_client
    secret = issue_gateway_secret(client)["secret"]
    store = FailOnNthAppend(client.app.state.usage_store, fail_on=1, error=error)
    client.app.state.usage_store = store

    response = client.post(route, headers=gateway_headers(secret), json=chat_payload())

    _assert_failover_503(response)
    assert store.appends == 1
    assert capture_upstream.state.request_count == 0


@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_models_failover_keeps_the_openai_envelope(app_client, error: type[Exception]) -> None:
    # GET /v1/models reads the vault to authenticate, so it can meet a failover too (#106).
    client, _capture_upstream, _settings = app_client
    secret = issue_gateway_secret(client)["secret"]
    client.app.state.vault = RaisingStore(error)

    response = client.get(MODELS_ROUTE, headers=gateway_headers(secret))

    assert response.status_code == 503
    error_body = response.json()["error"]
    assert error_body["type"] == error_body["code"] == FAILOVER_ERROR_CODE
    assert response.headers["x-request-id"] == error_body["correlation_id"]
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)


@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_admin_failover_keeps_the_detail_envelope(app_client, error: type[Exception]) -> None:
    client, _capture_upstream, _settings = app_client
    store = RaisingStore(error)
    client.app.state.vault = store

    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": "alice", "team": "team-a", "label": "failover"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == FAILOVER_ERROR_CODE
    assert response.json()["detail"]["condition"] == "temporary"
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)
    assert "x-request-id" not in response.headers
    assert store.calls == ["create_secret_record"]


@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_console_failover_keeps_the_detail_envelope(app_client, error: type[Exception]) -> None:
    client, _capture_upstream, _settings = app_client
    store = RaisingStore(error)
    client.app.state.login_lockout = store

    response = client.post(
        "/console/login",
        headers={"content-type": "application/json"},
        json={"username": "alice", "password": "does-not-matter"},
    )

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == FAILOVER_ERROR_CODE
    assert response.headers["retry-after"] == str(RETRY_AFTER_SECONDS)
    assert store.calls == ["is_locked"]


@pytest.mark.parametrize("error", REDIS_FAILOVER_ERRORS)
def test_failover_response_re_resolves_the_master_for_the_next_request(
    app_client, error: type[Exception]
) -> None:
    # The 503 must be the failover path, not any other 503: answering it is what schedules
    # the ROLE re-probe that makes the caller's retry land on the promoted node.
    client, _capture_upstream, _settings = app_client
    client.app.state.vault = RaisingStore(error)
    supervisor = client.app.state.redis
    reselects: list[int] = []
    original_reselect = supervisor.reselect

    async def counting_reselect() -> None:
        reselects.append(1)
        await original_reselect()

    supervisor.reselect = counting_reselect
    try:
        response = client.post(
            "/admin/secrets",
            headers=admin_headers(),
            json={"owner": "alice", "team": "team-a", "label": "failover"},
        )
    finally:
        del supervisor.reselect

    assert response.status_code == 503
    assert reselects == [1]


class FailOnNthAppend:
    """Real usage store, except that the n-th append raises a Redis failover error."""

    def __init__(self, inner: Any, *, fail_on: int, error: type[Exception]) -> None:
        self._inner = inner
        self._fail_on = fail_on
        self._error = error
        self.appends = 0

    async def append(self, event: Any) -> Any:
        self.appends += 1
        if self.appends == self._fail_on:
            raise self._error("simulated redis failover")
        return await self._inner.append(event)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._inner, name)


def test_proxy_failover_reuses_the_correlation_id_the_request_already_carried(app_client) -> None:
    # Failover mid-request leaves a partial audit trail: the ATTEMPT event landed, the
    # OUTCOME one did not. The 503 answers with the id that trail is filed under, so an
    # operator can join the client's error to the row that exists - a freshly minted id
    # would join to nothing.
    client, _capture_upstream, _settings = app_client
    secret = issue_gateway_secret(client)["secret"]
    inner = client.app.state.usage_store
    client.app.state.usage_store = FailOnNthAppend(inner, fail_on=2, error=ReadOnlyError)

    response = client.post(
        CHAT_COMPLETIONS_ROUTE, headers=gateway_headers(secret), json=chat_payload()
    )

    assert response.status_code == 503
    correlation_id = response.json()["error"]["correlation_id"]
    assert response.headers["x-request-id"] == correlation_id

    client.app.state.usage_store = inner
    landed = [
        event
        for event in usage_events(client)
        if event.get("correlation_id") == correlation_id
    ]
    assert [event["phase"] for event in landed] == [UsageEventType.ATTEMPT.value]
