"""The console's state-changing routes refuse a request that did not come from the console.

`SameSite=Strict` is scoped to scheme + registrable domain and does not distinguish port, so
every sibling app on this host is same-site to the console and its requests carry the console
cookie. Since the console was written an nginx front door went up beside it, serving the ops
console and Grafana on another port of the same host. The JSON content type is not a boundary
either: a same-site document's fetch sets it freely, and CORS does not involve itself in
same-site requests.

So the cases that matter here are not cross-site ones -- those the cookie attribute already
refuses. They are the ones it cannot see: a different port on the same host, and a caller
that sends no Origin at all.

The proxy routes are deliberately absent. `lag_sk_*` is a Bearer credential, not an ambient
one, and a browser cannot attach it to a forged request. Neither can `/admin/*`, for the same
reason -- see `test_the_admin_routes_are_not_behind_this_check`.
"""

from __future__ import annotations

from contextlib import contextmanager

from fastapi.testclient import TestClient

from tests.conftest import SENTINEL_CONSOLE_ORIGIN, admin_headers


SIBLING_PORT_ORIGIN = "https://testserver:28001"
CROSS_SITE_ORIGIN = "https://attacker.invalid"


@contextmanager
def without_origin(client: TestClient):
    """Send no Origin at all.

    The suite's client sets one by default because a browser always does on an unsafe
    method; httpx has no way to drop a default header per request, and passing None raises
    rather than removing it, so it comes off the client for the duration of the call.
    """
    saved = client.headers.pop("Origin", None)
    try:
        yield
    finally:
        if saved is not None:
            client.headers["Origin"] = saved


def create_account(client: TestClient, username: str = "alice", team: str = "wm-team") -> str:
    response = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": username, "team": team},
    )
    assert response.status_code == 201, response.text
    return response.json()["temporary_password"]


def test_the_console_origin_is_accepted(app_client) -> None:
    client, _upstream, _settings = app_client
    password = create_account(client)

    response = client.post(
        "/console/login",
        json={"username": "alice", "password": password},
        headers={"Origin": SENTINEL_CONSOLE_ORIGIN},
    )

    assert response.status_code == 200, response.text


def test_a_same_site_origin_on_another_port_is_refused(app_client) -> None:
    """The case `SameSite=Strict` cannot see, and the one this check exists for.

    Same scheme, same host, different port -- the cookie attribute calls this same-site and
    sends the session with it. Only an exact Origin comparison separates them.
    """
    client, _upstream, _settings = app_client
    password = create_account(client)
    signed_in = client.post(
        "/console/login",
        json={"username": "alice", "password": password},
        headers={"Origin": SENTINEL_CONSOLE_ORIGIN},
    )
    assert signed_in.status_code == 200, signed_in.text

    response = client.post(
        "/console/keys",
        json={"project": "p", "label": "l"},
        headers={"Origin": SIBLING_PORT_ORIGIN},
    )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {"error": "origin_not_allowed"}


def test_a_request_with_no_origin_is_refused(app_client) -> None:
    """Absence is a refusal, not a pass.

    A browser sends Origin on every unsafe-method request, so a missing one is not a browser
    doing what browsers do. Treating it as permission would leave the check passing for
    exactly the caller that declines to identify itself -- and, once a proxy that strips the
    header is in front, for everyone.
    """
    client, _upstream, _settings = app_client

    with without_origin(client):
        response = client.post(
            "/console/login",
            json={"username": "alice", "password": "irrelevant"},
        )

    assert response.status_code == 403, response.text
    assert response.json()["detail"] == {"error": "origin_not_allowed"}


def test_a_cross_site_origin_is_refused(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.post(
        "/console/logout",
        headers={"Origin": CROSS_SITE_ORIGIN},
    )

    assert response.status_code == 403, response.text


def test_the_refusal_lands_before_the_credentials_are_read(app_client) -> None:
    """A refused origin must not be a login attempt.

    Otherwise the check hands an off-origin caller the one thing the login route is careful
    not to give away: it would drive the lockout counter for a username of its choosing,
    from a page the person never visited.
    """
    client, _upstream, _settings = app_client
    password = create_account(client)

    for _ in range(10):
        refused = client.post(
            "/console/login",
            json={"username": "alice", "password": "wrong"},
            headers={"Origin": CROSS_SITE_ORIGIN},
        )
        assert refused.status_code == 403, refused.text

    # The real password still works, so none of the above was counted as a failure.
    response = client.post(
        "/console/login",
        json={"username": "alice", "password": password},
        headers={"Origin": SENTINEL_CONSOLE_ORIGIN},
    )
    assert response.status_code == 200, response.text


def test_fetching_the_console_page_needs_no_origin(app_client) -> None:
    """A top-level navigation sends no Origin, and the page is how the console is reached.

    Requiring one on GET would refuse the document that carries the console to the browser
    that is about to send correct Origins for everything else.
    """
    client, _upstream, _settings = app_client

    with without_origin(client):
        response = client.get("/console")

    assert response.status_code == 200, response.text
    assert "text/html" in response.headers["content-type"]


def test_the_admin_routes_are_not_behind_this_check(app_client) -> None:
    """`/admin/*` authenticates with a Bearer token, which is not an ambient credential.

    A browser cannot attach it to a forged request, so there is nothing here for an Origin
    check to defend -- and adding one would refuse every operator running curl, which sends
    no Origin. The scope line in #33 named these routes; the mechanism refutes it.
    """
    client, _upstream, _settings = app_client

    response = client.post(
        "/admin/console/users",
        headers={**admin_headers(), "Origin": CROSS_SITE_ORIGIN},
        json={"username": "bob", "team": "wm-team"},
    )

    assert response.status_code == 201, response.text
