from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from redis import Redis

from llm_auth_gateway.vault import DEFAULT_SECRET_TTL_SECONDS, MAX_SECRET_TTL_DAYS

from tests.conftest import admin_headers
from tests.integration.test_console_keys import issue as console_issue
from tests.integration.test_console_keys import sign_in


# #60. Every requested lifetime below differs from the 30-day default, so a route that drops
# the field and falls back to the default cannot pass by coincidence.
DEFAULT_LIFETIME = timedelta(seconds=DEFAULT_SECRET_TTL_SECONDS)


def _lifetime(record: dict) -> timedelta:
    return datetime.fromisoformat(record["expires_at"]) - datetime.fromisoformat(record["created_at"])


def _issue(client, **extra):
    body = {"owner": "svc-agent", "team": "wm-team", "project": "vercel", **extra}
    return client.post("/admin/secrets", headers=admin_headers(), json=body)


def _reissue(client, kid: str, **kwargs):
    return client.post(f"/admin/secrets/{kid}/reissue", headers=admin_headers(), **kwargs)


def test_issue_uses_the_requested_lifetime(app_client) -> None:
    client, _upstream, _settings = app_client

    issued = _issue(client, ttl_days=90)

    assert issued.status_code == 201, issued.text
    assert _lifetime(issued.json()) == timedelta(days=90)


def test_issue_without_a_lifetime_keeps_the_default(app_client) -> None:
    client, _upstream, _settings = app_client

    issued = _issue(client)

    assert issued.status_code == 201, issued.text
    assert _lifetime(issued.json()) == DEFAULT_LIFETIME


def test_the_upper_bound_itself_is_accepted(app_client) -> None:
    client, _upstream, _settings = app_client

    issued = _issue(client, ttl_days=MAX_SECRET_TTL_DAYS)

    assert issued.status_code == 201, issued.text
    assert _lifetime(issued.json()) == timedelta(days=MAX_SECRET_TTL_DAYS)


@pytest.mark.parametrize("ttl_days", [0, -1, MAX_SECRET_TTL_DAYS + 1, 90.5, "ninety", "90", True])
def test_an_invalid_lifetime_is_refused_and_creates_nothing(app_client, ttl_days) -> None:
    client, _upstream, _settings = app_client

    refused = _issue(client, ttl_days=ttl_days)

    assert refused.status_code == 422, refused.text
    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.json()["secrets"] == []


@pytest.mark.parametrize("no_lifetime", [{}, {"json": {}}, {"json": {"ttl_days": None}}])
def test_reissue_without_a_lifetime_carries_the_old_one_over(app_client, no_lifetime) -> None:
    # No body (what every existing caller sends), an empty body, and an explicit null all
    # mean "not asked" — none of them may fall back to the 30-day default.
    client, _upstream, _settings = app_client
    old = _issue(client, ttl_days=90).json()

    reissued = _reissue(client, old["kid"], **no_lifetime)

    assert reissued.status_code == 200, reissued.text
    assert reissued.json()["supersedes_kid"] == old["kid"]
    assert _lifetime(reissued.json()) == timedelta(days=90)


def test_reissue_carries_the_issued_lifetime_not_what_is_left_of_it(app_client, redis_url) -> None:
    # Every other reissue here runs milliseconds after its issue, where the issued lifetime and
    # the time left are the same number, so "carry the lifetime over" and "carry the remaining
    # time over" cannot be told apart. Age the key by ten days first. There is no API that
    # backdates a key, so the record is shifted in Redis directly, keeping its 90-day span.
    client, _upstream, _settings = app_client
    old = _issue(client, ttl_days=90).json()
    aged = timedelta(days=10)
    raw = Redis.from_url(redis_url, decode_responses=True)
    try:
        raw.hset(
            client.app.state.vault.secret_key(old["kid"]),
            mapping={
                "created_at": (datetime.fromisoformat(old["created_at"]) - aged).isoformat(),
                "expires_at": (datetime.fromisoformat(old["expires_at"]) - aged).isoformat(),
            },
        )
    finally:
        raw.close()

    reissued = _reissue(client, old["kid"])

    assert reissued.status_code == 200, reissued.text
    assert _lifetime(reissued.json()) == timedelta(days=90)


def test_reissue_with_a_lifetime_overrides_the_old_one(app_client) -> None:
    client, _upstream, _settings = app_client
    old = _issue(client, ttl_days=90).json()

    reissued = _reissue(client, old["kid"], json={"ttl_days": 7})

    assert reissued.status_code == 200, reissued.text
    assert _lifetime(reissued.json()) == timedelta(days=7)


def test_reissue_of_a_default_key_stays_at_the_default(app_client) -> None:
    client, _upstream, _settings = app_client
    old = _issue(client).json()

    reissued = _reissue(client, old["kid"])

    assert reissued.status_code == 200, reissued.text
    assert _lifetime(reissued.json()) == DEFAULT_LIFETIME


@pytest.mark.parametrize(
    "body", [{"ttl_days": 0}, {"ttl_days": MAX_SECRET_TTL_DAYS + 1}, {"ttl_days": True}, {"ttl": 7}]
)
def test_reissue_with_an_invalid_lifetime_leaves_the_old_key_active(app_client, body) -> None:
    # `{"ttl": 7}` is the misspelling case: refused, not read as "not asked".
    client, _upstream, _settings = app_client
    old = _issue(client, ttl_days=90).json()

    refused = _reissue(client, old["kid"], json=body)

    assert refused.status_code == 422, refused.text
    records = client.get("/admin/secrets", headers=admin_headers()).json()["secrets"]
    assert [(record["kid"], record["status"]) for record in records] == [(old["kid"], "active")]


def test_a_console_key_cannot_choose_its_lifetime(app_client) -> None:
    # The lifetime is an admin decision. The console request model forbids unknown fields, so
    # the attempt is a parse error, and a normal self-issued key keeps the default.
    client, _upstream, _settings = app_client
    sign_in(client)

    refused = console_issue(client, project="p", ttl_days=MAX_SECRET_TTL_DAYS)
    assert refused.status_code == 422, refused.text

    created = console_issue(client, project="p")
    assert created.status_code == 201, created.text
    assert _lifetime(created.json()) == DEFAULT_LIFETIME
