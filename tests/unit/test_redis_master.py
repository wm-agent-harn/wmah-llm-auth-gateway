from __future__ import annotations

import asyncio

import pytest

from llm_auth_gateway.redis_master import (
    MasterAwareRedis,
    NoRedisMasterError,
    select_master_client,
)


class FakeRedis:
    """Minimal stand-in that answers ROLE and records aclose, no real connection."""

    def __init__(self, url: str, role: str = "master") -> None:
        self.url = url
        self.role = role
        self.closed = False
        self.probe_count = 0

    async def execute_command(self, command: str):
        assert command == "ROLE"
        self.probe_count += 1
        return [self.role, 0, []]

    async def aclose(self) -> None:
        self.closed = True

    async def hgetall(self, key: str) -> dict[str, str]:
        return {"probe": self.url}


def _factory_from(roles: dict[str, str], created: list[FakeRedis]):
    def factory(url: str) -> FakeRedis:
        client = FakeRedis(url, role=roles[url])
        created.append(client)
        return client

    return factory


def test_single_candidate_is_not_probed() -> None:
    created: list[FakeRedis] = []
    factory = _factory_from({"redis://only:6379": "master"}, created)

    client, url = asyncio.run(select_master_client(("redis://only:6379",), factory))

    assert url == "redis://only:6379"
    # A single node is used as-is; no ROLE probe (byte-identical to pre-#16 behavior).
    assert created[0].probe_count == 0


def test_selects_the_single_master_and_closes_the_replica() -> None:
    created: list[FakeRedis] = []
    factory = _factory_from(
        {"redis://a:6379": "slave", "redis://b:6379": "master"}, created
    )

    _client, url = asyncio.run(
        select_master_client(("redis://a:6379", "redis://b:6379"), factory)
    )

    assert url == "redis://b:6379"
    replica = next(c for c in created if c.url == "redis://a:6379")
    master = next(c for c in created if c.url == "redis://b:6379")
    assert replica.closed is True
    assert master.closed is False


def test_zero_masters_fails_closed_and_closes_every_probe() -> None:
    created: list[FakeRedis] = []
    factory = _factory_from(
        {"redis://a:6379": "slave", "redis://b:6379": "slave"}, created
    )

    with pytest.raises(NoRedisMasterError):
        asyncio.run(select_master_client(("redis://a:6379", "redis://b:6379"), factory))

    assert created and all(c.closed for c in created)


def test_multiple_masters_fails_closed() -> None:
    created: list[FakeRedis] = []
    factory = _factory_from(
        {"redis://a:6379": "master", "redis://b:6379": "master"}, created
    )

    with pytest.raises(NoRedisMasterError):
        asyncio.run(select_master_client(("redis://a:6379", "redis://b:6379"), factory))


def test_reselect_swaps_master_on_failover() -> None:
    created: list[FakeRedis] = []
    roles = {"redis://a:6379": "master", "redis://b:6379": "slave"}
    factory = _factory_from(roles, created)
    proxy = MasterAwareRedis(("redis://a:6379", "redis://b:6379"), factory=factory)

    asyncio.run(proxy.start())
    assert proxy.master_url == "redis://a:6379"
    first_master = next(c for c in created if c.url == "redis://a:6379" and not c.closed)

    # Failover: a demotes, b is promoted.
    roles["redis://a:6379"] = "slave"
    roles["redis://b:6379"] = "master"
    asyncio.run(proxy.reselect())

    assert proxy.master_url == "redis://b:6379"
    # The old master's client is released when the facade swaps.
    assert first_master.closed is True


def test_getattr_delegates_to_current_client() -> None:
    created: list[FakeRedis] = []
    factory = _factory_from({"redis://only:6379": "master"}, created)
    proxy = MasterAwareRedis(("redis://only:6379",), factory=factory)
    asyncio.run(proxy.start())

    assert asyncio.run(proxy.hgetall("k")) == {"probe": "redis://only:6379"}


def test_use_before_start_raises() -> None:
    proxy = MasterAwareRedis(("redis://only:6379",))
    with pytest.raises(RuntimeError):
        _ = proxy.hgetall


def test_empty_candidate_set_rejected() -> None:
    with pytest.raises(NoRedisMasterError):
        MasterAwareRedis(())
