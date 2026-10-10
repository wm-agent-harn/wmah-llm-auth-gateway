"""Audit search and usage summary against a real PostgreSQL (#64, plan §4 #16, §3 B⑮).

The schema is not restated here: a disposable postgres:17 gets wmah-data's own
`V003__lag_audit_schema.sql`, read from the sibling checkout -- WMAH_DATA_MIGRATION_DIR, or
`../wmah-data/migration` next to this repository. Without docker or that file the tests
skip; LAG_ADMIN_REQUIRE_PG=1 turns the skip into a failure.

As in production, the app connects as a role that OWNS lag_audit, so the INSERT refusal
proven below comes from the read-only transaction alone, not from a missing privilege.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from llm_auth_gateway.admin_app.audit_pg import AuditReader
from tests.integration.admin_app_harness import sign_in

REQUIRE_ENV = "LAG_ADMIN_REQUIRE_PG"
MIGRATION_DIR_ENV = "WMAH_DATA_MIGRATION_DIR"
V003 = "V003__lag_audit_schema.sql"
POSTGRES_IMAGE = os.environ.get("LAG_TEST_POSTGRES_IMAGE", "postgres:17")
SUPERUSER_PASSWORD = "pg_root_local_pw"  # throwaway container only
APP_PASSWORD = "wm_user_local_pw"  # throwaway container only

NOW = datetime.now(UTC).replace(microsecond=0)
ALICE = {"kind": "admin_ui", "id": "alice"}
BOOTSTRAP = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}


def _unavailable(reason: str) -> None:
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{REQUIRE_ENV}=1 but {reason}")
    pytest.skip(reason)


def _migration_file() -> Path:
    raw = os.environ.get(MIGRATION_DIR_ENV, "").strip()
    directory = (
        Path(raw) if raw else Path(__file__).resolve().parents[2].parent / "wmah-data" / "migration"
    )
    return directory / V003


@pytest.fixture(scope="session")
def lag_audit_dsn() -> Iterator[str]:
    """A wm_user DSN for a database holding exactly wmah-data's lag_audit schema."""
    migration = _migration_file()
    if not migration.is_file():
        _unavailable(f"{migration} is not there (set {MIGRATION_DIR_ENV})")
    try:
        from docker.errors import DockerException
        from testcontainers.core.container import DockerContainer
    except ImportError:
        _unavailable("testcontainers is not installed")
    try:
        container = (
            DockerContainer(POSTGRES_IMAGE)
            .with_env("POSTGRES_PASSWORD", SUPERUSER_PASSWORD)
            .with_env("POSTGRES_DB", "wm_db")
            .with_exposed_ports(5432)
        )
        container.start()
    except DockerException as exc:
        _unavailable(f"docker could not start {POSTGRES_IMAGE}: {type(exc).__name__}")
    try:
        host, port = container.get_container_host_ip(), container.get_exposed_port(5432)
        root = f"postgresql://postgres:{SUPERUSER_PASSWORD}@{host}:{port}/wm_db"
        _wait_until_ready(root)
        with psycopg.connect(root, autocommit=True) as connection:
            connection.execute(f"create role wm_user login password '{APP_PASSWORD}'")
            connection.execute("grant create on database wm_db to wm_user")
        app_dsn = f"postgresql://wm_user:{APP_PASSWORD}@{host}:{port}/wm_db"
        with psycopg.connect(app_dsn, autocommit=True) as connection:
            connection.execute(migration.read_text())
        yield app_dsn
    finally:
        container.stop()


def _wait_until_ready(dsn: str) -> None:
    deadline = time.monotonic() + 60
    while True:
        try:
            with psycopg.connect(dsn, connect_timeout=2):
                return
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


def _seed(dsn: str, rows: list[dict[str, Any]]) -> None:
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("truncate lag_audit.usage_events")
        for row in rows:
            values = {
                "phase": None,
                "kid": None,
                "owner": None,
                "team": None,
                "action": None,
                "actor": None,
                "result": None,
                "provider_usage": None,
                "route": None,
                **row,
            }
            for name in ("actor", "provider_usage"):
                if values[name] is not None:
                    values[name] = Jsonb(values[name])
            connection.execute(
                "insert into lag_audit.usage_events (stream_entry_id, event_kind, phase, "
                "occurred_at, route, kid, owner, team, action, actor, result, provider_usage, "
                "raw) values (%(id)s, %(event_kind)s, %(phase)s, %(occurred_at)s, %(route)s, "
                "%(kid)s, %(owner)s, %(team)s, %(action)s, %(actor)s, %(result)s, "
                "%(provider_usage)s, '{}'::jsonb)",
                values,
            )


def _at(minutes_ago: int) -> datetime:
    return NOW - timedelta(minutes=minutes_ago)


def _period(**params: Any) -> dict[str, Any]:
    return {"since": _at(120).isoformat(), "until": _at(-1).isoformat(), **params}


@pytest.fixture
def audit_admin(make_admin_client, lag_audit_dsn):
    client, _settings = make_admin_client(database_url=lag_audit_dsn)
    sign_in(client)
    return client


# --- §4 #16 ---------------------------------------------------------------------------------


async def _insert_through(reader: AuditReader) -> None:
    async with reader.read_only_connection() as connection:
        await connection.execute(
            "insert into lag_audit.usage_events (stream_entry_id, event_kind, occurred_at, raw) "
            "values ('x-1', 'proxy_usage', now(), '{}'::jsonb)"
        )


def test_the_apps_connection_cannot_write_although_its_role_owns_the_table(lag_audit_dsn) -> None:
    _seed(lag_audit_dsn, [])

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        asyncio.run(_insert_through(AuditReader(lag_audit_dsn)))

    # The control: the same role, outside the read-only transaction, can.
    with psycopg.connect(lag_audit_dsn, autocommit=True) as connection:
        connection.execute(
            "insert into lag_audit.usage_events (stream_entry_id, event_kind, occurred_at, raw) "
            "values ('x-1', 'proxy_usage', now(), '{}'::jsonb)"
        )


# --- search ---------------------------------------------------------------------------------


def test_a_search_needs_a_whole_period_with_offsets(audit_admin) -> None:
    missing = audit_admin.get("/api/audit", params={"since": _at(60).isoformat()})
    naive = audit_admin.get(
        "/api/audit",
        params={"since": "2026-10-01T00:00:00", "until": "2026-10-02T00:00:00"},
    )
    empty = audit_admin.get(
        "/api/audit", params={"since": _at(10).isoformat(), "until": _at(10).isoformat()}
    )

    assert missing.status_code == 422
    assert (naive.status_code, naive.json()) == (400, {"error": "period_needs_utc_offset"})
    assert (empty.status_code, empty.json()) == (400, {"error": "period_empty"})


def test_a_search_returns_the_period_newest_first_and_honours_each_filter(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(
        lag_audit_dsn,
        [
            {"id": "1-0", "event_kind": "admin_lifecycle", "occurred_at": _at(90), "action": "issue",
             "kid": "k1", "owner": "dan", "team": "a", "actor": ALICE, "route": "/api/keys"},
            {"id": "2-0", "event_kind": "admin_lifecycle", "occurred_at": _at(60), "action": "revoke",
             "kid": "k1", "owner": "dan", "team": "a", "actor": BOOTSTRAP,
             "route": "/admin/secrets/k1/revoke"},
            {"id": "3-0", "event_kind": "console_lifecycle", "occurred_at": _at(30),
             "action": "create", "owner": "erin", "team": "b", "actor": ALICE,
             "route": "/api/accounts"},
            {"id": "4-0", "event_kind": "proxy_usage", "occurred_at": _at(10), "phase": "outcome",
             "kid": "k2", "owner": "erin", "team": "b", "result": "success"},
            # Outside the period on both sides.
            {"id": "0-0", "event_kind": "admin_lifecycle", "occurred_at": _at(500),
             "action": "issue", "actor": ALICE},
            {"id": "9-0", "event_kind": "admin_lifecycle", "occurred_at": NOW + timedelta(hours=2),
             "action": "issue", "actor": ALICE},
        ],
    )

    def ids(**filters: Any) -> list[str]:
        response = audit_admin.get("/api/audit", params=_period(**filters))
        assert response.status_code == 200, response.text
        return [event["stream_entry_id"] for event in response.json()["events"]]

    assert ids() == ["4-0", "3-0", "2-0", "1-0"]
    assert ids(actor_kind="admin_ui", actor_id="alice") == ["3-0", "1-0"]
    assert ids(event_kind="admin_lifecycle") == ["2-0", "1-0"]
    assert ids(action="revoke") == ["2-0"]
    assert ids(kid="k1") == ["2-0", "1-0"]
    assert ids(owner="erin") == ["4-0", "3-0"]
    assert ids(team="a") == ["2-0", "1-0"]
    (event,) = audit_admin.get("/api/audit", params=_period(kid="k2")).json()["events"]
    assert event["occurred_at"] == _at(10).isoformat()
    assert (event["result"], event["actor"]) == ("success", None)


def test_pages_split_a_tie_without_repeating_or_skipping(audit_admin, lag_audit_dsn) -> None:
    tie = _at(20)
    _seed(
        lag_audit_dsn,
        [
            {"id": f"{n}-0", "event_kind": "admin_lifecycle", "occurred_at": tie, "action": "issue"}
            for n in (1, 2, 10)
        ]
        + [{"id": "5-0", "event_kind": "admin_lifecycle", "occurred_at": _at(5), "action": "issue"}],
    )

    seen: list[str] = []
    cursor = None
    while True:
        params = _period(limit=1, **({"cursor": cursor} if cursor else {}))
        page = audit_admin.get("/api/audit", params=params).json()
        seen.extend(event["stream_entry_id"] for event in page["events"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert len(seen) == 4
    assert seen[0] == "5-0"
    assert sorted(seen[1:]) == ["1-0", "10-0", "2-0"]


def test_a_cursor_this_app_did_not_issue_is_refused(audit_admin) -> None:
    for cursor in ("not-base64!", "e30", "eyJ0IjoiMjAyNi0xMC0wMVQwMDowMDowMCIsImlkIjoiYQB4In0"):
        response = audit_admin.get("/api/audit", params=_period(cursor=cursor))
        assert (response.status_code, response.json()) == (400, {"error": "invalid_cursor"})


# --- summary --------------------------------------------------------------------------------


def test_the_summary_counts_outcomes_and_tokens_per_key_and_per_owner(
    audit_admin, lag_audit_dsn
) -> None:
    def outcome(id_: str, kid: str, owner: str, result: str, tokens: Any, minutes: int = 10):
        return {"id": id_, "event_kind": "proxy_usage", "phase": "outcome", "kid": kid,
                "owner": owner, "result": result, "occurred_at": _at(minutes),
                "provider_usage": None if tokens is None else {"total_tokens": tokens}}

    _seed(
        lag_audit_dsn,
        [
            outcome("1-0", "k1", "dan", "success", 10),
            outcome("2-0", "k1", "dan", "success", 5),
            outcome("3-0", "k1", "dan", "provider_error", None),
            outcome("4-0", "k2", "dan", "success", "12"),  # not a number: not summed
            outcome("5-0", "k3", "erin", "success", 7),
            outcome("6-0", "k3", "erin", "success", 1000, minutes=500),  # outside the period
            {"id": "7-0", "event_kind": "proxy_usage", "phase": "attempt", "kid": "k1",
             "owner": "dan", "occurred_at": _at(10)},
        ],
    )

    by_kid = audit_admin.get("/api/usage/summary", params=_period(by="kid"))
    by_owner = audit_admin.get("/api/usage/summary", params=_period(by="owner"))

    assert by_kid.json() == {
        "by": "kid",
        "rows": [
            {"key": "k1", "requests": 3, "successes": 2, "total_tokens": 15},
            {"key": "k2", "requests": 1, "successes": 1, "total_tokens": 0},
            {"key": "k3", "requests": 1, "successes": 1, "total_tokens": 7},
        ],
    }
    assert by_owner.json() == {
        "by": "owner",
        "rows": [
            {"key": "dan", "requests": 4, "successes": 3, "total_tokens": 15},
            {"key": "erin", "requests": 1, "successes": 1, "total_tokens": 7},
        ],
    }
    assert audit_admin.get("/api/usage/summary", params=_period(by="team")).status_code == 422


def test_an_unreachable_audit_database_is_a_503_not_a_500(make_admin_client) -> None:
    client, _settings = make_admin_client(
        database_url="postgresql://wm_user:unused@127.0.0.1:1/wm_db"
    )
    sign_in(client)

    response = client.get("/api/audit", params=_period())

    assert (response.status_code, response.json()) == (503, {"error": "audit_database_unavailable"})
