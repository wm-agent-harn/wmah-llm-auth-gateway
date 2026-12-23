from __future__ import annotations

from tests.conftest import (
    admin_headers,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


def test_missing_invalid_and_revoked_secrets_reject_before_provider(app_client) -> None:
    client, upstream, _settings = app_client

    missing = client.post("/v1/chat/completions", json=chat_payload())
    invalid = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer not-a-gateway-secret"},
        json=chat_payload(),
    )

    issued = issue_gateway_secret(client)
    revoke = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoke.status_code == 200, revoke.text
    revoked = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )

    assert [missing.status_code, invalid.status_code, revoked.status_code] == [401, 401, 401]
    for response in (missing, invalid, revoked):
        payload = response.json()
        assert "detail" not in payload
        assert payload["error"] == v1_error("unauthorized", payload["error"]["correlation_id"])
        assert response.headers["x-request-id"] == payload["error"]["correlation_id"]
        assert isinstance(payload["error"]["correlation_id"], str)
        assert payload["error"]["correlation_id"]

    assert upstream.state.request_count == 0
    assert [event["result"] for event in usage_events(client) if event["event_type"] == "outcome"] == [
        "auth_failure",
        "auth_failure",
        "auth_failure",
    ]