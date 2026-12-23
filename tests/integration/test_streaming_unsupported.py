from __future__ import annotations

from tests.conftest import (
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


def test_stream_true_returns_400_and_does_not_call_upstream(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(stream=True),
    )

    assert response.status_code == 400, response.text
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"] == v1_error("streaming_unsupported", payload["error"]["correlation_id"])
    assert response.headers["x-request-id"] == payload["error"]["correlation_id"]
    assert isinstance(payload["error"]["correlation_id"], str)
    assert payload["error"]["correlation_id"]
    assert upstream.state.request_count == 0
    outcomes = [event for event in usage_events(client) if event["event_type"] == "outcome"]
    assert outcomes[-1]["result"] == "unsupported_stream"
    assert outcomes[-1]["error_category"] == "streaming_unsupported"