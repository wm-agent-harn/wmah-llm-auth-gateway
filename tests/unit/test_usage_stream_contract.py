"""The stream contract document against the code that writes the stream.

The consumer is another repository and reads the document, not the code, so a field, a kind or
an actor kind added here and not there is one nobody told it about.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

from llm_auth_gateway.claude_answer import _COMPLETE, _FINISH_REASONS, _usage
from llm_auth_gateway.openai_errors import (
    REASONING_DETAILS_REJECTED,
    RESPONSES_UNSUPPORTED,
    UNSUPPORTED_PARAMETER,
)
from llm_auth_gateway.schemas import AuditActor
from llm_auth_gateway.usage import UsageEvent, UsageEventKind, UsageEventPhase

CONTRACT = (
    Path(__file__).resolve().parents[2] / "docs" / "operations" / "usage-stream-contract.md"
).read_text(encoding="utf-8")
FIELD_ROW = re.compile(r"^\| (`[a-z_]+`(?:/`[a-z_]+`)*) \|", re.MULTILINE)


def _written_fields() -> set[str]:
    """Every field an event can put in the stream: a proxy outcome's, a model event's, and a
    gap marker's, each with all it may carry."""
    common = {"correlation_id": "c", "route": "r", "action": "a", "actor": {"kind": "k"}}
    lifecycle = {
        "action": "supersede",
        "status_after": "active",
        "label": "l",
        "revoked_at": "t",
        "superseded_at": "t",
        "superseded_by_kid": "k",
        "replaces_kid": "k",
        "grace_until": "t",
    }
    events = [
        UsageEvent(
            **common,
            phase=UsageEventPhase.OUTCOME,
            model="m",
            provider="p",
            result="success",
            http_status=200,
            error_category="e",
            provider_status_code=200,
            provider_usage={"total_tokens": 1},
        ),
        UsageEvent(**(common | lifecycle), event_kind=UsageEventKind.ADMIN_LIFECYCLE),
        UsageEvent(
            **common,
            event_kind=UsageEventKind.MODEL_LIFECYCLE,
            model="m",
            changes={"offered": [True, False]},
        ),
        UsageEvent(
            correlation_id="c",
            route="r",
            event_kind=UsageEventKind.LEDGER_GAP,
            lost_event_count=1,
            lost_window_start="t",
        ),
    ]
    return {name for event in events for name in event.to_redis_fields()}


def test_the_contract_lists_every_field_the_gateway_writes_and_counts_them() -> None:
    section = CONTRACT.split("## 필드 전수", 1)[1].split("\n### `console_lifecycle`", 1)[0]
    listed = [name for row in FIELD_ROW.findall(section) for name in re.findall(r"[a-z_]+", row)]

    assert sorted(listed) == sorted(_written_fields())
    assert f"## 필드 전수 ({len(listed)}종)" in CONTRACT


def test_the_contract_names_every_event_kind_and_actor_kind() -> None:
    (kinds_row,) = re.findall(r"^\| `event_kind` \| discriminator: .*$", CONTRACT, re.MULTILINE)
    (actor_row,) = re.findall(r"^\| `actor` \| .*`kind`: .*$", CONTRACT, re.MULTILINE)

    assert set(re.findall(r"`([a-z_]+)`", kinds_row)) - {"event_kind"} == set(UsageEventKind)
    for kind in get_args(AuditActor.model_fields["kind"].annotation):
        assert f"`{kind}`" in actor_row


def _values_named_for(field: str) -> set[str]:
    (row,) = re.findall(rf"^\| `{field}` \| .*$", CONTRACT, re.MULTILINE)
    return set(re.findall(r"[a-z_]+", row))


def test_the_contract_says_that_a_replaced_key_may_still_work() -> None:
    (status_row,) = re.findall(r"^\| `status_after` \| lifecycle \| .*$", CONTRACT, re.MULTILINE)

    assert "`supersede`는 언제나 `superseded`이고, " in status_row
    assert "`grace_until`이 있으면 그 키는 그 시각까지 인증된다" in status_row
    assert "superseded_at" in _values_named_for("grace_until")


def test_the_contract_names_what_a_claude_model_records() -> None:
    refused = {UNSUPPORTED_PARAMETER, REASONING_DETAILS_REJECTED, RESPONSES_UNSUPPORTED}
    unfinished = {
        stop_reason
        for stop_reason, finish_reason in _FINISH_REASONS.items()
        if finish_reason not in _COMPLETE
    }
    counted = {
        name
        for name, value in _usage({}).items()
        for name in (name, *(value if isinstance(value, dict) else ()))
    }

    assert refused <= _values_named_for("result")
    assert refused | unfinished | {"unknown_stop_reason"} <= _values_named_for("error_category")
    # Of the provider's own codes the one that an operator has to act on.
    assert {"error_code", "enforced_spend_limit_reached"} <= _values_named_for("error_category")
    assert counted <= _values_named_for("provider_usage")
