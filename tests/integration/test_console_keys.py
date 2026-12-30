from __future__ import annotations

import pytest

from llm_auth_gateway import admin_ops
from llm_auth_gateway.console_sessions import SESSION_COOKIE_NAME
from llm_auth_gateway.dependencies import get_console_accounts
from llm_auth_gateway.routers.admin import BOOTSTRAP_ADMIN_ACTOR

from tests.conftest import admin_headers
from tests.integration.test_console_session import create_account, login


def sign_in(client, username: str = "alice", team: str = "wm-team") -> None:
    password = create_account(client, username=username, team=team)
    assert login(client, username, password).status_code == 200


def issue(client, **payload):
    body = {"project": None, "label": None}
    body.update(payload)
    return client.post("/console/keys", json=body)


def test_issue_returns_the_secret_once_and_never_again(app_client) -> None:
    # AC-18.
    client, _upstream, _settings = app_client
    sign_in(client)

    created = issue(client, project="wmah-agent", label="local")
    assert created.status_code == 201, created.text
    secret = created.json()["secret"]
    assert secret.startswith("lag_sk_")

    listed = client.get("/console/keys")
    assert listed.status_code == 200, listed.text
    assert secret not in listed.text
    assert "secret" not in listed.json()["keys"][0]


def test_owner_and_team_are_taken_from_the_session_not_the_request(app_client) -> None:
    # AC-17. The schema has neither an owner nor a team field, so a forged one cannot even
    # parse. Both are checked: a client-controlled team would place the key in another team's
    # no-overlap scope, which is the same forgery as a client-controlled owner.
    client, _upstream, _settings = app_client
    sign_in(client)

    for forged_field, forged_value in (("owner", "someone-else"), ("team", "other-team")):
        forged = client.post(
            "/console/keys",
            json={"project": "p", "label": "l", forged_field: forged_value},
        )
        assert forged.status_code == 422, f"{forged_field}: {forged.text}"

    assert issue(client, project="p").status_code == 201
    admin_view = client.get("/admin/secrets", headers=admin_headers())
    records = admin_view.json()["secrets"]
    assert {record["owner"] for record in records} == {"alice"}
    assert {record["team"] for record in records} == {"wm-team"}


def test_a_user_sees_only_their_own_keys(app_client) -> None:
    # AC-16, the property the whole console rests on.
    client, _upstream, _settings = app_client

    sign_in(client, "alice", "wm-team")
    assert issue(client, project="alice-project").status_code == 201
    alice_keys = client.get("/console/keys").json()["keys"]
    assert len(alice_keys) == 1
    client.post("/console/logout")

    sign_in(client, "bob", "wm-team")
    assert issue(client, project="bob-project").status_code == 201
    bob_keys = client.get("/console/keys").json()["keys"]

    assert [key["project"] for key in bob_keys] == ["bob-project"]
    assert alice_keys[0]["kid"] not in {key["kid"] for key in bob_keys}


def test_revoking_another_users_key_is_indistinguishable_from_a_missing_key(
    app_client,
) -> None:
    # AC-19. Answering 403 for a real kid and 404 for a fake one would make the endpoint a
    # kid-existence oracle.
    client, _upstream, _settings = app_client

    sign_in(client, "alice", "wm-team")
    alice_kid = issue(client, project="alice-project").json()["kid"]
    client.post("/console/logout")

    sign_in(client, "bob", "wm-team")
    foreign = client.post(f"/console/keys/{alice_kid}/revoke")
    missing = client.post("/console/keys/doesnotexist000/revoke")

    assert foreign.status_code == 404, foreign.text
    assert foreign.status_code == missing.status_code
    assert foreign.json() == missing.json()


def test_revoke_marks_the_key_revoked_and_it_stays_listed(app_client) -> None:
    client, _upstream, _settings = app_client
    sign_in(client)
    kid = issue(client, project="p").json()["kid"]

    revoked = client.post(f"/console/keys/{kid}/revoke")

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    listed = client.get("/console/keys").json()["keys"]
    assert [(key["kid"], key["status"]) for key in listed] == [(kid, "revoked")]


def test_duplicate_active_scope_surfaces_a_usable_conflict(app_client) -> None:
    # AC-20.
    client, _upstream, _settings = app_client
    sign_in(client)
    assert issue(client, project="same-project").status_code == 201

    duplicate = issue(client, project="same-project")

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["error"] == "active_secret_exists"
    # Usable means the refusal names the key to revoke. The code alone says only that
    # something of theirs is in the way, which a person holding several keys cannot act on.
    held = client.get("/console/keys").json()["keys"][0]["kid"]
    assert duplicate.json()["detail"]["kid"] == held
    # The refused slot travels with the refusal. The browser cannot re-derive it: the field
    # it was submitted from stays editable while the request is in flight.
    assert duplicate.json()["detail"]["project"] == "same-project"

    # ...and revoking frees the scope, which is what the message tells the user to do.
    kid = client.get("/console/keys").json()["keys"][0]["kid"]
    assert client.post(f"/console/keys/{kid}/revoke").status_code == 200
    assert issue(client, project="same-project").status_code == 201


def test_a_conflict_with_no_project_says_so_rather_than_naming_one(app_client) -> None:
    # The empty project is a scope slot of its own (canonical_project_key), so this refusal is
    # reached by people who never named a project -- and the screen picks its wording from
    # what the server reports, not from a field it would be guessing at.
    client, _upstream, _settings = app_client
    sign_in(client)
    assert issue(client).status_code == 201

    duplicate = issue(client)

    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["project"] == ""


def test_a_conflict_can_only_ever_be_with_your_own_key(app_client) -> None:
    """Naming the conflicting kid is safe because the scope is per owner, not per project.

    If two people could contend for one project slot, the refusal would hand one of them a
    kid belonging to the other -- the same oracle that revoke is careful not to be.
    """
    client, _upstream, _settings = app_client

    sign_in(client, "alice", "wm-team")
    alice_kid = issue(client, project="shared-name").json()["kid"]
    client.post("/console/logout")

    sign_in(client, "bob", "wm-team")
    bobs_turn = issue(client, project="shared-name")

    assert bobs_turn.status_code == 201, bobs_turn.text
    assert bobs_turn.json()["kid"] != alice_kid

    # And bob's own second attempt is refused with bob's kid, never alice's.
    assert issue(client, project="shared-name").json()["detail"]["kid"] == bobs_turn.json()["kid"]


def test_console_key_events_are_attributed_to_a_real_person(app_client) -> None:
    # AC-24 and AC-25: the console path closes the actor-attribution gap that /admin/*
    # still has, and both actor kinds coexist in one feed.
    client, _upstream, _settings = app_client

    admin_issued = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": "admin-owner", "team": "admin-team", "label": "via-admin"},
    )
    assert admin_issued.status_code == 201, admin_issued.text

    sign_in(client)
    kid = issue(client, project="p").json()["kid"]
    assert client.post(f"/console/keys/{kid}/revoke").status_code == 200

    events = client.get(
        "/admin/usage", headers=admin_headers(), params={"event_kind": "admin_lifecycle"}
    ).json()["events"]

    console_events = [e for e in events if e["actor"]["kind"] == "console_user"]
    admin_events = [e for e in events if e["actor"]["kind"] == "bootstrap_admin_bearer"]

    assert {e["action"] for e in console_events} == {"issue", "revoke"}
    assert {e["actor"]["id"] for e in console_events} == {"alice"}
    assert admin_events and admin_events[0]["actor"]["id"] == "bootstrap_admin"


def test_key_routes_require_a_session(app_client) -> None:
    client, _upstream, _settings = app_client

    assert client.get("/console/keys").status_code == 401
    assert issue(client, project="p").status_code == 401
    assert client.post("/console/keys/anything/revoke").status_code == 401


@pytest.mark.parametrize("route", ["list", "issue", "revoke"])
def test_a_retired_session_refuses_its_key_route_with_the_same_code(app_client, route) -> None:
    """The refusal the console page has to recognise, from the route that actually sends it.

    Not the same thing as having no cookie. A tab left open after the password changed still
    holds a cookie and a session record Redis will happily return; what retires it is the
    epoch check at `console.py:151`, and that is the path a person meets. The empty-cookie
    case is `test_key_routes_require_a_session` above, which stops at the status.

    One parametrised case per route rather than one test looping over three, because the
    epoch branch *deletes the session on its way out*. Sharing a session across a loop lets
    the first call consume it and leaves the other two answering a cookie that points at
    nothing -- the missing-record branch, which the empty-cookie test already covers. Both
    branches raise the same code, so nothing about the result would have shown it. Each case
    mints its own untouched session, and a mutation that drops the epoch comparison now fails
    all three rather than only the one that got there first.

    The status is not the contract here. `page.py` branches on the code, because 401 also
    means "wrong current password" on the password form -- so a retired session answering
    anything but `unauthenticated` would leave the page's branch unreachable, with no test on
    either side of the boundary failing.
    """
    client, _upstream, _settings = app_client
    original = create_account(client)

    assert login(client, "alice", original).status_code == 200
    other_tab = client.cookies.get(SESSION_COOKIE_NAME, path="/console")
    # Without this the test still passes while testing nothing: httpx serialises a None value
    # as a bare `Cookie: <name>` header, Starlette yields no session id, and the missing-cookie
    # branch answers with the very same code this asserts on.
    assert other_tab, "no session cookie to retire; this case would fall back to having none"

    # A second sign-in gives the password change a session of its own to spend: the endpoint
    # deletes the one it was called with, and the session under test has to survive to meet
    # the epoch check.
    assert login(client, "alice", original).status_code == 200
    changed = client.post(
        "/console/password",
        json={"current_password": original, "new_password": "a-much-longer-password"},
    )
    assert changed.status_code == 204, changed.text
    assert client.cookies.get(SESSION_COOKIE_NAME, path="/console") is None

    client.cookies.set(SESSION_COOKIE_NAME, other_tab, path="/console")
    response = {
        "list": lambda: client.get("/console/keys"),
        "issue": lambda: issue(client, project="p"),
        "revoke": lambda: client.post("/console/keys/anything/revoke"),
    }[route]()

    assert response.status_code == 401, response.text
    assert response.json()["detail"] == {"error": "unauthenticated"}, response.text


class SessionEndsAroundTheCheck:
    """An account store through which the caller's session ends while their key is being
    stored: right before the store checks the account, or right after."""

    def __init__(self, inner, end, *, before: bool) -> None:
        self._inner = inner
        self._end = end
        self._before = before
        self.ended = False

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def _end_once(self) -> None:
        if not self.ended:
            self.ended = True
            await self._end()

    async def check_current(self, account, pipe) -> None:
        if self._before:
            await self._end_once()
        await self._inner.check_current(account, pipe)
        await self._end_once()


@pytest.mark.parametrize("before", [True, False], ids=["before-the-check", "after-the-check"])
@pytest.mark.parametrize("how", ["offboard", "password-change"])
def test_no_key_is_stored_once_the_session_has_ended(app_client, how, before) -> None:
    client, _upstream, _settings = app_client
    state = client.app.state
    sign_in(client)

    async def end() -> None:
        if how == "offboard":
            await admin_ops.offboard_console_account(
                accounts=state.console_accounts,
                vault=state.vault,
                usage_store=state.usage_store,
                actor=BOOTSTRAP_ADMIN_ACTOR,
                route="/admin/console/users/alice/offboard",
                username="alice",
            )
        else:
            await state.console_accounts.set_password(
                "alice", password_hash="00" * 64, password_salt="00" * 16
            )

    ending = SessionEndsAroundTheCheck(state.console_accounts, end, before=before)
    client.app.dependency_overrides[get_console_accounts] = lambda: ending
    try:
        refused = issue(client, project="late")
    finally:
        client.app.dependency_overrides.pop(get_console_accounts)

    assert ending.ended, "the session never ended"
    assert refused.status_code == 401, "a key was issued for a session that had ended"
    assert refused.json()["detail"] == {"error": "unauthenticated"}
    listed = client.get("/admin/secrets", headers=admin_headers(), params={"owner": "alice"})
    assert listed.json()["secrets"] == []
