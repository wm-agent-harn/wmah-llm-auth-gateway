"""`vault.remaining_days` against the admin app's `_remaining_days`, case by case.

The console and the admin key list both report days left on a key, and a person who sees one
number in each would be right to trust neither. The gateway cannot import the admin app (its
`psycopg` dependency is only an extra), so the rule exists twice; this test is what holds the
two copies together until one delegates to the other. A test may import the admin app: the
dev group installs `psycopg`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from llm_auth_gateway.admin_app.app import _remaining_days as admin_remaining_days
from llm_auth_gateway.vault import SecretRecord, SecretStatus, remaining_days


NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
# Any whole number of days works for the boundary cases; the day count is not the point.
N_DAYS = 7
LIFETIME = timedelta(days=30)


def _record(
    expires_in: timedelta,
    *,
    revoked: bool = False,
    superseded: bool = False,
) -> SecretRecord:
    expires_at = NOW + expires_in
    stamp = NOW.isoformat()
    return SecretRecord(
        kid="kid0000000000001",
        owner="alice",
        team="wm-team",
        project_key="",
        label=None,
        secret_hash="0" * 64,
        status=SecretStatus.SUPERSEDED if superseded else SecretStatus.ACTIVE,
        created_at=(expires_at - LIFETIME).isoformat(),
        expires_at=expires_at.isoformat(),
        revoked_at=stamp if revoked else None,
        superseded_at=stamp if superseded else None,
        superseded_by_kid="kid0000000000002" if superseded else None,
        supersedes_kid=None,
    )


CASES = [
    # Expiring exactly now is already expired: `effective_status` uses `expires_at <= now`.
    pytest.param(_record(timedelta(0)), None, id="0s-left-is-expired"),
    pytest.param(_record(timedelta(seconds=1)), 1, id="1s-left-counts-as-a-day"),
    pytest.param(_record(timedelta(days=N_DAYS)), N_DAYS, id="exactly-n-days"),
    pytest.param(
        _record(timedelta(days=N_DAYS, seconds=1)), N_DAYS + 1, id="n-days-plus-1s"
    ),
    pytest.param(_record(timedelta(days=-1)), None, id="already-expired"),
    pytest.param(_record(timedelta(days=N_DAYS), revoked=True), None, id="revoked"),
    pytest.param(_record(timedelta(days=N_DAYS), superseded=True), None, id="superseded"),
]


@pytest.mark.parametrize(("record", "expected"), CASES)
def test_console_and_admin_count_the_same_days(record: SecretRecord, expected: int | None) -> None:
    # AC-24 (parity) and AC-23 (the rule itself).
    console_days = remaining_days(record, NOW)

    assert console_days == admin_remaining_days(record, NOW)
    assert console_days == expected
