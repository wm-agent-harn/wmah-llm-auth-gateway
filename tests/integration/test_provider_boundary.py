from __future__ import annotations

import asyncio

import llm_auth_gateway.provider as provider_module
from llm_auth_gateway.config import ProviderSettings
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE, provider_client
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_PROVIDER_KEY,
    SENTINEL_SECOND_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
)


def test_provider_receives_gateway_generated_auth_and_not_client_sensitive_headers(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    malicious_headers = {
        **gateway_headers(issued["secret"]),
        "Cookie": "session=client-cookie",
        "Connection": "close",
        "Proxy-Authorization": "Bearer proxy-secret",
        "X-Api-Key": "client-x-api-key",
        "X-Client-Trace": "client-trace-id",
    }
    response = client.post(
        "/v1/chat/completions",
        headers=malicious_headers,
        json=chat_payload(user="not-forwarded-header-user"),
    )

    assert response.status_code == 200, response.text
    captured = upstream.state.last_request
    header_text = "\n".join(f"{key}: {value}" for key, value in captured.headers.items())

    assert captured.path == "/v1/chat/completions"
    assert captured.headers["authorization"] == f"Bearer {SENTINEL_PROVIDER_KEY}"
    assert captured.headers["content-type"].startswith("application/json")
    assert captured.headers["accept"] == "application/json"
    assert captured.headers["x-request-id"]
    assert set(captured.headers) == {
        "accept",
        "authorization",
        "content-length",
        "content-type",
        "host",
        "x-request-id",
    }

    assert issued["secret"] not in header_text
    assert "client-cookie" not in header_text
    assert "proxy-secret" not in header_text
    assert "client-x-api-key" not in header_text
    assert "client-trace-id" not in header_text


def test_each_provider_is_sent_its_own_key_and_no_other(
    two_provider_client, capture_upstream, second_upstream
) -> None:
    providers = two_provider_client.app.state.providers

    async def call_both_at_once() -> None:
        await asyncio.gather(
            *(
                providers[name].proxy_json(
                    route=route, body={"model": name}, correlation_id="corr-123"
                )
                for name in (PROVIDER_NAME, SECOND_PROVIDER_NAME)
                for route in (CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE)
                for _ in range(3)
            )
        )

    two_provider_client.portal.call(call_both_at_once)

    for upstream, name, api_key in (
        (capture_upstream, PROVIDER_NAME, SENTINEL_PROVIDER_KEY),
        (second_upstream, SECOND_PROVIDER_NAME, SENTINEL_SECOND_PROVIDER_KEY),
    ):
        requests = upstream.state.requests
        assert len(requests) == 6
        assert {request.body["model"] for request in requests} == {name}
        assert {request.headers["authorization"] for request in requests} == {f"Bearer {api_key}"}


def test_a_provider_that_redirects_to_another_is_not_followed(
    two_provider_client, capture_upstream, second_upstream
) -> None:
    capture_upstream.state.status_code = 307
    capture_upstream.state.response_headers = [
        ("location", f"{second_upstream.base_url}{CHAT_COMPLETIONS_ROUTE}")
    ]
    provider = two_provider_client.app.state.providers[PROVIDER_NAME]

    async def call():
        return await provider.chat_completions(body=chat_payload(), correlation_id="corr-123")

    assert two_provider_client.portal.call(call).status_code == 307
    assert second_upstream.state.request_count == 0


def test_every_provider_of_the_app_has_the_client_that_keeps_its_connections_alive(
    monkeypatch, make_client, capture_upstream
) -> None:
    made = []

    def counted():
        made.append(provider_client())
        return made[-1]

    monkeypatch.setattr(provider_module, "provider_client", counted)
    client, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        more_providers={
            "claude": ProviderSettings(
                kind="anthropic",
                base_url=capture_upstream.base_url,
                api_key=SENTINEL_SECOND_PROVIDER_KEY,
            )
        },
    )

    used = [provider._client for provider in client.app.state.providers.values()]
    assert len(used) == 2
    assert used == made
