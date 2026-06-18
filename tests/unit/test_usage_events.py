from __future__ import annotations

import json

from llm_auth_gateway.usage import UsageEvent, UsageEventKind, UsageEventPhase


def test_proxy_usage_event_serializes_typed_usage_fields() -> None:
    event = UsageEvent(
        event_kind=UsageEventKind.PROXY_USAGE,
        phase=UsageEventPhase.OUTCOME,
        correlation_id="corr-123",
        route="/v1/chat/completions",
        kid="lag_kid_123",
        owner="alice",
        team="ml-platform",
        project="evals",
        action="chat_completions",
        model="local-model",
        result="success",
        http_status=200,
        provider_status_code=200,
        provider_usage={"completion_tokens": 1, "prompt_tokens": 1, "total_tokens": 2},
        occurred_at="2026-06-17T12:34:56+00:00",
    )

    fields = event.to_redis_fields()

    assert fields["event_kind"] == "proxy_usage"
    assert fields["phase"] == "outcome"
    assert fields["event_type"] == "outcome"
    assert fields["correlation_id"] == "corr-123"
    assert fields["route"] == "/v1/chat/completions"
    assert fields["kid"] == "lag_kid_123"
    assert fields["owner"] == "alice"
    assert fields["team"] == "ml-platform"
    assert fields["project"] == "evals"
    assert fields["action"] == "chat_completions"
    assert fields["model"] == "local-model"
    assert fields["result"] == "success"
    assert fields["http_status"] == "200"
    assert fields["provider_status_code"] == "200"
    assert fields["occurred_at"] == "2026-06-17T12:34:56+00:00"
    assert json.loads(fields["provider_usage"]) == {
        "completion_tokens": 1,
        "prompt_tokens": 1,
        "total_tokens": 2,
    }


def test_admin_lifecycle_event_serializes_actor_and_reissue_metadata() -> None:
    event = UsageEvent(
        event_kind=UsageEventKind.ADMIN_LIFECYCLE,
        correlation_id="corr-admin-123",
        route="/admin/secrets/lag_kid_old/reissue",
        kid="lag_kid_new",
        owner="alice",
        team="ml-platform",
        project="evals",
        label="ci",
        action="issue",
        actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
        status_after="active",
        replaces_kid="lag_kid_old",
        occurred_at="2026-06-17T12:35:00+00:00",
    )

    fields = event.to_redis_fields()

    assert fields["event_kind"] == "admin_lifecycle"
    assert fields["correlation_id"] == "corr-admin-123"
    assert fields["kid"] == "lag_kid_new"
    assert fields["owner"] == "alice"
    assert fields["team"] == "ml-platform"
    assert fields["project"] == "evals"
    assert fields["label"] == "ci"
    assert fields["action"] == "issue"
    assert fields["status_after"] == "active"
    assert fields["replaces_kid"] == "lag_kid_old"
    assert fields["occurred_at"] == "2026-06-17T12:35:00+00:00"
    assert json.loads(fields["actor"]) == {
        "id": "bootstrap_admin",
        "kind": "bootstrap_admin_bearer",
    }
