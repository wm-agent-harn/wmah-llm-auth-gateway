from __future__ import annotations

from tests.conftest import chat_payload, gateway_headers, issue_gateway_secret, usage_events


def test_success_and_provider_error_requests_are_recorded_with_outcomes(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(
        client,
        owner="usage-owner",
        team="usage-team",
        project="usage-project",
    )

    success = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(model="local-model-success"),
    )
    assert success.status_code == 200, success.text

    upstream.state.status_code = 401
    upstream.state.response_body = {
        "error": {
            "type": "provider_auth",
            "message": "provider denied request",
        }
    }
    provider_auth_error = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(model="local-model-auth-error"),
    )
    # The provider refused the gateway's credentials, not the caller's key (#110).
    assert provider_auth_error.status_code == 502, provider_auth_error.text
    assert provider_auth_error.json()["error"]["type"] == "upstream_auth_error"
    assert "detail" not in provider_auth_error.json()

    upstream.state.status_code = 500
    upstream.state.response_body = {"error": {"type": "provider_side"}}
    provider_error = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(model="local-model-error"),
    )
    assert provider_error.status_code == 500, provider_error.text
    assert provider_error.json() == upstream.state.response_body
    assert "detail" not in provider_error.json()

    events = usage_events(
        client,
        owner="usage-owner",
        team="usage-team",
        project="usage-project",
    )
    outcomes = [event for event in events if event["event_type"] == "outcome"]
    assert [event["result"] for event in outcomes] == ["success", "provider_error", "provider_error"]
    assert outcomes[0]["model"] == "local-model-success"
    assert outcomes[0]["owner"] == "usage-owner"
    assert outcomes[0]["team"] == "usage-team"
    assert outcomes[0]["project"] == "usage-project"
    assert outcomes[0]["provider_usage"] == {
        "completion_tokens": 1,
        "prompt_tokens": 1,
        "total_tokens": 2,
    }
    assert outcomes[1]["model"] == "local-model-auth-error"
    assert outcomes[1]["result"] == "provider_error"
    assert outcomes[1]["error_category"] == "upstream_auth_error"
    assert outcomes[1]["provider_status_code"] == 401
    assert outcomes[2]["provider_status_code"] == 500