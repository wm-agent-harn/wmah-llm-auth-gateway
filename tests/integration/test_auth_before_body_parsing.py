from __future__ import annotations

from tests.conftest import gateway_headers, issue_gateway_secret, usage_events


def test_malformed_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post(
        "/v1/chat/completions",
        content=b'{"model": "local-model", "messages": [',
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
    events = [event for event in usage_events(client) if event["action"] == "chat_completions"]
    assert sorted(event["event_type"] for event in events) == ["attempt", "outcome"]
    outcome = next(event for event in events if event["event_type"] == "outcome")
    assert outcome["result"] == "auth_failure"
    assert outcome["model"] is None


def test_empty_body_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post("/v1/chat/completions")

    assert response.status_code == 401
    payload = response.json()
    assert "detail" not in payload
    assert payload["error"]["type"] == "unauthorized"

    assert upstream.state.request_count == 0
    outcomes = [
        event
        for event in usage_events(client)
        if event["action"] == "chat_completions" and event["event_type"] == "outcome"
    ]
    assert [event["result"] for event in outcomes] == ["auth_failure"]


def test_malformed_authenticated_request_keeps_validation_behavior(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    malformed = client.post(
        "/v1/chat/completions",
        content=b'{"model": "local-model", "messages": [',
        headers={**gateway_headers(issued["secret"]), "content-type": "application/json"},
    )
    non_dict = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=["not", "a", "dict"],
    )
    empty = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
    )

    assert [malformed.status_code, non_dict.status_code, empty.status_code] == [422, 422, 422]
    for response in (malformed, non_dict, empty):
        assert "detail" in response.json()

    assert upstream.state.request_count == 0
    proxy_events = [
        event for event in usage_events(client) if event["action"] == "chat_completions"
    ]
    assert proxy_events == []


def test_authenticated_non_json_content_type_keeps_validation_behavior(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        content=b'{"model": "local-model", "messages": []}',
        headers={**gateway_headers(issued["secret"]), "content-type": "text/plain"},
    )

    assert response.status_code == 422
    assert "detail" in response.json()
    assert upstream.state.request_count == 0
    proxy_events = [
        event for event in usage_events(client) if event["action"] == "chat_completions"
    ]
    assert proxy_events == []


def test_authenticated_non_utf8_body_is_client_error(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        content=b"\xff\xfe{",
        headers={**gateway_headers(issued["secret"]), "content-type": "application/json"},
    )

    assert response.status_code == 400
    assert "detail" in response.json()
    assert upstream.state.request_count == 0
    proxy_events = [
        event for event in usage_events(client) if event["action"] == "chat_completions"
    ]
    assert proxy_events == []


def test_non_utf8_unauthenticated_request_hits_auth_boundary_first(app_client) -> None:
    client, upstream, _settings = app_client

    response = client.post(
        "/v1/chat/completions",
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
        if event["action"] == "chat_completions" and event["event_type"] == "outcome"
    ]
    assert [event["result"] for event in outcomes] == ["auth_failure"]
    assert outcomes[0]["model"] is None
