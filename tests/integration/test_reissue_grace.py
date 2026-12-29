"""Reissuing a key while the old one keeps working for a while (#130), over a real Redis.

Both APIs that reissue a key are held to the same answers: the gateway's `/admin/secrets` and the
admin app's `/api/keys`. Whether a key works is asked where its holder would ask, at the gateway.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.asyncio import Redis as AsyncRedis

from llm_auth_gateway import admin_ops
from llm_auth_gateway.secrets import generate_gateway_secret
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import (
    REISSUE_GRACE,
    PreviousKeyStillValidError,
    RedisVault,
    SecretRecord,
    SecretStatus,
)
from tests.conftest import SENTINEL_PEPPER, admin_headers, gateway_headers, usage_events
from tests.integration.admin_app_harness import csrf, sign_in

OWNER = {"owner": "svc-agent", "team": "wm-team"}
KEEP = {"keep_old_key": True}
BOOTSTRAP = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}


@dataclass(frozen=True)
class KeyApi:
    """One of the two APIs. Their paths, their error envelope and the last word of a conflict's
    code are all that differs."""

    client: TestClient
    gateway: TestClient
    path: str
    listing: str
    noun: str
    headers: dict[str, str]

    def _post(self, path: str, **kwargs: Any):
        return self.client.post(f"{self.path}{path}", headers=self.headers, **kwargs)

    def issue(self, project: str = "p", **extra: Any) -> dict[str, Any]:
        response = self._post("", json={**OWNER, "project": project, **extra})
        assert response.status_code == 201, response.json().keys()
        return response.json()

    def reissue(self, key: dict[str, Any], **body: Any) -> dict[str, Any]:
        response = self._post(f"/{key['kid']}/reissue", json=body)
        assert response.status_code == 200, response.json().keys()
        return response.json()

    def refused(self, path: str, status: int = 409, **kwargs: Any) -> dict[str, Any]:
        response = self._post(path, **kwargs)
        assert response.status_code == status, response.json().keys()
        body = response.json()
        return body["detail"] if self.client is self.gateway else body

    def refused_reissue(self, key: dict[str, Any], **body: Any) -> dict[str, Any]:
        return self.refused(f"/{key['kid']}/reissue", json=body)

    def revoke(self, key: dict[str, Any]) -> dict[str, Any]:
        response = self._post(f"/{key['kid']}/revoke")
        assert response.status_code == 200, response.json().keys()
        return response.json()

    def listed(self) -> dict[str, dict[str, Any]]:
        response = self.client.get(self.path, headers=self.headers)
        assert response.status_code == 200, response.json().keys()
        return {key["kid"]: key for key in response.json()[self.listing]}

    def answers(self, *keys: dict[str, Any]) -> list[int]:
        return [
            self.gateway.get("/v1/models", headers=gateway_headers(key["secret"])).status_code
            for key in keys
        ]


@pytest.fixture(params=["gateway", "admin app"])
def api(request, make_client, capture_upstream) -> KeyApi:
    # The gateway first: its factory clears the key prefix when it builds.
    gateway, _settings = make_client(provider_base_url=capture_upstream.base_url)
    if request.param == "gateway":
        return KeyApi(gateway, gateway, "/admin/secrets", "secrets", "secret", admin_headers())
    admin, _settings = request.getfixturevalue("make_admin_client")()
    return KeyApi(admin, gateway, "/api/keys", "keys", "key", csrf(sign_in(admin)))


@pytest.fixture
def stored(redis_url, redis_key_prefix):
    """Reads a key's record as Redis holds it, after writing `changes` to it. No API moves a
    key's expiry, so a test that needs another one writes it here."""
    client = Redis.from_url(redis_url, decode_responses=True)

    def record(key: dict[str, Any], **changes: str) -> dict[str, str]:
        name = f"{redis_key_prefix}:secret:{key['kid']}"
        if changes:
            client.hset(name, mapping=changes)
        return client.hgetall(name)

    yield record
    client.close()


def _in(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).isoformat()


def _lifetime(key: dict[str, Any]) -> timedelta:
    return datetime.fromisoformat(key["expires_at"]) - datetime.fromisoformat(key["created_at"])


@pytest.mark.parametrize("body", [{}, {"json": {}}, {"json": {"keep_old_key": False}}])
def test_a_reissue_that_does_not_ask_blocks_the_old_key_at_once(api, stored, body) -> None:
    old = api.issue()
    before = stored(old)

    response = api._post(f"/{old['kid']}/reissue", **body)

    assert response.status_code == 200, response.json().keys()
    new = response.json()
    assert api.answers(old, new) == [401, 200]
    listed = api.listed()
    assert (listed[old["kid"]]["status"], listed[old["kid"]]["grace_until"]) == ("superseded", None)
    assert listed[old["kid"]]["superseded_by_kid"] == new["kid"]
    # The records are the ones a reissue wrote before there was a choice: nothing but these three
    # fields of the old one, and no field of its own in the new one.
    after = stored(old)
    assert after == {
        **before,
        "status": "superseded",
        "superseded_at": after["superseded_at"],
        "superseded_by_kid": new["kid"],
    }
    assert after["superseded_at"]
    assert stored(new).keys() == before.keys()


def test_a_kept_key_works_for_24_hours_and_then_stops_by_itself(api, stored) -> None:
    old = api.issue(ttl_days=90)
    before = datetime.now(UTC)
    new = api.reissue(old, **KEEP)
    after = datetime.now(UTC)

    kept = api.listed()[old["kid"]]
    assert REISSUE_GRACE == timedelta(hours=24)
    assert before + REISSUE_GRACE <= datetime.fromisoformat(kept["expires_at"])
    assert datetime.fromisoformat(kept["expires_at"]) <= after + REISSUE_GRACE
    assert (kept["status"], kept["grace_until"]) == ("active", kept["expires_at"])
    assert (kept["superseded_by_kid"], kept["superseded_at"]) == (new["kid"], None)
    assert _lifetime(new) == timedelta(days=90)
    assert api.answers(old, new) == [200, 200]

    stored(old, expires_at=_in(-timedelta(seconds=1)))

    assert api.answers(old, new) == [401, 200]
    ended = api.listed()[old["kid"]]
    assert (ended["status"], ended["grace_until"]) == ("expired", None)
    assert ended["superseded_by_kid"] == new["kid"]


def test_a_kept_key_that_expires_sooner_than_that_keeps_its_own_expiry(api, stored) -> None:
    old = api.issue()
    own_expiry = _in(timedelta(seconds=3))
    stored(old, expires_at=own_expiry)

    # A lifetime of its own: the new key would carry the old one's three seconds over.
    new = api.reissue(old, ttl_days=1, **KEEP)

    assert stored(old)["expires_at"] == own_expiry
    assert new["replaced_key"]["grace_until"] == own_expiry
    assert api.answers(old, new) == [200, 200]
    left = datetime.fromisoformat(own_expiry) - datetime.now(UTC)
    time.sleep(max(0.0, left.total_seconds()) + 0.05)
    assert api.answers(old, new) == [401, 200]


def test_the_answer_carries_the_old_key_and_no_secret_but_the_new_ones(api) -> None:
    old = api.issue()
    assert "replaced_key" not in old

    new = api.reissue(old, **KEEP)
    assert api.listed()[old["kid"]].items() >= new["replaced_key"].items()
    assert (new["status"], new["grace_until"]) == ("active", None)
    api.revoke(old)
    third = api.reissue(new)

    assert third["replaced_key"]["status"] == "superseded"
    assert third["replaced_key"]["grace_until"] is None
    for answer in (new, third):
        assert "secret" not in answer["replaced_key"]
        assert "secret_hash" not in answer["replaced_key"]


@pytest.mark.parametrize("asked", ["true", 1, None])
def test_a_choice_that_is_not_true_or_false_is_refused_and_changes_nothing(
    api, stored, asked
) -> None:
    old = api.issue()
    before = stored(old)

    refused = api._post(f"/{old['kid']}/reissue", json={"keep_old_key": asked})

    assert refused.status_code == 422, refused.json().keys()
    assert list(api.listed()) == [old["kid"]]
    assert stored(old) == before


def test_either_key_is_revoked_without_the_other(api) -> None:
    old = api.issue("a")
    new = api.reissue(old, **KEEP)
    revoked = api.revoke(old)
    assert (revoked["status"], revoked["grace_until"]) == ("revoked", None)
    assert api.answers(old, new) == [401, 200]

    old = api.issue("b")
    new = api.reissue(old, **KEEP)
    api.revoke(new)
    assert api.answers(old, new) == [200, 401]


@pytest.mark.parametrize("body", [{}, KEEP])
def test_no_key_of_the_scope_is_reissued_while_a_kept_one_works(api, body) -> None:
    def still_valid(key: dict[str, Any]) -> dict[str, Any]:
        until = api.listed()[key["kid"]]["expires_at"]
        return {"error": "previous_key_still_valid", "kid": key["kid"], "grace_until": until}

    # Right after the reissue: both work, and the scope's own key is the new one.
    old = api.issue()
    new = api.reissue(old, **KEEP)
    refusal = still_valid(old)
    assert api.refused_reissue(old, **body) == refusal
    assert api.refused_reissue(new, **body) == refusal
    assert api.refused("", json={**OWNER, "project": "p"}) == {"error": "active_secret_exists"}

    # The new one revoked: the old one is alone and still not to be reissued.
    api.revoke(new)
    assert api.refused_reissue(old, **body) == refusal
    assert api.refused_reissue(new, **body) == {"error": f"revoked_{api.noun}"}

    # A third issued in its place, which nothing in the records links to the old one.
    third = api.issue()
    assert api.refused_reissue(old, **body) == refusal
    assert api.refused_reissue(third, **body) == refusal
    assert api.refused("", json={**OWNER, "project": "p"}) == {"error": "active_secret_exists"}
    assert api.answers(old, new, third) == [200, 401, 200]
    assert {key["kid"] for key in api.listed().values()} == {old["kid"], new["kid"], third["kid"]}

    # The old one revoked: the third is a key like any other.
    api.revoke(old)
    assert api.refused_reissue(old, **body) == {"error": f"revoked_{api.noun}"}
    fourth = api.reissue(third, **body)
    assert api.answers(old, third, fourth) == [401, 200 if body else 401, 200]


def test_a_kept_key_that_stopped_no_longer_stands_in_the_way(api, stored) -> None:
    old = api.issue()
    new = api.reissue(old, **KEEP)
    stored(old, expires_at=_in(-timedelta(seconds=1)))

    assert api.refused_reissue(old) == {"error": f"expired_{api.noun}"}
    third = api.reissue(new, **KEEP)
    assert api.answers(old, new, third) == [401, 200, 200]

    # With no key left working, the scope is free.
    api.revoke(third)
    stored(new, expires_at=_in(-timedelta(seconds=1)))
    assert api.refused_reissue(new) == {"error": f"expired_{api.noun}"}
    assert api.answers(api.issue()) == [200]


def test_the_way_out_that_keeps_the_service_running_starts_a_key_afresh(api) -> None:
    old = api.issue(ttl_days=90, label="nightly")
    new = api.reissue(old, **KEEP)

    api.revoke(new)
    third = api.issue()

    assert api.answers(old, new, third) == [200, 401, 200]
    assert (_lifetime(third), third["label"]) == (timedelta(days=30), None)


def test_the_way_out_that_stops_the_old_key_carries_the_lifetime_and_label_over(api) -> None:
    old = api.issue(ttl_days=90, label="nightly")
    new = api.reissue(old, **KEEP)

    api.revoke(old)
    third = api.reissue(new)

    assert api.answers(old, new, third) == [401, 401, 200]
    assert (_lifetime(third), third["label"]) == (timedelta(days=90), "nightly")


def test_a_kept_key_of_another_project_does_not_stand_in_the_way(api) -> None:
    api.reissue(api.issue("a"), **KEEP)
    other = api.issue("b")

    assert api.answers(other, api.reissue(other, **KEEP)) == [200, 200]


def test_the_ledger_says_until_when_a_kept_key_works_and_calls_it_replaced(api) -> None:
    old = api.issue()
    new = api.reissue(old, **KEEP)
    api.revoke(old)
    api.reissue(new)

    kept, blocked = usage_events(api.gateway, event_kind="admin_lifecycle", action="supersede")
    assert (kept["kid"], blocked["kid"]) == (old["kid"], new["kid"])
    assert kept["grace_until"] == new["replaced_key"]["grace_until"]
    assert (kept["superseded_at"], kept["superseded_by_kid"]) == (None, new["kid"])
    assert blocked["grace_until"] is None
    assert blocked["superseded_at"]
    # A key's last event is what counts it as active or not, and no event follows a grace that
    # runs out.
    assert (kept["status_after"], blocked["status_after"]) == ("superseded", "superseded")


# --- between one step of a reissue and the next ----------------------------------------------


def _with_vault(
    redis_url: str,
    prefix: str,
    body: Callable[[RedisVault, AsyncRedis], Awaitable[None]],
) -> None:
    async def run() -> None:
        redis = AsyncRedis.from_url(redis_url, decode_responses=True)
        try:
            await body(RedisVault(redis, prefix), redis)
        finally:
            await redis.aclose()

    asyncio.run(run())


async def _create(vault: RedisVault) -> SecretRecord:
    return await vault.create_secret_record(
        parts=generate_gateway_secret(), pepper=SENTINEL_PEPPER, **OWNER, project="p", label=None
    )


async def _reissue(vault: RedisVault, kid: str, *, keep_old_key: bool):
    return await vault.reissue_secret_record(
        kid=kid, parts=generate_gateway_secret(), pepper=SENTINEL_PEPPER, keep_old_key=keep_old_key
    )


async def _working(vault: RedisVault) -> list[str]:
    return [
        record.kid
        for record in await vault.list_secret_records()
        if record.effective_status() is SecretStatus.ACTIVE
    ]


@pytest.mark.parametrize("keep_old_key", [True, False])
def test_a_reissue_that_another_overtook_after_it_had_looked_is_refused(
    redis_url, redis_key_prefix, keep_old_key
) -> None:
    async def body(vault: RedisVault, redis: AsyncRedis) -> None:
        old = await _create(vault)
        overtaking = []

        class Overtaken(RedisVault):
            async def list_secret_records_for_subject(self, **subject: str) -> list[SecretRecord]:
                records = await super().list_secret_records_for_subject(**subject)
                if not overtaking:
                    overtaking.append(await _reissue(vault, old.kid, keep_old_key=True))
                return records

        with pytest.raises(PreviousKeyStillValidError) as refused:
            await _reissue(Overtaken(redis, redis_key_prefix), old.kid, keep_old_key=keep_old_key)

        assert refused.value.record.kid == old.kid
        assert await _working(vault) == [old.kid, overtaking[0].new_record.kid]

    _with_vault(redis_url, redis_key_prefix, body)


def test_code_that_does_not_name_the_choice_blocks_the_old_key(redis_url, redis_key_prefix) -> None:
    async def body(vault: RedisVault, redis: AsyncRedis) -> None:
        old = await _create(vault)
        second = await vault.reissue_secret_record(
            kid=old.kid, parts=generate_gateway_secret(), pepper=SENTINEL_PEPPER
        )
        third, _secret = await admin_ops.reissue_secret(
            vault=vault,
            usage_store=RedisUsageStore(redis, redis_key_prefix),
            pepper=SENTINEL_PEPPER,
            actor=BOOTSTRAP,
            route="/admin/secrets/reissue",
            kid=second.new_record.kid,
            ttl_seconds=None,
        )

        assert await _working(vault) == [third.new_record.kid]

    _with_vault(redis_url, redis_key_prefix, body)


def test_of_eight_reissues_at_once_one_succeeds(redis_url, redis_key_prefix) -> None:
    async def body(vault: RedisVault, _redis: AsyncRedis) -> None:
        old = await _create(vault)

        results = await asyncio.gather(
            *(_reissue(vault, old.kid, keep_old_key=True) for _ in range(8)),
            return_exceptions=True,
        )

        refused = [result for result in results if isinstance(result, PreviousKeyStillValidError)]
        (succeeded,) = [result for result in results if result not in refused]
        assert len(refused) == 7
        assert await _working(vault) == [old.kid, succeeded.new_record.kid]

    _with_vault(redis_url, redis_key_prefix, body)


def test_the_ledger_keeps_the_time_of_a_kept_key_that_was_revoked_at_once(
    redis_url, redis_key_prefix
) -> None:
    async def body(vault: RedisVault, redis: AsyncRedis) -> None:
        old = await _create(vault)

        class RevokedAtOnce(RedisVault):
            async def get_secret_record(self, kid: str) -> SecretRecord | None:
                record = await super().get_secret_record(kid)
                if record is not None and record.replaced_by_kid and not record.revoked_at:
                    return await vault.revoke_secret(kid)
                return record

        usage_store = RedisUsageStore(redis, redis_key_prefix)
        before = datetime.now(UTC)
        result, _secret = await admin_ops.reissue_secret(
            vault=RevokedAtOnce(redis, redis_key_prefix),
            usage_store=usage_store,
            pepper=SENTINEL_PEPPER,
            actor=BOOTSTRAP,
            route="/admin/secrets/reissue",
            kid=old.kid,
            ttl_seconds=None,
            keep_old_key=True,
        )

        assert result.old_record.effective_status() is SecretStatus.REVOKED
        (event,) = await usage_store.query(limit=10, action="supersede")
        assert datetime.fromisoformat(event["grace_until"]) >= before + REISSUE_GRACE

    _with_vault(redis_url, redis_key_prefix, body)
