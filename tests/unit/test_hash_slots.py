from __future__ import annotations

import pytest

from llm_auth_gateway.console_accounts import HashSlots


def test_slots_are_handed_out_up_to_the_configured_size() -> None:
    slots = HashSlots(2)

    assert slots.try_acquire() is True
    assert slots.try_acquire() is True
    assert slots.try_acquire() is False
    assert slots.free == 0


def test_release_returns_capacity() -> None:
    slots = HashSlots(1)
    assert slots.try_acquire() is True
    assert slots.try_acquire() is False

    slots.release()

    assert slots.free == 1
    assert slots.try_acquire() is True


def test_release_never_exceeds_size() -> None:
    # A double release (e.g. a finally running twice through a refactor) must not manufacture
    # capacity, or the limiter silently stops limiting.
    slots = HashSlots(1)
    slots.try_acquire()
    slots.release()
    slots.release()

    assert slots.free == 1


def test_size_must_be_at_least_one() -> None:
    with pytest.raises(ValueError):
        HashSlots(0)


def test_two_instances_do_not_share_capacity() -> None:
    # The property that matters for app.state: one app exhausting its pool must not refuse
    # work in another app built in the same process.
    first = HashSlots(1)
    second = HashSlots(1)

    assert first.try_acquire() is True
    assert first.try_acquire() is False
    assert second.try_acquire() is True
