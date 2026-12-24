from __future__ import annotations

from typing import Any

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE
from tests.conftest import gateway_headers, issue_gateway_secret, usage_events


def responses_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "local-model",
        "input": "hello",
    }
    payload.update(overrides)
    return payload


def test_success_and_provider_error_requests_are_recorded_with_outcomes(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(
        client,
        owner="usage-owner",
        team="usage-team",
        project="usage-project",
    )

    upstream.state.response_body = {
        "id": "resp-local-capture",
        "object": "response",
        "status": "completed",
        "output": [],
        "usage": {
            "input_tokens": 5,
            "output_tokens": 7,
            "total_tokens": 12,
            "output_tokens_details": {"reasoning_tokens": 3},
        },
    }
    success = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(model="local-model-success"),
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
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(model="local-model-auth-error"),
    )
    # The provider refused the gateway's credentials, not the caller's key (#110).
    assert provider_auth_error.status_code == 502, provider_auth_error.text
    assert provider_auth_error.json()["error"]["type"] == "upstream_auth_error"
    assert "detail" not in provider_auth_error.json()

    upstream.state.status_code = 500
    upstream.state.response_body = {"error": {"type": "provider_side"}}
    provider_error = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(model="local-model-error"),
    )
    assert provider_error.status_code == 500, provider_error.text
    assert provider_error.json() == upstream.state.response_body
    assert "detail" not in provider_error.json()

    events = usage_events(
        client,
        owner="usage-owner",
        team="usage-team",
        project="usage-project",
        action="responses",
    )
    outcomes = [event for event in events if event["event_type"] == "outcome"]
    assert [event["result"] for event in outcomes] == ["success", "provider_error", "provider_error"]
    assert [event["action"] for event in outcomes] == ["responses", "responses", "responses"]
    assert [event["route"] for event in outcomes] == ["/v1/responses", "/v1/responses", "/v1/responses"]
    assert outcomes[0]["model"] == "local-model-success"
    assert outcomes[0]["owner"] == "usage-owner"
    assert outcomes[0]["team"] == "usage-team"
    assert outcomes[0]["project"] == "usage-project"
    assert outcomes[0]["provider_usage"] == {
        "input_tokens": 5,
        "output_tokens": 7,
        "total_tokens": 12,
        "output_tokens_details": {"reasoning_tokens": 3},
    }
    assert outcomes[1]["model"] == "local-model-auth-error"
    assert outcomes[1]["result"] == "provider_error"
    assert outcomes[1]["error_category"] == "upstream_auth_error"
    assert outcomes[1]["provider_status_code"] == 401
    assert outcomes[2]["provider_status_code"] == 500


def test_admin_usage_action_filter_excludes_other_actions(app_client) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(client, owner="filter-owner", team="filter-team")

    other_action_call = client.post(
        CHAT_COMPLETIONS_ROUTE,
        headers=gateway_headers(issued["secret"]),
        json={"model": "local-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert other_action_call.status_code == 200, other_action_call.text

    responses_call = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(),
    )
    assert responses_call.status_code == 200, responses_call.text

    filtered = usage_events(client, owner="filter-owner", team="filter-team", action="responses")
    assert filtered
    assert all(event["action"] == "responses" for event in filtered)
