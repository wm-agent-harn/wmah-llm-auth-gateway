"""What the admin app does to keys and accounts, and what it records (#64, plan §4 #9, #11, #12).

The ledger is read back through the gateway's own `/admin/usage`, from a gateway built on
the same Redis and key prefix: the two apps share the records, so what one writes the other
must see, attributed to whoever did it.
"""

from __future__ import annotations

import logging

import pytest

from tests.conftest import admin_headers, issue_gateway_secret, usage_events
from tests.integration.admin_app_harness import csrf, login, sign_in

OPERATOR = {"kind": "admin_ui", "id": "alice"}
BOOTSTRAP = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}
KEY_FIELDS = {
    "kid",
    "owner",
    "team",
    "project",
    "label",
    "status",
    "created_at",
    "expires_at",
    "remaining_days",
    "revoked_at",
    "superseded_at",
    "superseded_by_kid",
    "supersedes_kid",
    "grace_until",
}
ACCOUNT_FIELDS = {"username", "team", "created_at", "password_changed_at"}


@pytest.fixture
def apps(make_client, capture_upstream, make_admin_client):
    # The gateway first: its factory clears the key prefix when it builds.
    gateway, _settings = make_client(provider_base_url=capture_upstream.base_url)
    admin, _settings = make_admin_client()
    token = sign_in(admin)
    return gateway, admin, token


def _ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    return response.json() if response.content else {}


# --- §4 #11 ---------------------------------------------------------------------------------


def test_every_event_the_app_causes_is_the_operator_on_the_apps_own_path(apps) -> None:
    gateway, admin, token = apps
    h = csrf(token)

    first = _ok(admin.post("/api/keys", json={"owner": "dan", "team": "t"}, headers=h), 201)
    second = _ok(admin.post(f"/api/keys/{first['kid']}/reissue", json={}, headers=h))
    _ok(admin.post(f"/api/keys/{second['kid']}/revoke", headers=h))
    _ok(admin.post("/api/accounts", json={"username": "carol", "team": "t"}, headers=h), 201)
    _ok(admin.post("/api/accounts/carol/reset", headers=h))
    carols = _ok(admin.post("/api/keys", json={"owner": "carol", "team": "t"}, headers=h), 201)
    _ok(admin.post("/api/accounts/carol/offboard", headers=h))
    _ok(admin.post("/api/accounts", json={"username": "erin", "team": "t"}, headers=h), 201)
    _ok(admin.delete("/api/accounts/erin", headers=h), 204)

    events = usage_events(gateway, event_kind="admin_lifecycle") + usage_events(
        gateway, event_kind="console_lifecycle"
    )
    expected = sorted(
        [
            ("admin_lifecycle", "issue", "/api/keys"),
            ("admin_lifecycle", "supersede", f"/api/keys/{first['kid']}/reissue"),
            ("admin_lifecycle", "issue", f"/api/keys/{first['kid']}/reissue"),
            ("admin_lifecycle", "revoke", f"/api/keys/{second['kid']}/revoke"),
            ("console_lifecycle", "create", "/api/accounts"),
            ("console_lifecycle", "reset", "/api/accounts/carol/reset"),
            ("admin_lifecycle", "issue", "/api/keys"),
            ("admin_lifecycle", "revoke", "/api/accounts/carol/offboard"),
            ("console_lifecycle", "offboard", "/api/accounts/carol/offboard"),
            ("console_lifecycle", "create", "/api/accounts"),
            ("console_lifecycle", "delete", "/api/accounts/erin"),
        ]
    )
    # The count first: a check over every event is vacuous over none.
    assert len(events) == len(expected), events
    assert sorted((e["event_kind"], e["action"], e["route"]) for e in events) == expected
    for event in events:
        assert event["actor"] == OPERATOR, event
    revoked_by_offboarding = [e for e in events if e["route"].endswith("/offboard")]
    assert {e.get("kid") for e in revoked_by_offboarding} >= {carols["kid"]}


def test_the_bearer_path_still_records_the_bootstrap_principal_beside_it(apps) -> None:
    gateway, admin, token = apps

    issued = issue_gateway_secret(gateway, owner="fay", team="t")
    _ok(admin.post(f"/api/keys/{issued['kid']}/revoke", headers=csrf(token)))

    (issue,) = usage_events(gateway, event_kind="admin_lifecycle", action="issue")
    (revoke,) = usage_events(gateway, event_kind="admin_lifecycle", action="revoke")
    assert (issue["actor"], issue["route"]) == (BOOTSTRAP, "/admin/secrets")
    assert (revoke["actor"], revoke["route"]) == (OPERATOR, f"/api/keys/{issued['kid']}/revoke")


# --- §4 #12 ---------------------------------------------------------------------------------


def test_a_raw_key_is_returned_once_and_never_listed(apps) -> None:
    gateway, admin, token = apps

    issued = _ok(
        admin.post("/api/keys", json={"owner": "dan", "team": "t", "ttl_days": 7}, headers=csrf(token)),
        201,
    )

    assert set(issued) == KEY_FIELDS | {"secret"}
    assert issued["secret"].startswith(f"lag_sk_{issued['kid']}_")
    assert issued["remaining_days"] == 7
    listing = admin.get("/api/keys")
    assert issued["secret"] not in listing.text
    (listed,) = listing.json()["keys"]
    # The list adds when the key was last used (#95), read from the audit database.
    assert set(listed) == KEY_FIELDS | {"last_used_at"}
    # The issued key works at the gateway: the app wrote a real record, not a projection.
    assert gateway.post(
        "/v1/chat/completions",
        headers={"Authorization": f"Bearer {issued['secret']}"},
        json={"model": "m", "messages": [{"role": "user", "content": "hi"}]},
    ).status_code == 200


def test_a_temporary_password_is_returned_once_and_never_listed(apps) -> None:
    _gateway, admin, token = apps

    created = _ok(
        admin.post("/api/accounts", json={"username": "carol", "team": "t"}, headers=csrf(token)),
        201,
    )
    reset = _ok(admin.post("/api/accounts/carol/reset", headers=csrf(token)))

    for response in (created, reset):
        assert set(response) == ACCOUNT_FIELDS | {"temporary_password"}
        assert response["temporary_password"].startswith("lag_tp_")
    assert created["temporary_password"] != reset["temporary_password"]
    listing = admin.get("/api/accounts")
    for password in (created["temporary_password"], reset["temporary_password"]):
        assert password not in listing.text
    (listed,) = listing.json()["accounts"]
    assert set(listed) == ACCOUNT_FIELDS


def test_the_temporary_password_is_one_the_console_accepts(apps) -> None:
    from tests.integration.test_console_session import login as console_login

    gateway, admin, token = apps
    created = _ok(
        admin.post("/api/accounts", json={"username": "carol", "team": "t"}, headers=csrf(token)),
        201,
    )

    assert console_login(gateway, "carol", created["temporary_password"]).status_code == 200


HASHING_REQUESTS = {
    "create": ("/api/accounts", {"username": "carol", "team": "t"}),
    "reset": ("/api/accounts/carol/reset", None),
}


def _stored_account(admin, username: str):
    """The record as stored, read on the app's own loop where its Redis client lives."""
    return admin.portal.call(admin.app.state.accounts.get, username)


@pytest.mark.parametrize("operation", sorted(HASHING_REQUESTS))
def test_hashing_a_temporary_password_waits_for_a_slot_and_changes_nothing_without_one(
    make_admin_client, operation
) -> None:
    # Every route that hashes, each on its own: one that skips the slot answers here instead
    # of `busy`, however it spells the hash.
    admin, _settings = make_admin_client(hash_slots=1)
    token = sign_in(admin)
    if operation == "reset":
        _ok(admin.post("/api/accounts", json=HASHING_REQUESTS["create"][1], headers=csrf(token)), 201)
    before = _stored_account(admin, "carol")
    path, body = HASHING_REQUESTS[operation]
    slots = admin.app.state.hash_slots
    assert slots.try_acquire() is True
    try:
        busy = admin.post(path, json=body, headers=csrf(token))
    finally:
        slots.release()

    assert busy.status_code == 503
    assert busy.json() == {"error": "busy"}
    assert _stored_account(admin, "carol") == before


def test_every_hash_gives_its_slot_back(make_admin_client) -> None:
    # One slot: each step needs the slot the step before it took, failures included.
    admin, _settings = make_admin_client(hash_slots=1)
    token = sign_in(admin)
    body = {"username": "carol", "team": "t"}

    steps = [
        login(admin, "alice", "not-the-password").status_code,
        admin.post("/api/accounts", json=body, headers=csrf(token)).status_code,
        admin.post("/api/accounts", json=body, headers=csrf(token)).status_code,
        admin.post("/api/accounts/carol/reset", headers=csrf(token)).status_code,
        admin.post("/api/accounts", json={**body, "username": "dave"}, headers=csrf(token)).status_code,
    ]

    assert steps == [401, 201, 409, 200, 201]
    slots = admin.app.state.hash_slots
    assert slots.try_acquire() is True
    slots.release()


@pytest.mark.parametrize("ttl_days", [0, 366, True, "7", 1.5])
def test_a_lifetime_outside_one_to_365_whole_days_is_refused(apps, ttl_days) -> None:
    _gateway, admin, token = apps

    response = admin.post(
        "/api/keys", json={"owner": "dan", "team": "t", "ttl_days": ttl_days}, headers=csrf(token)
    )

    assert response.status_code == 422, response.text
    assert admin.get("/api/keys").json() == {"keys": [], "last_used_available": True}


def test_the_lifecycle_refusals_name_their_cause(apps) -> None:
    _gateway, admin, token = apps
    h = csrf(token)
    issued = _ok(admin.post("/api/keys", json={"owner": "dan", "team": "t"}, headers=h), 201)

    duplicate = admin.post("/api/keys", json={"owner": "dan", "team": "t"}, headers=h)
    _ok(admin.post(f"/api/keys/{issued['kid']}/revoke", headers=h))
    reissue_revoked = admin.post(f"/api/keys/{issued['kid']}/reissue", headers=h)

    assert (duplicate.status_code, duplicate.json()) == (409, {"error": "active_secret_exists"})
    assert (reissue_revoked.status_code, reissue_revoked.json()) == (409, {"error": "revoked_key"})
    for method, path in (
        ("POST", "/api/keys/missing/revoke"),
        ("POST", "/api/keys/missing/reissue"),
    ):
        response = admin.request(method, path, headers=h)
        assert (response.status_code, response.json()) == (404, {"error": "key_not_found"})
    for method, path in (
        ("POST", "/api/accounts/nobody/reset"),
        ("DELETE", "/api/accounts/nobody"),
        ("POST", "/api/accounts/nobody/offboard"),
    ):
        response = admin.request(method, path, headers=h)
        assert (response.status_code, response.json()) == (404, {"error": "account_not_found"})


def test_a_key_list_filters_by_owner_team_and_status(apps) -> None:
    _gateway, admin, token = apps
    h = csrf(token)
    dan = _ok(admin.post("/api/keys", json={"owner": "dan", "team": "a"}, headers=h), 201)
    _ok(admin.post("/api/keys", json={"owner": "eve", "team": "b"}, headers=h), 201)
    _ok(admin.post(f"/api/keys/{dan['kid']}/revoke", headers=h))

    def kids(**params) -> list[str]:
        return [key["kid"] for key in admin.get("/api/keys", params=params).json()["keys"]]

    assert kids(owner="dan") == [dan["kid"]]
    assert kids(team="a") == [dan["kid"]]
    assert kids(status="revoked") == [dan["kid"]]
    assert dan["kid"] not in kids(status="active")
    assert len(kids()) == 2
    (revoked,) = [k for k in admin.get("/api/keys").json()["keys"] if k["kid"] == dan["kid"]]
    assert revoked["remaining_days"] is None


# --- §4 #9 ----------------------------------------------------------------------------------


def test_a_refused_body_is_not_repeated_back(apps) -> None:
    _gateway, admin, token = apps
    sentinel = "lag_sk_sentinel_not-to-be-echoed"

    extra = admin.post(
        "/api/keys",
        json={"owner": "dan", "team": "t", "secret": sentinel},
        headers=csrf(token),
    )
    wrong_type = admin.post(
        "/api/keys", json={"owner": "dan", "team": "t", "ttl_days": sentinel}, headers=csrf(token)
    )
    bad_name = admin.post(
        "/api/accounts", json={"username": f"{sentinel}!", "team": "t"}, headers=csrf(token)
    )

    for response in (extra, wrong_type, bad_name):
        assert response.status_code == 422, response.text
        assert response.json()["error"] == "invalid_request"
        assert sentinel not in response.text
        for item in response.json()["detail"]:
            assert set(item) == {"type", "loc", "msg"}, item


def test_a_refused_sign_in_body_is_not_repeated_back(admin_client) -> None:
    sentinel = "password-sentinel-not-to-be-echoed"

    for body in (
        {"username": "alice", "password": 12345},
        {"username": "alice", "password": sentinel, "otp": sentinel},
        {"username": sentinel * 4, "password": sentinel},
    ):
        response = admin_client.post("/auth/login", json=body)
        assert (response.status_code, response.json()) == (422, {"error": "invalid_request"})


def test_no_raw_key_temporary_password_or_session_id_reaches_a_log(apps, caplog) -> None:
    _gateway, admin, token = apps
    h = csrf(token)

    with caplog.at_level(logging.DEBUG):
        issued = _ok(admin.post("/api/keys", json={"owner": "carol", "team": "t"}, headers=h), 201)
        reissued = _ok(admin.post(f"/api/keys/{issued['kid']}/reissue", json={}, headers=h))
        created = _ok(
            admin.post("/api/accounts", json={"username": "carol", "team": "t"}, headers=h), 201
        )
        reset = _ok(admin.post("/api/accounts/carol/reset", headers=h))
        _ok(admin.post("/api/accounts/carol/offboard", headers=h))

    logged = " ".join(str(record.__dict__) for record in caplog.records)
    assert caplog.records, "nothing was logged, so nothing was checked"
    for secret in (
        issued["secret"],
        reissued["secret"],
        created["temporary_password"],
        reset["temporary_password"],
        token,
        admin.cookies.get("__Host-lag_admin_session"),
    ):
        assert secret not in logged


def test_the_gateway_bearer_api_needs_its_token_even_for_what_the_app_did(apps) -> None:
    gateway, admin, token = apps
    _ok(admin.post("/api/keys", json={"owner": "dan", "team": "t"}, headers=csrf(token)), 201)

    assert gateway.get("/admin/secrets").status_code == 401
    assert len(gateway.get("/admin/secrets", headers=admin_headers()).json()["secrets"]) == 1
