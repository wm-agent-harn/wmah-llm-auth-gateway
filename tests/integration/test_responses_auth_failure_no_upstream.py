from __future__ import annotations

from typing import Any

from tests.conftest import admin_headers, gateway_headers, issue_gateway_secret, usage_events


def responses_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "local-model",
        "input": "hello",
    }
    payload.update(overrides)
    return payload


def test_missing_invalid_and_revoked_secrets_reject_before_provider(app_client) -> None:
    client, upstream, _settings = app_client

    missing = client.post("/v1/responses", json=responses_payload())
    invalid = client.post(
        "/v1/responses",
        headers={"Authorization": "Bearer not-a-gateway-secret"},
        json=responses_payload(),
    )

    issued = issue_gateway_secret(client)
    revoke = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoke.status_code == 200, revoke.text
    revoked = client.post(
        "/v1/responses",
        headers=gateway_headers(issued["secret"]),
        json=responses_payload(),
    )

    assert [missing.status_code, invalid.status_code, revoked.status_code] == [401, 401, 401]
    for response in (missing, invalid, revoked):
        payload = response.json()
        assert "detail" not in payload
        assert payload["error"] == {
            "type": "unauthorized",
            "message": "request rejected by LLM Auth Gateway",
            "correlation_id": payload["error"]["correlation_id"],
        }
        assert isinstance(payload["error"]["correlation_id"], str)
        assert payload["error"]["correlation_id"]

    assert upstream.state.request_count == 0
    assert [event["result"] for event in usage_events(client) if event["event_type"] == "outcome"] == [
        "auth_failure",
        "auth_failure",
        "auth_failure",
    ]


def test_malformed_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post(
        "/v1/responses",
        content=b'{"model": "local-model", "input": [',
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 401
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"] == {
        "type": "unauthorized",
        "message": "request rejected by LLM Auth Gateway",
        "correlation_id": payload["error"]["correlation_id"],
    }

    assert upstream.state.request_count == 0
    events = [event for event in usage_events(client) if event["action"] == "responses"]
    assert sorted(event["event_type"] for event in events) == ["attempt", "outcome"]
    outcome = next(event for event in events if event["event_type"] == "outcome")
    assert outcome["result"] == "auth_failure"
    assert outcome["model"] is None


def test_empty_body_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post("/v1/responses")

    assert response.status_code == 401
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"]["type"] == "unauthorized"

    assert upstream.state.request_count == 0
    outcomes = [
        event
        for event in usage_events(client)
        if event["action"] == "responses" and event["event_type"] == "outcome"
    ]
    assert [event["result"] for event in outcomes] == ["auth_failure"]


def test_non_json_content_type_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post(
        "/v1/responses",
        content=b'{"model": "local-model", "input": "hello"}',
        headers={"content-type": "text/plain"},
    )

    assert response.status_code == 401
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"]["type"] == "unauthorized"

    assert upstream.state.request_count == 0
    outcomes = [
        event
        for event in usage_events(client)
        if event["action"] == "responses" and event["event_type"] == "outcome"
    ]
    assert [event["result"] for event in outcomes] == ["auth_failure"]


def test_non_utf8_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post(
        "/v1/responses",
        content=b"\xff\xfe{",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 401
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"]["type"] == "unauthorized"

    assert upstream.state.request_count == 0
    outcomes = [
        event
        for event in usage_events(client)
        if event["action"] == "responses" and event["event_type"] == "outcome"
    ]
    assert [event["result"] for event in outcomes] == ["auth_failure"]
    assert outcomes[0]["model"] is None
