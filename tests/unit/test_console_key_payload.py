"""The console's key projection reads no clock; each handler reads it once per response.

Issue #78: remaining_days is computed against one clock read per response, together with the
status. `_key_payload` used to read the clock itself, so `GET /console/keys` read it once per
key, and only the comment inside it kept the two fields of one key on the same instant.
"""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable
from datetime import timedelta

import pytest

from llm_auth_gateway.routers import console
from llm_auth_gateway.vault import SecretStatus

# The record builder and the fixed instant the remaining-days parity test already uses, so
# both files judge the same records against the same clock.
from tests.unit.test_key_remaining_days import N_DAYS, NOW, _record


ONE_SECOND = timedelta(seconds=1)
KEY_HANDLERS = (console.list_my_keys, console.issue_my_key, console.revoke_my_key)
# Constructs whose body runs once per item: one `datetime.now(` written inside any of them is
# one source line but a clock read per key.
REPEATING = (
    ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp,
    ast.For, ast.AsyncFor, ast.While, ast.Lambda,
)


def _parsed(function: Callable[..., object]) -> ast.AST:
    """Parsed rather than searched as text, so a comment that names the call is not one."""
    return ast.parse(textwrap.dedent(inspect.getsource(function)))


def _clock_reads(tree: ast.AST) -> int:
    """`datetime.now(...)` calls anywhere under `tree`."""
    return sum(
        1
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "now"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "datetime"
    )


def test_a_key_one_second_from_expiry_is_active_with_one_day_left() -> None:
    payload = console._key_payload(_record(ONE_SECOND), NOW)

    assert payload["status"] == SecretStatus.ACTIVE.value
    assert payload["remaining_days"] == 1


@pytest.mark.parametrize(
    "past_expiry", [timedelta(0), ONE_SECOND], ids=["at-expiry", "after-expiry"]
)
def test_a_key_at_or_after_its_expiry_is_expired_with_no_days(past_expiry: timedelta) -> None:
    # The record expires one second after NOW; the handler's `now` is what moves past it.
    payload = console._key_payload(_record(ONE_SECOND), NOW + ONE_SECOND + past_expiry)

    assert payload["status"] == SecretStatus.EXPIRED.value
    assert payload["remaining_days"] is None


@pytest.mark.parametrize(
    "expires_in",
    [
        timedelta(days=-1),
        timedelta(0),
        ONE_SECOND,
        timedelta(days=N_DAYS),
        timedelta(days=N_DAYS) + ONE_SECOND,
    ],
    ids=["expired-a-day-ago", "expiring-now", "one-second-left", "n-days", "n-days-plus-1s"],
)
def test_status_and_remaining_days_agree_for_the_same_now(expires_in: timedelta) -> None:
    payload = console._key_payload(_record(expires_in), NOW)

    assert (payload["status"] == SecretStatus.ACTIVE.value) == (
        payload["remaining_days"] is not None
    ), payload


def test_the_projection_reads_no_clock_and_takes_the_handlers() -> None:
    assert list(inspect.signature(console._key_payload).parameters) == ["record", "now"]
    assert _clock_reads(_parsed(console._key_payload)) == 0


@pytest.mark.parametrize("handler", KEY_HANDLERS, ids=lambda handler: handler.__name__)
def test_each_key_handler_reads_the_clock_once(handler: Callable[..., object]) -> None:
    # list_my_keys is the one that matters most: one read for every key in the response, not
    # one per key -- so a read inside its comprehension fails here even though it is one call.
    tree = _parsed(handler)
    assert _clock_reads(tree) == 1
    repeated = [node for node in ast.walk(tree) if isinstance(node, REPEATING)]
    assert all(_clock_reads(node) == 0 for node in repeated), "the clock is read once per item"
