from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.app import create_app
from llm_auth_gateway.config import Settings
from llm_auth_gateway.provider import RESPONSES_ROUTE
from tests.conftest import SENTINEL_ADMIN_TOKEN, SENTINEL_PEPPER, admin_headers, gateway_headers


def test_real_openai_compatible_provider_responses_e2e(redis_url, redis_key_prefix) -> None:
    provider_base_url = os.environ.get("LAG_E2E_PROVIDER_BASE_URL") or os.environ.get(
        "LAG_PROVIDER_BASE_URL"
    )
    provider_api_key = os.environ.get("LAG_E2E_PROVIDER_API_KEY") or os.environ.get(
        "LAG_PROVIDER_API_KEY"
    )
    model = os.environ.get("LAG_E2E_MODEL")
    if not provider_base_url or not provider_api_key or not model:
        pytest.skip(
            "AC-7 BLOCKED: set LAG_E2E_PROVIDER_BASE_URL, "
            "LAG_E2E_PROVIDER_API_KEY, and LAG_E2E_MODEL for real provider E2E"
        )

    settings = Settings(
        provider_base_url=provider_base_url,
        provider_api_key=provider_api_key,
        redis_url=redis_url,
        secret_pepper=SENTINEL_PEPPER,
        admin_token=SENTINEL_ADMIN_TOKEN,
        upstream_timeout_seconds=30,
        console_allowed_origins="https://testserver",
        redis_key_prefix=redis_key_prefix,
    )
    issue_payload = {
        "owner": "e2e-owner",
        "team": "e2e-team",
        "project": "provider-neutral",
        "label": "e2e",
    }

    with TestClient(create_app(settings)) as client:
        issued_response = client.post(
            "/admin/secrets",
            headers=admin_headers(),
            json=issue_payload,
        )
        assert issued_response.status_code == 201, issued_response.text
        issued = issued_response.json()
        assert issued["secret"].startswith("lag_sk_")
        assert issued["owner"] == issue_payload["owner"]
        assert issued["team"] == issue_payload["team"]
        assert issued["project"] == issue_payload["project"]
        assert issued["label"] == issue_payload["label"]
        assert issued["status"] == "active"
        assert issued["created_at"]
        assert issued["expires_at"]
        assert issued["revoked_at"] is None
        assert issued["superseded_at"] is None
        assert issued["superseded_by_kid"] is None
        assert issued["supersedes_kid"] is None
        assert "secret_hash" not in issued_response.text

        response = client.post(
            RESPONSES_ROUTE,
            headers=gateway_headers(issued["secret"]),
            json={
                "model": model,
                "input": "Respond with one short word.",
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"]
        assert body["output"]

        usage_response = client.get(
            "/admin/usage",
            headers=admin_headers(),
            params={
                "owner": issue_payload["owner"],
                "team": issue_payload["team"],
                "project": issue_payload["project"],
            },
        )
        assert usage_response.status_code == 200, usage_response.text
        events = usage_response.json()["events"]

        proxy_events = [
            event
            for event in events
            if event.get("kid") == issued["kid"]
            and event.get("route") == RESPONSES_ROUTE
            and event.get("phase") in {"attempt", "outcome"}
        ]
        assert [event["phase"] for event in proxy_events] == ["attempt", "outcome"]
        assert proxy_events[0]["correlation_id"] == proxy_events[1]["correlation_id"]
        for event in proxy_events:
            assert event["event_kind"] == "proxy_usage"
            assert event["kid"] == issued["kid"]
            assert event["owner"] == issue_payload["owner"]
            assert event["team"] == issue_payload["team"]
            assert event["project"] == issue_payload["project"]
            assert event["created_at"]
            assert "subject_id" not in event
            assert "subject_type" not in event

        outcome = proxy_events[-1]
        assert outcome["result"] == "success"
        assert outcome["http_status"] == 200
        assert outcome["provider_usage"]["total_tokens"] >= 1

        lifecycle_events = [
            event
            for event in events
            if event.get("kid") == issued["kid"]
            and event.get("route", "").startswith("/admin/secrets")
        ]
        assert lifecycle_events
        issue_event = next(event for event in lifecycle_events if event.get("action") == "issue")
        assert issue_event["event_kind"] == "admin_lifecycle"
        assert issue_event["created_at"]
        assert issue_event["owner"] == issue_payload["owner"]
        assert issue_event["team"] == issue_payload["team"]
        assert issue_event["project"] == issue_payload["project"]
        assert issue_event.get("label") == issue_payload["label"]
