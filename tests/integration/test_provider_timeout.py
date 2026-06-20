from __future__ import annotations

from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
)


def test_provider_timeout_returns_sanitized_error_and_usage_outcome(make_client, capture_upstream) -> None:
    capture_upstream.state.delay_seconds = 0.3
    client, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        upstream_timeout_seconds=0.05,
    )
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )

    assert response.status_code == 504, response.text
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"] == {
        "type": "upstream_timeout",
        "message": "request rejected by LLM Auth Gateway",
        "correlation_id": payload["error"]["correlation_id"],
    }
    assert isinstance(payload["error"]["correlation_id"], str)
    assert payload["error"]["correlation_id"]
    response_text = response.text
    assert SENTINEL_PROVIDER_KEY not in response_text
    assert SENTINEL_ADMIN_TOKEN not in response_text
    assert issued["secret"] not in response_text
    outcomes = [event for event in usage_events(client) if event["event_type"] == "outcome"]
    assert outcomes[-1]["result"] == "upstream_timeout"
    assert outcomes[-1]["error_category"] == "upstream_timeout"