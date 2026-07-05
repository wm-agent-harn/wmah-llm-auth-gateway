from __future__ import annotations

from typing import Any

from tests.conftest import gateway_headers, issue_gateway_secret, usage_events


def responses_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "local-model",
        "input": "hello",
    }
    payload.update(overrides)
    return payload


def test_stream_true_returns_400_and_does_not_call_upstream(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(stream=True),
    )

    assert response.status_code == 400, response.text
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"] == {
        "type": "streaming_unsupported",
        "message": "request rejected by LLM Auth Gateway",
        "correlation_id": payload["error"]["correlation_id"],
    }
    assert isinstance(payload["error"]["correlation_id"], str)
    assert payload["error"]["correlation_id"]
    assert upstream.state.request_count == 0
    outcomes = [event for event in usage_events(client) if event["event_type"] == "outcome"]
    assert outcomes[-1]["result"] == "unsupported_stream"
    assert outcomes[-1]["error_category"] == "streaming_unsupported"
