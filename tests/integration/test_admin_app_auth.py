"""The admin app's sign-in boundary over real HTTP and real Redis (#64, plan §4 #1-#5, #10).

Each test drives the app the way a browser behind nginx does; none reaches into the app's
objects. Where a property is "refused", the test also shows the same request succeeding
once the refused part is put right, so the refusal has one cause.
"""

from __future__ import annotations

import time

import pytest
from redis import Redis

from llm_auth_gateway.admin_app.app import SESSION_COOKIE_NAME
from llm_auth_gateway.admin_app.operators import format_operator
from tests.integration.admin_app_harness import (
    ADMIN_PORT,
    ALICE,
    ALICE_PASSWORD,
    BOB,
    BOB_PASSWORD,
    csrf,
    login,
    sign_in,
)

NEW_ACCOUNT = {"username": "carol", "team": "wm-team"}
# A root_path as `uvicorn --root-path` would set it (#87).
ROOT_PATH = "/lag"
# A root_path /api begins with, but not at a "/": routing does not take it off /api/keys.
PARTIAL_SEGMENT_ROOT_PATH = "/ap"
UNAUTHENTICATED = (401, {"error": "unauthenticated"})


def _cookie_attributes(set_cookie: str) -> tuple[str, str, dict[str, str | bool]]:
    first, *rest = [part.strip() for part in set_cookie.split(";")]
    name, _, value = first.partition("=")
    attributes: dict[str, str | bool] = {}
    for part in rest:
        key, separator, attribute_value = part.partition("=")
        attributes[key.lower()] = attribute_value if separator else True
    return name, value, attributes


def _session_cookie(client) -> str:
    value = client.cookies.get(SESSION_COOKIE_NAME)
    assert value, "no session cookie in the jar"
    return value


def _use_cookie(client, value: str) -> None:
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE_NAME, value)


# --- §4 #1 ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/auth/session"),
        ("POST", "/auth/logout"),
        ("GET", "/api/keys"),
        ("POST", "/api/keys"),
        ("POST", "/api/keys/kid1/revoke"),
        ("POST", "/api/keys/kid1/reissue"),
        ("GET", "/api/accounts"),
        ("POST", "/api/accounts"),
        ("POST", "/api/accounts/carol/reset"),
        ("DELETE", "/api/accounts/carol"),
        ("POST", "/api/accounts/carol/offboard"),
        ("GET", "/api/models"),
        ("POST", "/api/models"),
        ("POST", "/api/models/edit"),
        ("POST", "/api/models/stop"),
        ("POST", "/api/models/resume"),
        ("GET", "/api/models/export"),
        ("POST", "/api/models/import"),
        ("GET", "/api/audit"),
        ("GET", "/api/audit/histogram"),
        ("GET", "/api/usage/summary"),
        ("GET", "/api/usage/latency"),
        ("GET", "/api/usage/timeseries"),
        ("GET", "/api/not-a-route"),
    ],
)
def test_without_a_session_every_api_and_auth_route_is_401_before_its_body_is_read(
    admin_client, method, path
) -> None:
    response = admin_client.request(
        method, path, content=b"{not json", headers={"content-type": "application/json"}
    )

    assert response.status_code == 401, response.text
    assert response.json() == {"error": "unauthenticated"}


def test_the_ui_itself_is_served_without_a_session(admin_client) -> None:
    response = admin_client.get("/")

    assert response.status_code == 200
    assert "LAG admin" in response.text


def test_a_signed_in_operator_reaches_the_api(admin_client) -> None:
    token = sign_in(admin_client)

    session = admin_client.get("/auth/session")

    assert session.status_code == 200
    assert session.json() == {"username": "alice", "csrf_token": token}
    # No key, so no last use to ask the audit database for: nothing is missing (#95).
    assert admin_client.get("/api/keys").json() == {"keys": [], "last_used_available": True}


# --- §4 #2 ----------------------------------------------------------------------------------


def test_a_state_change_without_the_sessions_csrf_token_is_403_and_changes_nothing(
    admin_client,
) -> None:
    token = sign_in(admin_client)

    missing = admin_client.post("/api/accounts", json=NEW_ACCOUNT)
    wrong = admin_client.post("/api/accounts", json=NEW_ACCOUNT, headers=csrf("x" * 43))

    for response in (missing, wrong):
        assert response.status_code == 403, response.text
        assert response.json() == {"error": "csrf_token_invalid"}
    assert admin_client.get("/api/accounts").json() == {"accounts": []}
    created = admin_client.post("/api/accounts", json=NEW_ACCOUNT, headers=csrf(token))
    assert created.status_code == 201, created.text


def test_a_token_from_one_session_is_refused_in_another_session_of_the_same_operator(
    admin_client,
) -> None:
    first = sign_in(admin_client)
    second = sign_in(admin_client)  # the jar now carries the second session's cookie

    assert first != second
    refused = admin_client.post("/api/accounts", json=NEW_ACCOUNT, headers=csrf(first))
    assert refused.status_code == 403, refused.text
    accepted = admin_client.post("/api/accounts", json=NEW_ACCOUNT, headers=csrf(second))
    assert accepted.status_code == 201, accepted.text


def test_sign_in_needs_no_token_but_does_need_json(admin_client) -> None:
    form = admin_client.post(
        "/auth/login",
        content=f"username=alice&password={ALICE_PASSWORD}",
        headers={"content-type": "application/x-www-form-urlencoded"},
    )
    plain = admin_client.post(
        "/auth/login",
        content=f'{{"username":"alice","password":"{ALICE_PASSWORD}"}}',
        headers={"content-type": "text/plain"},
    )

    for response in (form, plain):
        assert response.status_code == 415, response.text
        assert response.json() == {"error": "json_required"}
    assert login(admin_client, "alice", ALICE_PASSWORD).status_code == 200


# --- §4 #3 ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        f"evil.example:{ADMIN_PORT}",
        "127.0.0.1",
        "127.0.0.1:9999",
        "localhost",
        f"[::1]:{ADMIN_PORT}",
    ],
)
def test_a_host_other_than_the_apps_own_loopback_address_is_refused(admin_client, host) -> None:
    for method, path in (("GET", "/"), ("GET", "/api/keys"), ("POST", "/auth/login")):
        response = admin_client.request(method, path, headers={"host": host}, json={})

        assert response.status_code == 400, (method, path, response.text)
        assert response.json() == {"error": "host_not_allowed"}


@pytest.mark.parametrize("host", [f"127.0.0.1:{ADMIN_PORT}", f"LOCALHOST:{ADMIN_PORT}"])
def test_both_loopback_names_with_the_apps_port_are_accepted(admin_client, host) -> None:
    response = admin_client.get("/", headers={"host": host})

    assert response.status_code == 200


# --- §4 #4 ----------------------------------------------------------------------------------


def test_the_session_cookie_is_host_prefixed_secure_httponly_strict_and_site_wide(
    admin_client,
) -> None:
    response = login(admin_client, "alice", ALICE_PASSWORD)

    name, value, attributes = _cookie_attributes(response.headers["set-cookie"])
    assert name == "__Host-lag_admin_session"
    # The structural prefix is what logging.py redacts by pattern.
    assert value.startswith("lag_cs_")
    assert attributes["secure"] is True
    assert attributes["httponly"] is True
    assert str(attributes["samesite"]).lower() == "strict"
    assert attributes["path"] == "/"
    assert "domain" not in attributes
    assert attributes["max-age"] == "3600"


# --- §4 #5 ----------------------------------------------------------------------------------


def test_a_forged_session_id_is_refused(admin_client) -> None:
    _use_cookie(admin_client, "lag_cs_" + "f" * 43)

    assert admin_client.get("/auth/session").status_code == 401


def test_an_expired_session_is_refused(make_admin_client) -> None:
    client, _settings = make_admin_client(session_ttl_seconds=1)
    sign_in(client)
    assert client.get("/auth/session").status_code == 200

    time.sleep(2.2)

    assert client.get("/auth/session").status_code == 401


def test_logging_out_ends_the_session_on_the_server_not_only_in_the_browser(
    admin_client,
) -> None:
    token = sign_in(admin_client)
    session_id = _session_cookie(admin_client)

    response = admin_client.post("/auth/logout", headers=csrf(token))

    assert response.status_code == 204
    _name, value, attributes = _cookie_attributes(response.headers["set-cookie"])
    assert value in ("", '""')
    assert attributes["max-age"] == "0"
    _use_cookie(admin_client, session_id)
    assert admin_client.get("/auth/session").status_code == 401


def test_an_operator_removed_from_the_list_loses_their_session_at_the_restart(
    make_admin_client, redis_url, redis_key_prefix
) -> None:
    before, _settings = make_admin_client()
    sign_in(before)
    session_id = _session_cookie(before)

    after, _settings = make_admin_client(operators=BOB)
    _use_cookie(after, session_id)

    assert after.get("/auth/session").status_code == 401
    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        assert redis.exists(f"{redis_key_prefix}:admin:session:{session_id}") == 0
    finally:
        redis.close()


def test_an_operator_whose_entry_changed_loses_their_session_at_the_restart(
    make_admin_client,
) -> None:
    before, _settings = make_admin_client()
    sign_in(before)
    session_id = _session_cookie(before)

    unchanged, _settings = make_admin_client(operators=f"{ALICE};{BOB}")
    _use_cookie(unchanged, session_id)
    # The control: a restart with the same entry keeps the session.
    assert unchanged.get("/auth/session").status_code == 200

    changed, _settings = make_admin_client(
        operators=f"{format_operator('alice', 'a-new-alice-password-for-tests')};{BOB}"
    )
    _use_cookie(changed, session_id)
    assert changed.get("/auth/session").status_code == 401


def test_a_console_session_id_does_not_open_the_admin_app(
    make_client, capture_upstream, make_admin_client
) -> None:
    from tests.integration.test_console_session import create_account
    from tests.integration.test_console_session import login as console_login

    gateway, _settings = make_client(provider_base_url=capture_upstream.base_url)
    password = create_account(gateway, username="alice")
    assert console_login(gateway, "alice", password).status_code == 200
    console_session_id = gateway.cookies.get("lag_console_session", path="/console")
    admin, _settings = make_admin_client()

    _use_cookie(admin, console_session_id)

    assert admin.get("/auth/session").status_code == 401


# --- §4 #10 ---------------------------------------------------------------------------------


def test_every_response_refuses_framing(admin_client) -> None:
    responses = [
        admin_client.get("/"),
        admin_client.get("/api/keys"),
        admin_client.get("/", headers={"host": "evil.example"}),
        login(admin_client, "alice", "wrong-password"),
        login(admin_client, "alice", ALICE_PASSWORD),
    ]

    for response in responses:
        assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert response.headers["x-frame-options"] == "DENY"


def test_api_and_auth_responses_are_never_stored(admin_client) -> None:
    token = sign_in(admin_client)

    issued = admin_client.post(
        "/api/keys", json={"owner": "dan", "team": "wm-team"}, headers=csrf(token)
    )
    created = admin_client.post("/api/accounts", json=NEW_ACCOUNT, headers=csrf(token))
    session = admin_client.get("/auth/session")

    assert issued.status_code == 201 and "secret" in issued.json()
    assert created.status_code == 201 and "temporary_password" in created.json()
    for response in (issued, created, session):
        assert response.headers["cache-control"] == "no-store"


def test_only_api_and_auth_responses_are_no_store(admin_client) -> None:
    """no-store is for /api and /auth (#87 keeps it there): the static UI is left to be cached,
    and so is a path that only begins with one of those names."""
    sign_in(admin_client)

    for path in ("/", "/index.html", "/apix", "/authors"):
        response = admin_client.get(path)
        assert "no-store" not in response.headers.get("cache-control", ""), path


def test_api_keeps_no_store_under_a_root_path(make_admin_client) -> None:
    """uvicorn --root-path puts the root_path in front of scope["path"] and routing takes it off
    again; the security headers judge that routed path (security_headers.py, #87), so /api keeps
    no-store under one and the static UI still has none. Shown on the Host check's refusal,
    which comes before anything else, so nothing else about a root_path is relied on."""
    client, _settings = make_admin_client(root_path=ROOT_PATH)

    api = client.get(f"{ROOT_PATH}/api/keys", headers={"host": "evil.example"})
    ui = client.get(f"{ROOT_PATH}/", headers={"host": "evil.example"})

    assert (api.status_code, api.json()) == (400, {"error": "host_not_allowed"})
    assert ui.status_code == 400
    assert api.headers["cache-control"] == "no-store"
    assert "no-store" not in ui.headers.get("cache-control", "")
    for response in (api, ui):
        assert response.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert response.headers["x-frame-options"] == "DENY"


def test_a_root_path_does_not_open_the_session_gate(make_admin_client) -> None:
    """Routing takes the root_path off before it picks a route, so the gate judges that same
    path: judged on the raw one, /lag/api/keys was not under /api and reached its route with
    no session at all (#87)."""
    client, _settings = make_admin_client(root_path=ROOT_PATH)

    for path in (f"{ROOT_PATH}/api/keys", f"{ROOT_PATH}/api/accounts"):
        response = client.get(path)
        assert (response.status_code, response.json()) == UNAUTHENTICATED, path
        assert response.headers["cache-control"] == "no-store", path


def test_signing_in_under_a_root_path_works_as_without_one(make_admin_client) -> None:
    """Sign-in is the one /auth route the gate lets through without a session; under a
    root_path it is still that route, it answers as it does without one, and the session it
    opens passes the gate there."""
    rooted, _settings = make_admin_client(root_path=ROOT_PATH)
    plain, _settings = make_admin_client()
    wrong = {"username": "alice", "password": "wrong-password"}
    right = {"username": "alice", "password": ALICE_PASSWORD}

    for body in (wrong, right):
        under_root = rooted.post(f"{ROOT_PATH}/auth/login", json=body)
        without = plain.post("/auth/login", json=body)
        assert under_root.status_code == without.status_code, under_root.text
        assert under_root.json().keys() == without.json().keys()
    assert under_root.status_code == 200
    assert under_root.json()["username"] == "alice"

    keys = rooted.get(f"{ROOT_PATH}/api/keys")
    session = rooted.get(f"{ROOT_PATH}/auth/session")
    assert keys.status_code == 200 and "keys" in keys.json(), keys.text
    assert (session.status_code, session.json()["username"]) == (200, "alice")


def test_a_root_path_comes_off_only_at_a_path_segment(make_admin_client) -> None:
    """The root_path comes off only where it ends at a "/", as routing takes it off. Under /ap,
    /api/keys is still /api/keys -- its route runs, so the gate refuses it -- and not "i/keys";
    under /lag, /lagx/api/keys is no route at all, and not /x/api/keys."""
    partial, _settings = make_admin_client(root_path=PARTIAL_SEGMENT_ROOT_PATH)
    rooted, _settings = make_admin_client(root_path=ROOT_PATH)

    for path in ("/api/keys", "/api/accounts"):
        response = partial.get(path)
        assert (response.status_code, response.json()) == UNAUTHENTICATED, path
        assert response.headers["cache-control"] == "no-store", path
    lookalike = rooted.get(f"{ROOT_PATH}x/api/keys")
    assert lookalike.status_code == 404, lookalike.text
    assert "no-store" not in lookalike.headers.get("cache-control", "")


def test_each_operator_signs_in_with_their_own_password_only(admin_client) -> None:
    assert login(admin_client, "bob", ALICE_PASSWORD).status_code == 401
    assert login(admin_client, "bob", BOB_PASSWORD).status_code == 200


def test_an_unreachable_redis_is_a_503_on_every_path_not_a_500(make_admin_client) -> None:
    """One candidate is not probed at start, so the app comes up and meets the outage on the
    first request: in the session gate (a middleware, outside FastAPI's handlers) and in
    sign-in (inside them)."""
    client, _settings = make_admin_client(redis_url="redis://127.0.0.1:1/0")
    client.cookies.set(SESSION_COOKIE_NAME, "lag_cs_" + "f" * 43)

    gated = client.get("/api/keys")
    signing_in = login(client, "alice", ALICE_PASSWORD)

    for response in (gated, signing_in):
        assert (response.status_code, response.json()) == (503, {"error": "redis_unavailable"})
