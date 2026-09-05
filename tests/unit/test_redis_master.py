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


class RendezvousRedis(FakeRedis):
    """Answers ROLE only once every other candidate's probe has also started.

    This is what makes the concurrency assertion clock-free. Probed one after another, the
    first call waits for a rendezvous the others cannot reach until it returns, so it burns
    its whole timeout and so does every candidate behind it -- and the sweep finds no master
    at all. Probed together they all arrive, all answer, and the master is selected. The
    outcome differs, not the duration, so nothing here depends on how loaded the machine is.
    """

    started = 0
    expected = 0

    async def execute_command(self, command: str):
        assert command == "ROLE"
        self.probe_count += 1
        RendezvousRedis.started += 1
        while RendezvousRedis.started < RendezvousRedis.expected:
            await asyncio.sleep(0)
        return [self.role, 0, []]


def test_candidates_are_probed_together_not_one_after_another() -> None:
    """#32. Sequentially the sweep costs N x timeout, and a blackhole is how that is reached.

    A partition or a dropping firewall answers neither way, so its probe runs the full
    timeout and every candidate behind it waits for that before starting its own. Ordinary
    failover never gets there -- the old master's process is down and refuses at once -- so
    this is the one shape where the bound matters, and it is the shape a reselect meets
    while every request in flight is already failing.
    """
    urls = ("redis://a:6379", "redis://b:6379", "redis://c:6379")
    RendezvousRedis.started = 0
    RendezvousRedis.expected = len(urls)
    created: list[FakeRedis] = []
    roles = {"redis://a:6379": "slave", "redis://b:6379": "master", "redis://c:6379": "slave"}

    def factory(url: str) -> RendezvousRedis:
        client = RendezvousRedis(url, role=roles[url])
        created.append(client)
        return client

    client, url = asyncio.run(
        select_master_client(urls, factory, probe_timeout_seconds=0.5)
    )

    assert url == "redis://b:6379"
    assert [candidate.probe_count for candidate in created] == [1, 1, 1]
    assert [candidate.closed for candidate in created] == [True, False, True], (
        "concurrency must not cost the cleanup: every non-selected probe client is closed"
    )
    assert client is created[1]


class SilentRedis(FakeRedis):
    """Never answers. The blackhole this bound exists for."""

    async def execute_command(self, command: str):
        self.probe_count += 1
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")


def test_one_blackhole_does_not_cost_the_other_candidates_their_own_timeout() -> None:
    """The wall-clock half of the same claim, kept deliberately loose.

    Three unanswerable candidates cost 3 x timeout in sequence and one window together. The
    bound asserted is under half of the sequential cost, so it separates the two designs
    without turning scheduler noise into a failure.
    """
    urls = ("redis://a:6379", "redis://b:6379", "redis://c:6379")
    created: list[FakeRedis] = []

    def factory(url: str) -> SilentRedis:
        client = SilentRedis(url, role="master")
        created.append(client)
        return client

    async def run() -> float:
        loop = asyncio.get_running_loop()
        started = loop.time()
        with pytest.raises(NoRedisMasterError) as excinfo:
            await select_master_client(urls, factory, probe_timeout_seconds=0.2)
        assert "found 0" in str(excinfo.value)
        # Every candidate is named, in the order it was configured, whatever order the
        # probes finished in.
        assert str(excinfo.value).index("a:6379") < str(excinfo.value).index("b:6379")
        assert str(excinfo.value).index("b:6379") < str(excinfo.value).index("c:6379")
        return loop.time() - started

    elapsed = asyncio.run(run())

    assert elapsed < 0.4, (
        f"the sweep took {elapsed:.2f}s for three 0.2s probes; sequentially it would take "
        "0.6s, so this is the cost the concurrent probe exists to remove"
    )
    assert all(candidate.closed for candidate in created)
