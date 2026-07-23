from __future__ import annotations

from redis import Redis

from tests.conftest import admin_headers


def test_stored_account_keeps_only_a_non_reversible_verifier(app_client, redis_url: str) -> None:
    """AC-2, asserted against raw Redis rather than the API surface.

    This lives in the integration tier, not the security tier: reading the stored hash needs
    a live connection, and tests/security is pure-python + TestClient so that a missing Redis
    can never silently skip a security assertion.
    """
    client, _upstream, settings = app_client

    created = client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": "alice", "team": "wm-agent-harness"},
    )
    assert created.status_code == 201, created.text
    temporary_password = created.json()["temporary_password"]

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        key = f"{settings.redis_key_prefix}:console:user:alice"
        stored = redis.hgetall(key)

        assert stored, f"no account stored at {key}"
        # The password itself is nowhere in the record, in any field, in any direction.
        assert temporary_password not in "".join(stored.values())
        assert stored["password_hash"] != temporary_password
        assert temporary_password not in stored["password_hash"]
        # A verifier, not a reversible transform: hex digest of the configured length.
        assert len(stored["password_hash"]) == int(stored["scrypt_dklen"]) * 2
        bytes.fromhex(stored["password_hash"])
        bytes.fromhex(stored["password_salt"])
        # The cost is persisted per record so it can be replayed after a constant change.
        assert int(stored["scrypt_n"]) > 0
        assert int(stored["scrypt_r"]) > 0

        assert redis.sismember(f"{settings.redis_key_prefix}:console:users", "alice")
    finally:
        redis.close()


def test_deleting_an_account_removes_both_the_record_and_the_index(
    app_client, redis_url: str
) -> None:
    client, _upstream, settings = app_client
    client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": "alice", "team": "wm-agent-harness"},
    )

    assert client.delete("/admin/console/users/alice", headers=admin_headers()).status_code == 204

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        assert not redis.exists(f"{settings.redis_key_prefix}:console:user:alice")
        assert not redis.sismember(f"{settings.redis_key_prefix}:console:users", "alice")
    finally:
        redis.close()


def test_password_reset_rotates_the_stored_verifier_and_the_auth_epoch(
    app_client, redis_url: str
) -> None:
    client, _upstream, settings = app_client
    client.post(
        "/admin/console/users",
        headers=admin_headers(),
        json={"username": "alice", "team": "wm-agent-harness"},
    )

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        key = f"{settings.redis_key_prefix}:console:user:alice"
        before = redis.hgetall(key)

        assert client.post(
            "/admin/console/users/alice/reset", headers=admin_headers()
        ).status_code == 200

        after = redis.hgetall(key)
        assert after["password_hash"] != before["password_hash"]
        assert after["password_salt"] != before["password_salt"]
        # The epoch is what lets a reset invalidate live sessions without a session index.
        assert after["auth_epoch"] != before["auth_epoch"]
        assert after["created_at"] == before["created_at"]
    finally:
        redis.close()
