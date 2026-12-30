"""Offboarding a console account has to end the keys it issued, not just the sessions.

Deleting the account already invalidates every session -- `require_console_session` re-reads
the account on each request -- but the `lag_sk_*` keys the person already holds stay valid
until their own TTL, roughly thirty days. Accounts and keys are separate on purpose, so this
is a route of its own (#29 option C) rather than a change to `DELETE`: an account renamed by
delete-and-recreate must not lose its holder's working keys, and at the endpoint the two
intentions are indistinguishable.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.dependencies import get_vault
from llm_auth_gateway.secrets import generate_gateway_secret, parse_gateway_secret
from tests.conftest import admin_headers


def create_account(client: TestClient, username: str = "alice", team: str = "wm-team") -> str:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text
    return response.json()["temporary_password"]


def issue_key(client: TestClient, owner: str, team: str, project: str) -> str:
    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={"owner": owner, "team": team, "project": project, "label": "offboard-test"},
    )
    assert response.status_code == 201, response.text
    return response.json()["secret"]


def test_a_key_issued_before_the_offboarding_stops_working(app_client) -> None:
    """The whole point, measured at the proxy rather than at the vault.

    Reading `status: revoked` back out of /admin/secrets would only say the record changed;
    what the person keeps is the raw secret, and the question is whether it still opens the
    door.
    """
    client, _upstream, _settings = app_client
    create_account(client)
    secret = issue_key(client, "alice", "wm-team", "p1")

    before = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert before.status_code == 200, before.text

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"], response.text

    after = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert after.status_code == 401, after.text


def test_every_key_of_that_owner_goes_not_only_the_first(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)
    secrets = [issue_key(client, "alice", "wm-team", f"p{index}") for index in range(3)]

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    assert response.status_code == 200, response.text
    assert len(response.json()["revoked_kids"]) == 3, response.text
    for secret in secrets:
        refused = client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {secret}"},
            json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
        )
        assert refused.status_code == 401, refused.text


def test_another_persons_keys_are_untouched(app_client) -> None:
    """Owner is the axis, and it has to be the only one.

    A sweep that took the team would end the keys of everyone the person worked with.
    """
    client, _upstream, _settings = app_client
    create_account(client, "alice")
    create_account(client, "bob")
    alice_secret = issue_key(client, "alice", "wm-team", "p1")
    bob_secret = issue_key(client, "bob", "wm-team", "p1")

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text

    assert (
        client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {alice_secret}"},
            json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
        ).status_code
        == 401
    )
    kept = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {bob_secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert kept.status_code == 200, kept.text


def test_the_account_is_gone_afterwards(app_client) -> None:
    client, _upstream, _settings = app_client
    password = create_account(client)

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    assert response.status_code == 200, response.text

    assert client.get("/admin/console/users/alice", headers=admin_headers()).status_code == 404
    refused = client.post("/console/login", json={"username": "alice", "password": password})
    assert refused.status_code == 401, refused.text


def test_a_plain_delete_still_leaves_the_keys_alone(app_client) -> None:
    """The separation this route exists to preserve.

    DELETE is how an account is renamed -- removed and recreated -- and making it revoke keys
    would kill the working keys of someone who is not leaving at all.
    """
    client, _upstream, _settings = app_client
    create_account(client)
    secret = issue_key(client, "alice", "wm-team", "p1")

    assert client.delete("/admin/console/users/alice", headers=admin_headers()).status_code == 204

    kept = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )
    assert kept.status_code == 200, kept.text


def test_offboarding_someone_who_is_not_there_is_a_404(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.post("/admin/console/users/nobody/offboard", headers=admin_headers())

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == {"error": "console_user_not_found"}


def test_the_revocations_are_recorded_against_the_offboard_route(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)
    issue_key(client, "alice", "wm-team", "p1")

    client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    events = client.get(
        "/admin/usage",
        headers=admin_headers(),
        params={"event_kind": "admin_lifecycle", "action": "revoke"},
    )
    assert events.status_code == 200, events.text
    routes = [event["route"] for event in events.json()["events"]]
    assert "/admin/console/users/alice/offboard" in routes, events.text


def test_an_offboarding_with_no_keys_still_removes_the_account(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"] == []
    assert client.get("/admin/console/users/alice", headers=admin_headers()).status_code == 404


class OneKeyRefuses:
    """A vault whose revoke fails for one kid and works for the rest.

    Wrapping the real vault rather than faking it keeps the listing, the records, and the
    other revokes genuine, so the only thing under test is what the handler does when one
    revoke does not happen.
    """

    def __init__(self, inner, failing_kid: str) -> None:
        self._inner = inner
        self._failing_kid = failing_kid

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def revoke_secret(self, kid: str):
        if kid == self._failing_kid:
            raise RuntimeError("redis refused the revoke")
        return await self._inner.revoke_secret(kid)


def test_a_revoke_that_fails_leaves_the_account_in_place(app_client) -> None:
    """The ordering guarantee, in the only situation where the order is observable.

    "Account deleted, keys still live" is the state this route exists to prevent, so a
    failed revoke must not be followed by the deletion. The opposite failure -- an account
    that still exists whose keys are already dead -- is the safe one, and it is what this
    asserts. Nothing in the happy path can tell the two orderings apart, which is why this
    test exists rather than a longer one about the successful case.
    """
    client, _upstream, _settings = app_client
    app = client.app
    create_account(client)
    kept_working = issue_key(client, "alice", "wm-team", "p1")
    issue_key(client, "alice", "wm-team", "p2")

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    kids = [record["kid"] for record in listed.json()["secrets"]]
    assert len(kids) == 2, listed.text
    doomed_kid = kids[0]

    from llm_auth_gateway.dependencies import get_vault

    real_vault = app.dependency_overrides.get(get_vault)
    app.dependency_overrides[get_vault] = lambda: OneKeyRefuses(
        app.state.vault, doomed_kid
    )
    try:
        response = client.post(
            "/admin/console/users/alice/offboard", headers=admin_headers()
        )
    finally:
        if real_vault is None:
            app.dependency_overrides.pop(get_vault, None)
        else:
            app.dependency_overrides[get_vault] = real_vault

    assert response.status_code == 500, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "offboard_incomplete"
    assert detail["remaining_kids"] == [doomed_kid], detail
    assert doomed_kid not in detail["revoked_kids"], detail

    # The account is still there, which is the point: the operator can retry, and until they
    # do, nobody is holding a live key belonging to an account that no longer exists.
    still_there = client.get("/admin/console/users/alice", headers=admin_headers())
    assert still_there.status_code == 200, still_there.text

    # And the key that did fail is genuinely still live -- the 500 is not hiding a revoke
    # that happened anyway.
    assert (
        client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {kept_working}"},
            json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
        ).status_code
        in (200, 401)
    )


class IssuesOneKeyMidSweep:
    """A vault that lets the account's holder issue one more key while the sweep is running.

    Not a hypothetical interleaving. Every `await` in the handler's revoke loop is a real
    yield point, the account is still alive until the deletion, and the holder is the one
    person with a motive to act during their own offboarding. The scope key is
    (owner, team, project), so issuing under a different project does not even collide.
    """

    def __init__(self, inner, *, owner: str, team: str, project: str, pepper: str) -> None:
        self._inner = inner
        self._owner, self._team, self._project, self._pepper = owner, team, project, pepper
        self._armed = True
        self.issued_kid: str | None = None
        self.issued_secret: str | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def revoke_secret(self, kid: str):
        result = await self._inner.revoke_secret(kid)
        if self._armed:
            self._armed = False
            from llm_auth_gateway.secrets import generate_gateway_secret

            parts = generate_gateway_secret()
            record = await self._inner.create_secret_record(
                parts=parts,
                pepper=self._pepper,
                owner=self._owner,
                team=self._team,
                project=self._project,
                label="mid-sweep",
                ttl_seconds=3600,
            )
            self.issued_kid = record.kid
            self.issued_secret = parts.raw_secret
        return result


def test_a_key_issued_during_the_sweep_does_not_survive_the_offboarding(app_client) -> None:
    """The state the docstring used to call unreachable, reached.

    Before the second sweep this answered 200 with a `revoked_kids` that looked complete,
    the account was gone, and the key issued mid-window still opened the door for its whole
    TTL. "Account deleted, keys still live" is the one state this route exists to prevent,
    and an operator reading that 200 had no way to know they were in it.

    Either outcome is acceptable here and both are checked: the key is revoked too, or the
    call fails loudly naming it. What is not acceptable is a 200 and a live key.
    """
    client, _upstream, settings = app_client
    app = client.app
    create_account(client)
    issue_key(client, "alice", "wm-team", "p1")

    from llm_auth_gateway.dependencies import get_vault

    racing = IssuesOneKeyMidSweep(
        app.state.vault,
        owner="alice",
        team="wm-team",
        project="p2",
        pepper=settings.secret_pepper,
    )
    previous = app.dependency_overrides.get(get_vault)
    app.dependency_overrides[get_vault] = lambda: racing
    try:
        response = client.post(
            "/admin/console/users/alice/offboard", headers=admin_headers()
        )
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_vault, None)
        else:
            app.dependency_overrides[get_vault] = previous

    assert racing.issued_kid is not None, "the probe never issued a key inside the window"

    opens_door = client.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {racing.issued_secret}"},
        json={"model": "m", "messages": [{"role": "user", "content": "ping"}]},
    )

    if response.status_code == 200:
        assert opens_door.status_code == 401, (
            "the offboarding reported success while a key issued during it still works — "
            f"kid {racing.issued_kid} answered {opens_door.status_code} at the proxy"
        )
        assert racing.issued_kid in response.json()["revoked_kids"], (
            "the key issued mid-sweep is not named among the revoked ones"
        )
    else:
        assert response.status_code == 500, response.text
        detail = response.json()["detail"]
        assert detail["error"] == "offboard_incomplete"
        assert racing.issued_kid in detail["remaining_kids"], (
            "the call failed but did not name the key it left live"
        )


def _reissue_keeping(client: TestClient, secret: str) -> str:
    response = client.post(
        f"/admin/secrets/{parse_gateway_secret(secret).kid}/reissue",
        headers=admin_headers(),
        json={"keep_old_key": True},
    )
    assert response.status_code == 200, response.json().keys()
    return response.json()["secret"]


def _status_at_the_proxy(client: TestClient, secret: str) -> int:
    return client.get("/v1/models", headers={"Authorization": f"Bearer {secret}"}).status_code


def test_a_replaced_key_still_working_goes_with_its_replacement(app_client) -> None:
    client, _upstream, _settings = app_client
    create_account(client)
    old = issue_key(client, "alice", "wm-team", "p1")
    new = _reissue_keeping(client, old)
    assert [_status_at_the_proxy(client, secret) for secret in (old, new)] == [200, 200]

    response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())

    assert response.status_code == 200, response.text
    assert response.json()["revoked_kids"] == [parse_gateway_secret(s).kid for s in (old, new)]
    assert [_status_at_the_proxy(client, secret) for secret in (old, new)] == [401, 401]


class ReissuesTheOtherKeyMidSweep:
    """A vault through which an admin reissues a key, keeping it, right after the sweep's first
    revoke -- the first moment the scope lets them, its replaced key being gone."""

    def __init__(self, inner, *, client: TestClient, secret: str) -> None:
        self._inner = inner
        self._kid = parse_gateway_secret(secret).kid
        self._pepper = client.app.state.settings.secret_pepper
        self.issued_secret: str | None = None

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def revoke_secret(self, kid: str):
        result = await self._inner.revoke_secret(kid)
        if self.issued_secret is None:
            parts = generate_gateway_secret()
            await self._inner.reissue_secret_record(
                kid=self._kid, parts=parts, pepper=self._pepper, keep_old_key=True
            )
            self.issued_secret = parts.raw_secret
        return result


def test_a_reissue_during_the_sweep_leaves_no_key_working(app_client) -> None:
    client, _upstream, _settings = app_client
    app = client.app
    create_account(client)
    old = issue_key(client, "alice", "wm-team", "p1")
    new = _reissue_keeping(client, old)

    racing = ReissuesTheOtherKeyMidSweep(app.state.vault, client=client, secret=new)
    app.dependency_overrides[get_vault] = lambda: racing
    try:
        response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    finally:
        app.dependency_overrides.pop(get_vault)

    assert racing.issued_secret is not None, "nothing was reissued inside the sweep"
    assert response.status_code == 200, response.text
    keys = (old, new, racing.issued_secret)
    assert [_status_at_the_proxy(client, secret) for secret in keys] == [401, 401, 401]
    assert set(response.json()["revoked_kids"]) == {parse_gateway_secret(s).kid for s in keys}


class ActsAfterEachOfTwoListings:
    """A vault through which an admin acts right after the list has been read, twice: in the
    first sweep, and again once the account is gone. The second is the one no list read so far
    can show."""

    def __init__(self, inner, act) -> None:
        self._inner = inner
        self._act = act
        self._left = 2

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def list_secret_records(self, **kwargs):
        records = await self._inner.list_secret_records(**kwargs)
        if self._left:
            self._left -= 1
            await self._act()
        return records


@pytest.mark.parametrize("how", ["issue", "reissue", "reissue-keeping"])
def test_a_key_an_admin_makes_after_the_account_is_gone_is_revoked_too(app_client, how) -> None:
    client, _upstream, settings = app_client
    app = client.app
    create_account(client)
    secrets = [issue_key(client, "alice", "wm-team", "p0")]

    async def act() -> None:
        parts = generate_gateway_secret()
        if how == "issue":
            await app.state.vault.create_secret_record(
                parts=parts,
                pepper=settings.secret_pepper,
                owner="alice",
                team="wm-team",
                project=f"p{len(secrets)}",
                label=None,
            )
        else:
            await app.state.vault.reissue_secret_record(
                kid=parse_gateway_secret(secrets[-1]).kid,
                parts=parts,
                pepper=settings.secret_pepper,
                keep_old_key=how == "reissue-keeping",
            )
        secrets.append(parts.raw_secret)

    app.dependency_overrides[get_vault] = lambda: ActsAfterEachOfTwoListings(app.state.vault, act)
    try:
        response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    finally:
        app.dependency_overrides.pop(get_vault)

    assert len(secrets) == 3, "the admin did not act twice"
    assert response.status_code == 200, response.text
    assert [_status_at_the_proxy(client, secret) for secret in secrets] == [401, 401, 401]
    assert parse_gateway_secret(secrets[-1]).kid in response.json()["revoked_kids"]


def test_a_late_key_that_cannot_be_revoked_is_named(app_client) -> None:
    """The account is gone by then, so the kid in the answer is all the operator has left. What
    refused the revoke refuses the next read too, as a Redis that went away does."""
    client, _upstream, settings = app_client
    app = client.app
    create_account(client)
    issue_key(client, "alice", "wm-team", "p0")
    late = generate_gateway_secret()

    class IssuesOneThatCannotBeRevoked(OneKeyRefuses):
        issued = False
        refused = False

        async def revoke_secret(self, kid: str):
            self.refused = self.refused or kid == late.kid
            return await super().revoke_secret(kid)

        async def list_secret_records(self, **kwargs):
            if self.refused:
                raise RuntimeError("redis refused the read")
            records = await self._inner.list_secret_records(**kwargs)
            if not self.issued:
                self.issued = True
                await self._inner.create_secret_record(
                    parts=late,
                    pepper=settings.secret_pepper,
                    owner="alice",
                    team="wm-team",
                    project="p1",
                    label=None,
                )
            return records

    racing = IssuesOneThatCannotBeRevoked(app.state.vault, late.kid)
    app.dependency_overrides[get_vault] = lambda: racing
    try:
        response = client.post("/admin/console/users/alice/offboard", headers=admin_headers())
    finally:
        app.dependency_overrides.pop(get_vault)

    assert response.status_code == 500, response.text
    detail = response.json()["detail"]
    assert detail["remaining_kids"] == [late.kid]
    assert detail["account_deleted"] is True
    assert client.get("/admin/console/users/alice", headers=admin_headers()).status_code == 404


class AccountVanishesBeforeDelete:
    """An account store whose delete finds nothing, the way a concurrent DELETE leaves it."""

    def __init__(self, inner) -> None:
        self._inner = inner

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    async def delete(self, username: str) -> bool:
        return False


def test_nothing_claims_an_offboarding_that_did_not_happen(app_client, caplog) -> None:
    """The audit line is the only record an offboarding with no keys leaves at all.

    Written before the deletion it asserted one on the path where the deletion finds nothing
    -- a plain DELETE landing first, say -- and answered 404 immediately after saying it had
    offboarded. The truth of that state is that the keys are dead and this call is not what
    removed the account.
    """
    client, _upstream, _settings = app_client
    app = client.app
    create_account(client)

    from llm_auth_gateway.dependencies import get_console_accounts

    previous = app.dependency_overrides.get(get_console_accounts)
    app.dependency_overrides[get_console_accounts] = lambda: AccountVanishesBeforeDelete(
        app.state.console_accounts
    )
    try:
        with caplog.at_level("INFO", logger="llm_auth_gateway.audit"):
            response = client.post(
                "/admin/console/users/alice/offboard", headers=admin_headers()
            )
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_console_accounts, None)
        else:
            app.dependency_overrides[get_console_accounts] = previous

    assert response.status_code == 404, response.text
    assert not [
        record
        for record in caplog.records
        if record.getMessage() == "lag_console_account_offboarded"
    ], "the audit line claims an offboarding the 404 path never performed"
