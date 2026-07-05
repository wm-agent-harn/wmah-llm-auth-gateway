from __future__ import annotations

from typing import Any

from tests.conftest import SENTINEL_PROVIDER_KEY, gateway_headers, issue_gateway_secret


def responses_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "local-model",
        "input": "hello",
    }
    payload.update(overrides)
    return payload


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
        "/v1/responses",
        headers=malicious_headers,
        json=responses_payload(user="not-forwarded-header-user"),
    )

    assert response.status_code == 200, response.text
    captured = upstream.state.last_request
    header_text = "\n".join(f"{key}: {value}" for key, value in captured.headers.items())

    assert captured.path == "/v1/responses"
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


def test_provider_url_assembly_without_v1_suffix_appends_full_route(make_client, capture_upstream) -> None:
    client, _settings = make_client(provider_base_url=f"{capture_upstream.base_url}/openai")
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(),
    )

    assert response.status_code == 200, response.text
    assert capture_upstream.state.last_request.path == "/openai/v1/responses"


def test_provider_url_assembly_with_v1_suffix_strips_duplicate_prefix(make_client, capture_upstream) -> None:
    client, _settings = make_client(provider_base_url=f"{capture_upstream.base_url}/v1")
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(),
    )

    assert response.status_code == 200, response.text
    assert capture_upstream.state.last_request.path == "/v1/responses"
