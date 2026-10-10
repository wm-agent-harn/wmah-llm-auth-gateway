"""The session store and the per-user lockout are namespaced, and the console's is unchanged (#64).

The admin app keeps its sessions and lockout counters next to the console's, in the same
Redis and under the same key prefix. A console user and an operator may share a name, so
the namespace is the only thing keeping one from reading or tripping the other.
"""

from __future__ import annotations

import asyncio

import redis.asyncio as redis_async
from redis import Redis

from llm_auth_gateway.console_sessions import RedisConsoleSessionStore, RedisUserLockout
from tests.integration.test_console_session import create_account, login


def test_a_console_session_is_still_the_three_fields_it_always_was(app_client, redis_url) -> None:
    client, _upstream, settings = app_client
    password = create_account(client)

    assert login(client, "alice", password).status_code == 200

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        (key,) = list(redis.scan_iter(f"{settings.redis_key_prefix}:console:session:*"))
        assert sorted(redis.hgetall(key)) == ["auth_epoch", "created_at", "username"]
    finally:
        redis.close()


async def _store_round_trip(redis_url: str, prefix: str) -> None:
    client = redis_async.from_url(redis_url, decode_responses=True)
    try:
        admin = RedisConsoleSessionStore(client, prefix, ttl_seconds=60, namespace="admin")
        console = RedisConsoleSessionStore(client, prefix, ttl_seconds=60)

        session_id = await admin.create(username="alice", auth_epoch="e1", csrf_token="t1")

        assert await client.exists(f"{prefix}:admin:session:{session_id}") == 1
        assert await console.get(session_id) is None
        session = await admin.get(session_id)
        assert session is not None
        assert (session.username, session.auth_epoch, session.csrf_token) == ("alice", "e1", "t1")
        assert 0 < await client.ttl(admin.session_key(session_id)) <= 60
    finally:
        await client.aclose()


def test_an_admin_session_lives_in_its_own_namespace_and_carries_its_token(
    redis_url, redis_key_prefix
) -> None:
    asyncio.run(_store_round_trip(redis_url, redis_key_prefix))


async def _lockout_counts(redis_url: str, prefix: str) -> None:
    client = redis_async.from_url(redis_url, decode_responses=True)
    try:
        lockout = RedisUserLockout(
            client, prefix, namespace="admin", threshold=3, window_seconds=60
        )
        for _ in range(2):
            await lockout.register_failure("alice")
        assert not await lockout.is_locked("alice")

        await lockout.register_failure("alice")

        assert await lockout.is_locked("alice")
        assert not await lockout.is_locked("bob")
        assert lockout.key("alice") == f"{prefix}:admin:lock:u:alice"
        assert await client.get(f"{prefix}:console:lock:u:alice") is None
        assert 0 < await client.ttl(lockout.key("alice")) <= 60
    finally:
        await client.aclose()


def test_the_user_lockout_trips_at_its_threshold_under_its_own_namespace(
    redis_url, redis_key_prefix
) -> None:
    asyncio.run(_lockout_counts(redis_url, redis_key_prefix))
