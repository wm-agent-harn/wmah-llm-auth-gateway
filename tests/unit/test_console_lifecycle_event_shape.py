"""The write-side invariant for the third event kind (#57).

`admin_lifecycle` refuses an event with no actor, action or `status_after`, and that refusal
is what keeps every key event naming a key state. A console account event has no key, so it
cannot be held to `status_after` -- but dropping the check entirely would let the new kind be
written with no actor and no action at all, which is a row that records that something
happened without saying what or by whom. So the pair is asserted here: the fields an account
event does have are required, and the one it cannot have is not.
"""

from __future__ import annotations

import pytest

from llm_auth_gateway.schemas import ConsoleLifecycleEvent, UsageListResponse
from llm_auth_gateway.usage import UsageEvent, UsageEventKind, _normalize_event

ACTOR = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}


def _event(**overrides) -> UsageEvent:
    fields = {
        "event_kind": UsageEventKind.CONSOLE_LIFECYCLE,
        "correlation_id": "c1",
        "route": "/admin/console/users/bob",
        "owner": "bob",
        "team": "wm-team",
        "actor": ACTOR,
        "action": "delete",
    }
    fields.update(overrides)
    return UsageEvent(**fields)


def test_a_console_event_needs_an_actor_and_an_action() -> None:
    with pytest.raises(ValueError, match="console lifecycle events require action, actor"):
        _event(actor=None, action=None)
    with pytest.raises(ValueError, match="console lifecycle events require actor"):
        _event(actor=None)
    with pytest.raises(ValueError, match="console lifecycle events require action"):
        _event(action=None)


def test_a_console_event_does_not_need_a_status_after() -> None:
    """The asymmetry with `admin_lifecycle`, asserted rather than left to the reader."""
    event = _event()
    assert event.status_after is None
    fields = event.to_redis_fields()
    assert "status_after" not in fields
    assert fields["kid"] == ""
    assert fields["owner"] == "bob"
    assert fields["action"] == "delete"

    with pytest.raises(ValueError, match="admin lifecycle events require status_after"):
        UsageEvent(
            event_kind=UsageEventKind.ADMIN_LIFECYCLE,
            correlation_id="c1",
            route="/admin/secrets/k1/revoke",
            kid="k1",
            owner="bob",
            team="wm-team",
            actor=ACTOR,
            action="revoke",
        )


def test_a_console_stream_entry_round_trips_through_the_response_model() -> None:
    """The layer that a third discriminator tag actually breaks.

    `_normalize_event` never rejected an unknown kind -- it routes anything non-proxy through
    the lifecycle branch -- so the failure showed up only at the response model, as
    `union_tag_invalid`. This pins the fix at that layer.
    """
    normalized = _normalize_event("1757289600000-0", _event(action="offboard").to_redis_fields())
    parsed = UsageListResponse.model_validate({"events": [normalized]})
    (event,) = parsed.events
    assert isinstance(event, ConsoleLifecycleEvent)
    assert event.action == "offboard"
    assert event.owner == "bob"
    assert event.kid is None
    assert "status_after" not in event.model_dump()
