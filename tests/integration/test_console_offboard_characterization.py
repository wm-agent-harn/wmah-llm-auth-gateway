"""Two properties of the offboarding that nothing else in the suite can see (#63).

Both were found by mutating the router on `dev` and watching the existing offboard and
ledger tests stay green:

- **O2** -- the second sweep minting its own correlation id. The shared-correlation test in
  `test_console_account_lifecycle_audit.py` only ever has keys that existed before the
  call, so every revoke it sees comes from the *first* sweep.
- **O5** -- the `lag_console_account_offboarded` line disappearing. The only test that reads
  it asserts its absence on the 404 path, which a deleted line satisfies.

They are written against the router as it stands, before the offboarding moves into a shared
operation, so the move is checked against behaviour that was pinned first.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import admin_headers, usage_events

AUDIT_LOGGER = "llm_auth_gateway.audit"


def create_account(client: TestClient, username: str, team: str = "wm-team") -> None:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text


def issue_key(client: TestClient, owner: str, team: str, project: str) -> str:
    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": owner, "team": team, "project": project, "label": "characterization"},
    )
    assert response.status_code == 201, response.text
    return response.json()["kid"]


class IssuesOneKeyDuringTheFirstSweep:
    """A vault that issues one more key for the holder right after the first revoke.

    The first sweep reads its list before revoking anything, so a key created here is only
    reachable by the second sweep -- which is the sweep whose events this file is about.
    """

    def __init__(self, inner, *, owner: str, team: str, project: str, pepper: str) -> None:
        self._inner = inner
        self._owner, self._team, self._project, self._pepper = owner, team, project, pepper
        self._armed = True
        self.issued_kid: str | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def revoke_secret(self, kid: str):
        result = await self._inner.revoke_secret(kid)
        if self._armed:
            self._armed = False
            from llm_auth_gateway.secrets import generate_gateway_secret

            record = await self._inner.create_secret_record(
                parts=generate_gateway_secret(),
                pepper=self._pepper,
                owner=self._owner,
                team=self._team,
                project=self._project,
                label="first-sweep-window",
                ttl_seconds=3600,
            )
            self.issued_kid = record.kid
        return result


def test_a_revoke_from_the_second_sweep_shares_the_offboarding_correlation(app_client) -> None:
    """O2: the late revoke must read as part of the same act, not as a stray revoke.

    An operator reconstructing an offboarding from the ledger groups by correlation id. A
    second sweep with its own id would leave the key it caught looking like an unrelated
    revoke, on the one key that most needs explaining -- it was issued during the offboarding.
    """
    client, _upstream, settings = app_client
    app = client.app
    create_account(client, "gina")
    issue_key(client, "gina", "wm-team", "p1")

    from llm_auth_gateway.dependencies import get_vault

    racing = IssuesOneKeyDuringTheFirstSweep(
        app.state.vault,
        owner="gina",
        team="wm-team",
        project="p2",
        pepper=settings.secret_pepper,
    )
    previous = app.dependency_overrides.get(get_vault)
    app.dependency_overrides[get_vault] = lambda: racing
    try:
        response = client.post("/admin/console/users/gina/offboard", headers=admin_headers())
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_vault, None)
        else:
            app.dependency_overrides[get_vault] = previous

    assert racing.issued_kid is not None, "the probe never issued a key inside the window"
    assert response.status_code == 200, response.text
    assert racing.issued_kid in response.json()["revoked_kids"], response.text

    (late_revoke,) = usage_events(
        client, event_kind="admin_lifecycle", action="revoke", kid=racing.issued_kid
    )
    (ledger,) = [
        event
        for event in usage_events(client, event_kind="console_lifecycle", owner="gina")
        if event["action"] == "offboard"
    ]
    assert late_revoke["correlation_id"] == ledger["correlation_id"], (
        "the key caught by the second sweep is recorded under a different act than the "
        "offboarding that revoked it"
    )


def test_a_successful_offboarding_logs_its_line_once_with_the_count(app_client, caplog) -> None:
    """O5: the success line, asserted present -- the existing test only asserts it absent.

    It is the only record that carries the revoked count next to the correlation id, and it
    is written once per offboarding: a second copy would double-count in any log-based tally.
    """
    client, _upstream, _settings = app_client
    create_account(client, "hana")
    issue_key(client, "hana", "wm-team", "p1")
    issue_key(client, "hana", "wm-team", "p2")

    with caplog.at_level("INFO", logger=AUDIT_LOGGER):
        response = client.post("/admin/console/users/hana/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text

    lines = [
        record
        for record in caplog.records
        if record.name == AUDIT_LOGGER and record.getMessage() == "lag_console_account_offboarded"
    ]
    assert len(lines) == 1, [record.getMessage() for record in caplog.records]
    (line,) = lines
    assert line.lag_revoked_count == 2
    assert line.lag_route == "/admin/console/users/hana/offboard"

    (ledger,) = [
        event
        for event in usage_events(client, event_kind="console_lifecycle", owner="hana")
        if event["action"] == "offboard"
    ]
    assert line.lag_correlation_id == ledger["correlation_id"]
