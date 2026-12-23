"""Every refused key gets the same 401 on every /v1 endpoint (#106).

The message now names a reason for most categories, but not for this one: a caller holding a
leaked key must not learn from the answer whether it is unknown, revoked, superseded or merely
expired. The reason is in the usage ledger, which only an operator reads.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from redis import Redis

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from llm_auth_gateway.secrets import SECRET_PREFIX
from tests.conftest import (
    admin_headers,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


ENDPOINTS = [
    ("POST", CHAT_COMPLETIONS_ROUTE, chat_payload()),
    ("POST", RESPONSES_ROUTE, {"model": "local-model", "input": "hello"}),
    ("GET", MODELS_ROUTE, None),
]


def _refused_authorizations(client, redis_url: str) -> dict[str, dict[str, str]]:
    revoked = issue_gateway_secret(client, owner="revoked-owner")
    assert client.post(
        f"/admin/secrets/{revoked['kid']}/revoke", headers=admin_headers()
    ).status_code == 200

    superseded = issue_gateway_secret(client, owner="superseded-owner")
    assert client.post(
        f"/admin/secrets/{superseded['kid']}/reissue", headers=admin_headers()
    ).status_code == 200

    expired = issue_gateway_secret(client, owner="expired-owner")
    raw = Redis.from_url(redis_url, decode_responses=True)
    try:
        raw.hset(
            client.app.state.vault.secret_key(expired["kid"]),
            "expires_at",
            (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        )
    finally:
        raw.close()

    # Well-formed secrets the vault refuses: a real kid with the wrong random part, and a kid
    # nothing was issued under.
    active = issue_gateway_secret(client, owner="active-owner")
    kid_prefix = f"{SECRET_PREFIX}_{active['kid']}_"
    random_length = len(active["secret"]) - len(kid_prefix)
    wrong_secret = kid_prefix + "A" * random_length
    unknown_kid = f"{SECRET_PREFIX}_{'Z' * len(active['kid'])}_{'A' * random_length}"

    return {
        "missing": {},
        "not_bearer": {"Authorization": f"Basic {active['secret']}"},
        "malformed": {"Authorization": "Bearer not-a-gateway-secret"},
        "unknown_kid": gateway_headers(unknown_kid),
        "wrong_secret": gateway_headers(wrong_secret),
        "revoked": gateway_headers(revoked["secret"]),
        "superseded": gateway_headers(superseded["secret"]),
        "expired": gateway_headers(expired["secret"]),
    }


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS)
def test_every_refused_key_gets_one_identical_401_whatever_the_reason(
    app_client, redis_url: str, method: str, path: str, body: dict[str, Any] | None
) -> None:
    client, upstream, _settings = app_client
    refused = _refused_authorizations(client, redis_url)

    errors = {}
    for reason, headers in refused.items():
        response = client.request(method, path, headers=headers, json=body)
        assert response.status_code == 401, (reason, response.text)
        error = response.json()["error"]
        assert response.headers["x-request-id"] == error["correlation_id"]
        errors[reason] = {key: value for key, value in error.items() if key != "correlation_id"}

    expected = {
        key: value
        for key, value in v1_error("unauthorized", "").items()
        if key != "correlation_id"
    }
    assert errors == dict.fromkeys(refused, expected)
    assert upstream.state.request_count == 0

    # The reasons the answer does not tell are all in the ledger.
    categories = {
        event["error_category"]
        for event in usage_events(client, limit=500)
        if event["route"] == path and event["event_type"] == "outcome"
    }
    assert categories == {
        "missing_bearer",
        "invalid_format",
        "unknown_kid",
        "invalid_secret",
        "revoked_secret",
        "superseded_secret",
        "expired_secret",
    }
