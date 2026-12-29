from __future__ import annotations

import json

import pytest

from llm_auth_gateway.schemas import ModelLifecycleEvent, UsageListResponse
from llm_auth_gateway.usage import (
    UsageEvent,
    UsageEventKind,
    UsageEventPhase,
    _normalize_event,
)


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


@pytest.mark.parametrize("grace_until", ["2026-06-18T12:35:00+00:00", None])
def test_a_supersede_event_says_until_when_the_old_key_works_only_if_it_does(
    grace_until: str | None,
) -> None:
    event = UsageEvent(
        event_kind=UsageEventKind.ADMIN_LIFECYCLE,
        correlation_id="corr-admin-124",
        route="/admin/secrets/lag_kid_old/reissue",
        kid="lag_kid_old",
        action="supersede",
        actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
        status_after="superseded",
        superseded_by_kid="lag_kid_new",
        grace_until=grace_until,
    )

    fields = event.to_redis_fields()

    assert fields.get("grace_until") == grace_until
    assert ("grace_until" in fields) is (grace_until is not None)
    (read,) = UsageListResponse(events=[_normalize_event("1-0", fields)]).events
    assert (read.grace_until, read.status_after) == (grace_until, "superseded")


ACTOR = {"kind": "admin_ui", "id": "alice"}
CHANGES = {"max_output_tokens": [None, 8000], "provider": ["azure", "my_vllm"]}


def _model_event(**overrides: object) -> UsageEvent:
    fields: dict[str, object] = {
        "event_kind": UsageEventKind.MODEL_LIFECYCLE,
        "correlation_id": "corr-model-123",
        "route": "/api/models/edit",
        "actor": ACTOR,
        "action": "update",
        "model": "demo-small",
        "changes": CHANGES,
    }
    return UsageEvent(**(fields | overrides))


def test_model_lifecycle_event_serializes_its_model_and_changes() -> None:
    fields = _model_event().to_redis_fields()

    assert fields["event_kind"] == "model_lifecycle"
    assert fields["action"] == "update"
    assert fields["route"] == "/api/models/edit"
    assert fields["model"] == "demo-small"
    assert json.loads(fields["actor"]) == ACTOR
    assert json.loads(fields["changes"]) == CHANGES
    assert {"phase", "event_type", "status_after", "provider"}.isdisjoint(fields)


@pytest.mark.parametrize("name", ["actor", "action", "model", "changes"])
def test_a_model_event_says_who_did_what_to_which_model(name: str) -> None:
    with pytest.raises(ValueError, match=f"^model lifecycle events require {name}$"):
        _model_event(**{name: None})


@pytest.mark.parametrize("kind", ["admin_ui", "bootstrap_admin_bearer", "gateway_start"])
def test_a_model_stream_entry_round_trips_through_the_response_model(kind: str) -> None:
    actor = {"kind": kind, "id": "someone"}
    normalized = _normalize_event("1757289600000-0", _model_event(actor=actor).to_redis_fields())

    (event,) = UsageListResponse.model_validate({"events": [normalized]}).events

    assert isinstance(event, ModelLifecycleEvent)
    assert event.actor.model_dump() == actor
    assert (event.action, event.route) == ("update", "/api/models/edit")
    assert (event.model, event.changes) == ("demo-small", CHANGES)


def _proxy_event(phase: UsageEventPhase, provider: str | None) -> UsageEvent:
    return UsageEvent(
        correlation_id="corr-123",
        route="/v1/chat/completions",
        phase=phase,
        model="demo-small",
        provider=provider,
    )


def test_an_outcome_names_the_provider_it_was_sent_to_and_reads_back() -> None:
    fields = _proxy_event(UsageEventPhase.OUTCOME, "azure").to_redis_fields()
    assert fields["provider"] == "azure"

    (event,) = UsageListResponse.model_validate(
        {"events": [_normalize_event("1757289600000-0", fields)]}
    ).events
    assert event.model_dump()["provider"] == "azure"

    # Refused before it reached one: no field in the stream, null in the answer.
    fields = _proxy_event(UsageEventPhase.OUTCOME, None).to_redis_fields()
    assert "provider" not in fields
    assert _normalize_event("1757289600000-1", fields)["provider"] is None


@pytest.mark.parametrize(
    ("kind", "action"),
    [
        (UsageEventKind.ADMIN_LIFECYCLE, "issue"),
        (UsageEventKind.ADMIN_LIFECYCLE, "revoke"),
        (UsageEventKind.CONSOLE_LIFECYCLE, "supersede"),
    ],
)
def test_only_a_supersede_can_say_until_when_a_key_works(kind: UsageEventKind, action: str) -> None:
    with pytest.raises(ValueError, match="only a supersede says until when a key works"):
        UsageEvent(
            event_kind=kind,
            correlation_id="corr-admin-125",
            route="/api/keys",
            actor=ACTOR,
            action=action,
            status_after="active",
            grace_until="2026-06-18T12:35:00+00:00",
        )


def test_only_an_outcome_can_name_a_provider() -> None:
    with pytest.raises(ValueError, match="only a proxy outcome names a provider"):
        _proxy_event(UsageEventPhase.ATTEMPT, "azure")
    with pytest.raises(ValueError, match="only a proxy outcome names a provider"):
        _model_event(provider="azure")
