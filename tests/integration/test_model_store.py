"""The model table against a real Redis (#127): what a write leaves in it and in the usage
stream, who wins when two write at once, and the way out and back through an export file.

What each change makes of an entry is tested without Redis in tests/unit/test_model_table.py.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from functools import partial
from typing import Any
from uuid import uuid4

import pytest
import redis.asyncio as redis_async
from redis import Redis
from redis.exceptions import ResponseError

from llm_auth_gateway.model_table import (
    InvalidModelError,
    ModelChangedError,
    ModelDefinition,
    ModelEdit,
    ModelEvent,
    ModelExistsError,
    ModelTableNotEmptyError,
    ModelUnreadableError,
    RedisModelStore,
    added,
    edited,
    parse_input,
    parse_table_file,
    resumed,
    stopped,
)
from llm_auth_gateway.usage import ModelLifecycleAction, RedisUsageStore, UsageEvent, UsageEventKind
from tests.conftest import usage_events
from tests.integration.model_api_harness import PRICE

ALICE = {"kind": "admin_ui", "id": "alice"}
CONNECTED = ["azure", "my_vllm"]


@asynccontextmanager
async def _open(redis_url: str, prefix: str, **login: str) -> AsyncIterator[RedisModelStore]:
    client = redis_async.from_url(redis_url, decode_responses=True, **login)
    try:
        yield RedisModelStore(client, prefix, RedisUsageStore(client, prefix))
    finally:
        await client.aclose()


@pytest.fixture
def app_client(make_client, capture_upstream):
    """The shared one with an empty table, which the tests here compare whole."""
    client, settings = make_client(provider_base_url=capture_upstream.base_url, suite_models=())
    return client, capture_upstream, settings


@pytest.fixture
def run(redis_url: str, redis_key_prefix: str) -> Callable[..., Any]:
    """Runs `use(store)` with a store of its own connection."""

    def _run(use: Callable[[RedisModelStore], Awaitable[Any]]) -> Any:
        async def body() -> Any:
            async with _open(redis_url, redis_key_prefix) as store:
                return await use(store)

        return asyncio.run(body())

    return _run


def _event(action: str) -> ModelEvent:
    return ModelEvent(ModelLifecycleAction(action), actor=ALICE, route=f"/api/models/{action}")


def _definition(name: str = "demo-small", **changes: Any) -> dict[str, Any]:
    return {"name": name, "provider": "azure", "provider_model": f"{name}-eu"} | changes


async def _add(store: RedisModelStore, name: str = "demo-small", **changes: Any) -> Any:
    definition = parse_input(ModelDefinition, json.dumps(_definition(name, **changes)))
    change = partial(added, definition=definition, connected=CONNECTED)
    return await store.write(name, change, _event("add"))


async def _edit(store: RedisModelStore, revision: int, name: str = "demo-small", **changes: Any):
    body = _definition(name, **changes) | {"revision": revision}
    change = partial(edited, edit=parse_input(ModelEdit, json.dumps(body)), connected=CONNECTED)
    return await store.write(name, change, _event("update"))


async def _stop(store: RedisModelStore, name: str = "demo-small") -> Any:
    return await store.write(name, stopped, _event("stop"))


async def _resume(store: RedisModelStore, name: str = "demo-small") -> Any:
    return await store.write(name, partial(resumed, connected=CONNECTED), _event("resume"))


async def _import(store: RedisModelStore, file: bytes) -> None:
    await store.fill(parse_table_file(file), _event("import"))


def _state(client: Redis, prefix: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    """The table and the events, as they are stored."""
    return (
        client.hgetall(f"{prefix}:models"),
        [fields for _id, fields in client.xrange(f"{prefix}:usage:stream")],
    )


# --- one write --------------------------------------------------------------------------------


def test_each_operation_stores_the_entry_and_who_changed_what(
    app_client, raw_redis: Redis, run
) -> None:
    client, _upstream, settings = app_client

    async def operate(store: RedisModelStore) -> list[int]:
        entries = [
            await _add(store, max_output_tokens=8000, price=PRICE),
            await _edit(store, 1, provider="my_vllm", max_output_tokens=8000),
            await _stop(store),
            await _resume(store),
        ]
        assert await store.get("demo-small") == entries[-1]
        assert await store.get("demo-large") is None
        return [entry.revision for entry in entries]

    assert run(operate) == [1, 2, 3, 4]

    table, _events = _state(raw_redis, settings.redis_key_prefix)
    assert {name: json.loads(entry) for name, entry in table.items()} == {
        "demo-small": {
            **_definition(provider="my_vllm"),
            "max_output_tokens": 8000,
            "features": None,
            "prices": [PRICE],
            "offered": True,
            "revision": 4,
        }
    }
    events = usage_events(client, event_kind="model_lifecycle")
    assert [(event["action"], event["route"]) for event in events] == [
        (action, f"/api/models/{action}") for action in ("add", "update", "stop", "resume")
    ]
    assert {event["model"] for event in events} == {"demo-small"}
    assert [event["actor"] for event in events] == [ALICE] * 4
    assert [event["changes"] for event in events] == [
        {
            "provider": [None, "azure"],
            "provider_model": [None, "demo-small-eu"],
            "max_output_tokens": [None, 8000],
            "prices": [None, [PRICE]],
            "offered": [None, True],
        },
        {"provider": ["azure", "my_vllm"]},
        {"offered": [True, False]},
        {"offered": [False, True]},
    ]


def test_a_corrected_price_survives_in_its_event(app_client, run) -> None:
    client, _upstream, _settings = app_client
    corrected = PRICE | {"input_per_1m": "1.50"}

    async def operate(store: RedisModelStore) -> None:
        await _add(store, price=PRICE)
        await _edit(store, 1, price=corrected, correct_price=True)

    run(operate)

    assert usage_events(client, action="update")[0]["changes"] == {
        "prices": [[PRICE], [corrected]]
    }


def test_a_write_that_changes_nothing_leaves_no_event_and_the_same_revision(
    raw_redis: Redis, redis_key_prefix: str, run
) -> None:
    async def operate(store: RedisModelStore) -> list[int]:
        await _add(store)
        await _stop(store)
        return [(await _stop(store)).revision, (await _edit(store, 2)).revision]

    assert run(operate) == [2, 2]

    _table, events = _state(raw_redis, redis_key_prefix)
    assert [event["action"] for event in events] == ["add", "stop"]


def test_a_write_logs_its_event_and_reports_a_pending_gap_like_any_other_append(
    raw_redis: Redis, redis_url: str, redis_key_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="llm_auth_gateway.audit")

    async def operate() -> int:
        client = redis_async.from_url(redis_url, decode_responses=True)
        try:
            usage = RedisUsageStore(client, redis_key_prefix)
            usage.record_loss(
                UsageEvent(
                    event_kind=UsageEventKind.CONSOLE_LIFECYCLE,
                    correlation_id="lost",
                    route="/admin/console/users",
                    actor=ALICE,
                    action="create",
                )
            )
            await _add(RedisModelStore(client, redis_key_prefix, usage))
            return usage.lost_event_count
        finally:
            await client.aclose()

    assert asyncio.run(operate()) == 0
    _table, events = _state(raw_redis, redis_key_prefix)
    assert [event["event_kind"] for event in events] == ["model_lifecycle", "ledger_gap"]
    logged = [record for record in caplog.records if record.message == "lag_usage_event"]
    assert [record.lag_event_kind for record in logged] == ["model_lifecycle", "ledger_gap"]


@pytest.fixture(params=["the entry", "the event", "both, out of memory"])
def refusing_login(request: pytest.FixtureRequest, redis_container_url: str) -> Iterator[dict]:
    """A login whose transaction is refused as it is queued: one command of it is not allowed, or
    the server is out of memory. On this run's own Redis, since it changes the whole server."""
    client = Redis.from_url(redis_container_url, decode_responses=True)
    login = {"username": f"lagtest_{uuid4().hex}", "password": uuid4().hex}
    denied = {"the entry": ["-hset"], "the event": ["-xadd"]}.get(request.param, [])
    client.acl_setuser(
        login["username"], enabled=True, passwords=[f"+{login['password']}"], keys=["*"],
        commands=["+@all", *denied],
    )
    try:
        if not denied:
            client.config_set("maxmemory", 1)
        yield login
    finally:
        client.config_set("maxmemory", 0)
        client.acl_deluser(login["username"])
        client.close()


def test_the_entry_and_its_event_are_both_absent_when_the_transaction_is_refused(
    refusing_login: dict, redis_container_url: str
) -> None:
    prefix = f"lagtest_{uuid4().hex}"

    async def operate() -> None:
        async with _open(redis_container_url, prefix, **refusing_login) as store:
            with pytest.raises(ResponseError):
                await _add(store)
            with pytest.raises(ResponseError):
                await _import(store, json.dumps(
                    {"version": 1, "models": [_definition(offered=True)]}
                ).encode())

    asyncio.run(operate())

    client = Redis.from_url(redis_container_url, decode_responses=True)
    try:
        assert _state(client, prefix) == ({}, [])
    finally:
        client.close()


# --- two writers ------------------------------------------------------------------------------


async def _at_once(
    redis_url: str, prefix: str, uses: list[Callable[[RedisModelStore], Awaitable[Any]]]
) -> list[Any]:
    """Every use over a connection of its own, started together; refusals are returned."""

    async def one(use: Callable[[RedisModelStore], Awaitable[Any]]) -> Any:
        async with _open(redis_url, prefix) as store:
            await store.get("connect first")
            return await use(store)

    return await asyncio.gather(*(one(use) for use in uses), return_exceptions=True)


def test_of_the_edits_from_one_revision_one_succeeds(
    raw_redis: Redis, redis_url: str, redis_key_prefix: str, run
) -> None:
    run(_add)

    results = asyncio.run(
        _at_once(
            redis_url,
            redis_key_prefix,
            [partial(_edit, revision=1, max_output_tokens=n) for n in range(1, 9)],
        )
    )

    refused = [result for result in results if isinstance(result, ModelChangedError)]
    (winner,) = [result for result in results if not isinstance(result, Exception)]
    assert len(refused) == 7
    table, events = _state(raw_redis, redis_key_prefix)
    stored = json.loads(table["demo-small"])
    assert (stored["max_output_tokens"], stored["revision"]) == (winner.max_output_tokens, 2)
    assert [event["action"] for event in events] == ["add", "update"]


def test_parallel_adds_of_one_name_create_one(
    raw_redis: Redis, redis_url: str, redis_key_prefix: str
) -> None:
    results = asyncio.run(
        _at_once(
            redis_url,
            redis_key_prefix,
            [partial(_add, max_output_tokens=n) for n in range(1, 9)],
        )
    )

    assert len([r for r in results if isinstance(r, ModelExistsError)]) == 7
    (winner,) = [result for result in results if not isinstance(result, Exception)]
    table, events = _state(raw_redis, redis_key_prefix)
    assert json.loads(table["demo-small"])["max_output_tokens"] == winner.max_output_tokens
    assert len(events) == 1


def test_simultaneous_edits_of_different_models_all_succeed(
    raw_redis: Redis, redis_url: str, redis_key_prefix: str, run
) -> None:
    names = [f"demo-{n}" for n in range(8)]

    async def fill(store: RedisModelStore) -> None:
        for name in names:
            await _add(store, name)

    run(fill)
    results = asyncio.run(
        _at_once(
            redis_url,
            redis_key_prefix,
            [partial(_edit, revision=1, name=name, max_output_tokens=5) for name in names],
        )
    )

    assert [entry.revision for entry in results] == [2] * 8
    table, events = _state(raw_redis, redis_key_prefix)
    assert {json.loads(entry)["max_output_tokens"] for entry in table.values()} == {5}
    assert sorted(e["model"] for e in events if e["action"] == "update") == names


# --- an unreadable entry ----------------------------------------------------------------------


def test_an_unreadable_entry_affects_only_itself(
    raw_redis: Redis, redis_key_prefix: str, run, caplog: pytest.LogCaptureFixture
) -> None:
    async def fill(store: RedisModelStore) -> None:
        for name in ("demo-large", "demo-small"):
            await _add(store, name)

    run(fill)
    key = f"{redis_key_prefix}:models"
    raw_redis.hset(key, "broken-json", "{")
    wrong_field = _definition("broken-field", offered="yes", revision=1)
    raw_redis.hset(key, "broken-field", json.dumps(wrong_field))
    # A copy under another name would be two models of one name in an export.
    raw_redis.hset(key, "broken-name", raw_redis.hget(key, "demo-small"))
    broken = ["broken-field", "broken-json", "broken-name"]
    before = _state(raw_redis, redis_key_prefix)

    async def operate(store: RedisModelStore) -> None:
        table = await store.table()
        assert [entry.name for entry in table.models] == ["demo-large", "demo-small"]
        assert table.unreadable == broken
        assert (await store.get("demo-small")).served(CONNECTED)
        with pytest.raises(ModelUnreadableError):
            await store.export()
        for name in broken:
            assert await store.get(name) is None
            for write in (_add, partial(_edit, revision=1), _stop, _resume):
                with pytest.raises(ModelUnreadableError):
                    await write(store, name=name)
        with pytest.raises(ModelTableNotEmptyError):
            await _import(store, b'{"version": 1, "models": []}')
        await _stop(store)

    run(operate)

    after = _state(raw_redis, redis_key_prefix)
    assert {name: after[0][name] for name in broken} == {name: before[0][name] for name in broken}
    assert len(after[1]) == len(before[1]) + 1
    logged = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    for name in broken:
        assert any(name in message for message in logged)

    # The repair: delete the one field, then add the model again.
    raw_redis.hdel(key, *broken)
    assert run(partial(_add, name="broken-json")).revision == 1


def test_an_entry_whose_bytes_are_no_text_affects_only_itself_and_can_be_deleted(
    raw_redis: Redis, redis_key_prefix: str, run
) -> None:
    key = f"{redis_key_prefix}:models"
    run(_add)
    raw_redis.hset(key, "broken-value", b"\xff\xfe{")
    # A readable entry under a name that is none, beside one that spells the name the list shows.
    as_shown = _definition(r"broken-\xff", offered=True, revision=1)
    raw_redis.hset(key, b"broken-\xff", json.dumps(as_shown))
    run(partial(_add, name=r"broken-\xff"))

    async def operate(store: RedisModelStore) -> list[str]:
        table = await store.table()
        assert [entry.name for entry in table.models] == [r"broken-\xff", "demo-small"]
        assert await store.get("broken-value") is None
        for write in (_add, partial(_edit, revision=1), _stop, _resume):
            with pytest.raises(ModelUnreadableError):
                await write(store, name="broken-value")
        with pytest.raises(ModelUnreadableError):
            await store.export()
        return table.unreadable

    assert run(operate) == ["broken-value", r"broken-\xff"]

    # As `redis-cli HDEL` sends a plain name, and as --quoted-input reads the escape in another.
    assert raw_redis.hdel(key, "broken-value", b"broken-\xff") == 2
    file = run(lambda store: store.export())
    assert [model["name"] for model in file["models"]] == [r"broken-\xff", "demo-small"]


# --- out to a file and back -------------------------------------------------------------------


def test_an_export_imported_into_an_empty_prefix_is_the_same_table(
    app_client, raw_redis: Redis, run
) -> None:
    client, _upstream, settings = app_client
    prefix = settings.redis_key_prefix

    async def fill(store: RedisModelStore) -> None:
        await _add(store, "demo-stopped")
        await _stop(store, "demo-stopped")
        await _add(store, "demo-priced", features=["vision", "tools"], price=PRICE)
        await _edit(store, 1, "demo-priced", features=[], max_output_tokens=9,
                    price=PRICE | {"effective_from": "9998-01-01", "output_per_1m": "0.000001"})
        await _add(store, "demo-gone")

    run(fill)
    # Offered, at a provider that has gone since.
    gone = json.loads(raw_redis.hget(f"{prefix}:models", "demo-gone")) | {"provider": "gone"}
    raw_redis.hset(f"{prefix}:models", "demo-gone", json.dumps(gone))
    before, _events = _state(raw_redis, prefix)

    file = run(lambda store: store.export())
    text = json.dumps(file).encode()
    raw_redis.delete(f"{prefix}:models", f"{prefix}:usage:stream")
    run(partial(_import, file=text))

    after, _events = _state(raw_redis, prefix)
    without_revision = [
        {name: json.loads(entry) | {"revision": None} for name, entry in table.items()}
        for table in (before, after)
    ]
    assert without_revision[0] == without_revision[1]
    assert run(lambda store: store.export()) == file
    assert file["version"] == 1
    assert [model["name"] for model in file["models"]] == [
        "demo-gone", "demo-priced", "demo-stopped"
    ]
    assert not any({"revision", "served"} & set(model) for model in file["models"])

    events = usage_events(client, event_kind="model_lifecycle")
    assert [(event["action"], event["model"]) for event in events] == [
        ("import", model["name"]) for model in file["models"]
    ]
    assert len({event["correlation_id"] for event in events}) == 1
    assert events[1]["changes"]["prices"] == [None, file["models"][1]["prices"]]


def test_a_file_with_one_bad_row_writes_nothing_and_a_filled_table_refuses(
    raw_redis: Redis, redis_key_prefix: str, run
) -> None:
    good, bad = _definition("a", offered=True), _definition("b", offered=True, prices=[{}])

    async def operate(store: RedisModelStore) -> None:
        with pytest.raises(InvalidModelError):
            await _import(store, json.dumps({"version": 1, "models": [good, bad]}).encode())
        assert _state(raw_redis, redis_key_prefix) == ({}, [])

        # An empty file is no reason to refuse, and leaves the table empty.
        await _import(store, b'{"version": 1, "models": []}')
        assert _state(raw_redis, redis_key_prefix) == ({}, [])

        await _import(store, json.dumps({"version": 1, "models": [good]}).encode())
        filled = _state(raw_redis, redis_key_prefix)
        other = json.dumps({"version": 1, "models": [good | {"name": "c"}]}).encode()
        with pytest.raises(ModelTableNotEmptyError):
            await _import(store, other)
        assert _state(raw_redis, redis_key_prefix) == filled

    run(operate)


def test_parallel_imports_fill_the_table_once(
    raw_redis: Redis, redis_url: str, redis_key_prefix: str
) -> None:
    files = [
        json.dumps({"version": 1, "models": [_definition(f"demo-{n}", offered=True)]}).encode()
        for n in range(6)
    ]

    results = asyncio.run(
        _at_once(redis_url, redis_key_prefix, [partial(_import, file=file) for file in files])
    )

    assert len([r for r in results if isinstance(r, ModelTableNotEmptyError)]) == 5
    table, events = _state(raw_redis, redis_key_prefix)
    assert (len(table), len(events)) == (1, 1)


# --- the connected providers ------------------------------------------------------------------


def test_publishing_the_providers_replaces_the_previous_list(
    raw_redis: Redis, redis_key_prefix: str, run
) -> None:
    async def operate(store: RedisModelStore) -> list[list[str]]:
        seen = [await store.connected_providers()]
        for kinds in (
            {"my_vllm": "openai-compatible", "azure": "openai-compatible"},
            {"claude": "anthropic"},
        ):
            await store.publish_providers(kinds)
            seen.append(await store.connected_providers())
        return seen

    assert run(operate) == [[], ["azure", "my_vllm"], ["claude"]]
    assert raw_redis.hgetall(f"{redis_key_prefix}:providers") == {"claude": "anthropic"}
