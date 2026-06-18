from __future__ import annotations

from tests.conftest import SENTINEL_PROVIDER_KEY, chat_payload, gateway_headers, issue_gateway_secret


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
