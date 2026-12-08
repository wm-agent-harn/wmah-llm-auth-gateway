"""`remaining_days` on the console's key responses, end to end on real Redis.

The page decides "만료 임박" from this number, so it has to be the server's count, on the
server's clock -- the same rule the admin key list uses (tests/unit/test_key_remaining_days.py
holds the two copies together). Every response that carries a key carries it: the list, the
issue response and the revoke response all come from one projection.
"""

from __future__ import annotations

from llm_auth_gateway.vault import DEFAULT_SECRET_TTL_SECONDS, SECONDS_PER_DAY

from tests.conftest import admin_headers
from tests.integration.test_console_keys import issue, sign_in


CONSOLE_LIFETIME_DAYS = DEFAULT_SECRET_TTL_SECONDS // SECONDS_PER_DAY
# Any lifetime other than the console default, so a field that ignored the key's own
# expiry and reported the default could not pass.
ADMIN_TTL_DAYS = 7
CONSOLE_USER = "alice"
CONSOLE_TEAM = "wm-team"


def _listed(client) -> dict[str, dict]:
    response = client.get("/console/keys")
    assert response.status_code == 200, response.text
    return {key["kid"]: key for key in response.json()["keys"]}


def _admin_issue_for_console_user(client, project: str, ttl_days: int) -> dict:
    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={
            "owner": CONSOLE_USER,
            "team": CONSOLE_TEAM,
            "project": project,
            "ttl_days": ttl_days,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_a_key_issued_in_the_console_has_its_whole_lifetime_left(app_client) -> None:
    client, _upstream, _settings = app_client
    sign_in(client, CONSOLE_USER, CONSOLE_TEAM)

    issued = issue(client, project="console-project")

    assert issued.status_code == 201, issued.text
    assert issued.json()["remaining_days"] == CONSOLE_LIFETIME_DAYS
    assert _listed(client)[issued.json()["kid"]]["remaining_days"] == CONSOLE_LIFETIME_DAYS


def test_a_key_an_admin_issued_shows_its_own_lifetime(app_client) -> None:
    client, _upstream, _settings = app_client
    sign_in(client, CONSOLE_USER, CONSOLE_TEAM)

    kid = _admin_issue_for_console_user(client, "admin-project", ADMIN_TTL_DAYS)["kid"]

    listed = _listed(client)[kid]
    assert listed["status"] == "active"
    assert listed["remaining_days"] == ADMIN_TTL_DAYS


def test_a_revoked_key_has_no_days_left(app_client) -> None:
    client, _upstream, _settings = app_client
    sign_in(client, CONSOLE_USER, CONSOLE_TEAM)
    kid = issue(client, project="console-project").json()["kid"]

    revoked = client.post(f"/console/keys/{kid}/revoke")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    assert revoked.json()["remaining_days"] is None
    assert _listed(client)[kid]["remaining_days"] is None


def test_a_superseded_key_has_no_days_left(app_client) -> None:
    client, _upstream, _settings = app_client
    sign_in(client, CONSOLE_USER, CONSOLE_TEAM)
    old_kid = issue(client, project="console-project").json()["kid"]

    reissued = client.post(f"/admin/secrets/{old_kid}/reissue", headers=admin_headers())
    assert reissued.status_code == 200, reissued.text
    new_kid = reissued.json()["kid"]

    listed = _listed(client)
    assert listed[old_kid]["status"] == "superseded"
    assert listed[old_kid]["remaining_days"] is None
    # The replacement carries the old key's lifetime over, so it is a whole one again.
    assert listed[new_kid]["status"] == "active"
    assert listed[new_kid]["remaining_days"] == CONSOLE_LIFETIME_DAYS
