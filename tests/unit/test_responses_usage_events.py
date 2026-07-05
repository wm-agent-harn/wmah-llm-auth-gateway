from __future__ import annotations

import json

from llm_auth_gateway.usage import UsageEvent, UsageEventKind, UsageEventPhase


def test_responses_proxy_usage_event_serializes_typed_usage_fields() -> None:
    event = UsageEvent(
        event_kind=UsageEventKind.PROXY_USAGE,
        phase=UsageEventPhase.OUTCOME,
        correlation_id="corr-789",
        route="/v1/responses",
        kid="lag_kid_123",
        owner="alice",
        team="ml-platform",
        project="evals",
        action="responses",
        model="local-model",
        result="success",
        http_status=200,
        provider_status_code=200,
        provider_usage={"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
        occurred_at="2026-06-17T12:34:56+00:00",
    )

    fields = event.to_redis_fields()

    assert fields["event_kind"] == "proxy_usage"
    assert fields["phase"] == "outcome"
    assert fields["event_type"] == "outcome"
    assert fields["correlation_id"] == "corr-789"
    assert fields["route"] == "/v1/responses"
    assert fields["kid"] == "lag_kid_123"
    assert fields["owner"] == "alice"
    assert fields["team"] == "ml-platform"
    assert fields["project"] == "evals"
    assert fields["action"] == "responses"
    assert fields["model"] == "local-model"
    assert fields["result"] == "success"
    assert fields["http_status"] == "200"
    assert fields["provider_status_code"] == "200"
    assert fields["occurred_at"] == "2026-06-17T12:34:56+00:00"
    assert json.loads(fields["provider_usage"]) == {
        "input_tokens": 3,
        "output_tokens": 5,
        "total_tokens": 8,
    }
