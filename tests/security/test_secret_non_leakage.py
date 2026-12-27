from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PROVIDER_KEY,
    admin_headers,
    chat_payload,
    gateway_headers,
)


def _issue_secret(
    client: TestClient,
    *,
    owner: str = "alice",
    team: str = "ml-platform",
    project: str | None = "project-alpha",
    label: str = "test",
) -> dict[str, object]:
    payload: dict[str, str] = {"owner": owner, "team": team, "label": label}
    if project is not None:
        payload["project"] = project
    response = client.post("/admin/secrets", headers=admin_headers(), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_provider_admin_and_gateway_secrets_absent_from_proxy_responses_logs_and_admin_audit_output(
    app_client,
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger="llm_auth_gateway")
    client, _upstream, _settings = app_client
    issued = _issue_secret(client)

    success = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )
    assert success.status_code == 200, success.text

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text

    revoked = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoked.status_code == 200, revoked.text

    failure = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )
    assert failure.status_code == 401, failure.text

    usage = client.get("/admin/usage", headers=admin_headers())
    assert usage.status_code == 200, usage.text

    combined = "\n".join([listed.text, revoked.text, usage.text, success.text, failure.text, caplog.text])
    assert SENTINEL_PROVIDER_KEY not in combined
    assert SENTINEL_ADMIN_TOKEN not in combined
    assert issued["secret"] not in combined
    assert "secret_hash" not in combined
    assert "secret_verifier" not in combined


def test_provider_response_is_sanitized_when_upstream_echoes_sentinel_secrets(app_client) -> None:
    client, upstream, _settings = app_client
    issued = _issue_secret(client)
    upstream.state.response_body = {
        "message": f"{SENTINEL_PROVIDER_KEY} {SENTINEL_ADMIN_TOKEN} {issued['secret']}"
    }

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )

    assert response.status_code == 200, response.text
    assert SENTINEL_PROVIDER_KEY not in response.text
    assert SENTINEL_ADMIN_TOKEN not in response.text
    assert issued["secret"] not in response.text
    assert "[REDACTED]" in response.text


@pytest.mark.parametrize("route", ["/v1/chat/completions", "/v1/responses"])
def test_an_answer_shaped_like_a_credential_reaches_the_caller_as_the_model_wrote_it(
    app_client, route: str
) -> None:
    client, upstream, _settings = app_client
    issued = _issue_secret(client)
    code = "def login(user: str, password: str) -> bool:"
    arguments = '{"password": null, "header": "Cookie: a=1"}'
    upstream.state.response_body = {
        "choices": [
            {
                "message": {
                    "content": code,
                    "tool_calls": [{"function": {"name": "run", "arguments": arguments}}],
                }
            }
        ],
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": code}]},
            {"type": "function_call", "name": "run", "arguments": arguments},
        ],
    }

    response = client.post(
        route, headers=gateway_headers(issued["secret"]), json=chat_payload()
    )

    assert response.status_code == 200, response.text
    assert response.json() == upstream.state.response_body
    returned = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(returned) == {"password": None, "header": "Cookie: a=1"}
