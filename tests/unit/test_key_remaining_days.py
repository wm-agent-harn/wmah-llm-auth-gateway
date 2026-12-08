"""`vault.remaining_days`, case by case, and the one place both key lists read it from.

The console and the admin key list both report days left on a key, and a person who sees one
number in each would be right to trust neither. The rule is defined once, in the vault: the
console's projection calls it, and so does the admin app's -- the gateway cannot import the
admin app (its `psycopg` is only an extra), but the admin app can import the vault. A test
may import the admin app: the dev group installs `psycopg`.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from llm_auth_gateway.admin_app import app as admin_app
from llm_auth_gateway.vault import SecretRecord, remaining_days
from tests.conftest import KEY_N_DAYS, KEY_NOW, key_record


CASES = [
    # Expiring exactly now is already expired: `effective_status` uses `expires_at <= now`.
    pytest.param(key_record(timedelta(0)), None, id="0s-left-is-expired"),
    pytest.param(key_record(timedelta(seconds=1)), 1, id="1s-left-counts-as-a-day"),
    pytest.param(key_record(timedelta(days=KEY_N_DAYS)), KEY_N_DAYS, id="exactly-n-days"),
    pytest.param(
        key_record(timedelta(days=KEY_N_DAYS, seconds=1)), KEY_N_DAYS + 1, id="n-days-plus-1s"
    ),
    pytest.param(key_record(timedelta(days=-1)), None, id="already-expired"),
    pytest.param(key_record(timedelta(days=KEY_N_DAYS), revoked=True), None, id="revoked"),
    pytest.param(
        key_record(timedelta(days=KEY_N_DAYS), superseded=True), None, id="superseded"
    ),
]


@pytest.mark.parametrize(("record", "expected"), CASES)
def test_the_days_left_on_a_key(record: SecretRecord, expected: int | None) -> None:
    # AC-23: the rule itself.
    assert remaining_days(record, KEY_NOW) == expected


def test_the_admin_key_list_calls_the_vaults_rule_rather_than_a_copy_of_it() -> None:
    # One definition, so there is no second copy for a test to hold in step with the first.
    assert admin_app.remaining_days is remaining_days
    assert not hasattr(admin_app, "_remaining_days")
    record = key_record(timedelta(days=KEY_N_DAYS, seconds=1))
    assert admin_app._key(record, KEY_NOW)["remaining_days"] == KEY_N_DAYS + 1
