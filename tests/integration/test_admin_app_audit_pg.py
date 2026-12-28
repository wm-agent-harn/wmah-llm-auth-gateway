"""Audit search and usage summary against a real PostgreSQL (#64, plan §4 #16, §3 B⑮), and
the CSV exports and the keys' last use read from it (#95).

The schema is not restated here: a disposable postgres:17 gets wmah-data's own
`V003__lag_audit_schema.sql`, read from the sibling checkout -- WMAH_DATA_MIGRATION_DIR, or
`../wmah-data/migration` next to this repository. Without docker or that file the tests
skip; LAG_ADMIN_REQUIRE_PG=1 turns the skip into a failure.

As in production, the app connects as a role that OWNS lag_audit, so the INSERT refusal
proven below comes from the read-only transaction alone, not from a missing privilege.
"""

from __future__ import annotations

import asyncio
import csv
import gc
import importlib.resources
import io
import json
import logging
import os
import socket
import threading
import time
import zoneinfo
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest
import uvicorn
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from llm_auth_gateway.admin_app.audit_pg import (
    EXPORT_CHUNK_ROWS,
    HISTOGRAM_BUCKETS,
    PG_ABBREVIATION_ZONES,
    PG_STATEMENT_TIMEOUT_SECONDS,
    SUMMARY_MAX_ROWS,
    USAGE_BUCKETS,
    AuditReader,
    _known_time_zones,
    bucket_starts,
    local_midnight,
    resolve_time_zone,
)
from llm_auth_gateway.admin_app.main import uvicorn_config
from llm_auth_gateway.admin_app.app import (
    CHART_READ_WAIT_SECONDS,
    CHART_READS_MAX,
    CSV_EXPORT_WAIT_SECONDS,
    CSV_EXPORTS_MAX,
    LAST_USED_WAIT_SECONDS,
    ExportEndedEarly,
)
from llm_auth_gateway.claude_answer import chat_completion
from llm_auth_gateway.usage import UsageEvent, UsageEventKind, UsageEventPhase
from tests.claude_fake import answer
from tests.conftest import (
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)
from tests.integration.admin_app_harness import ALICE_PASSWORD, admin_settings, csrf, sign_in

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


def test_the_summary_counts_a_claude_answers_tokens(audit_admin, lag_audit_dsn) -> None:
    # What the gateway records of a Claude answer has the total an OpenAI one has; the Messages
    # API gives none, and the tokens it read from or wrote to the cache beside its input.
    completion = chat_completion(
        json.dumps(
            answer(
                usage={
                    "input_tokens": 10,
                    "cache_creation_input_tokens": 20,
                    "cache_read_input_tokens": 100,
                    "output_tokens": 20,
                    "output_tokens_details": {"thinking_tokens": 8},
                }
            )
        ).encode(),
        settings=make_settings(
            redis_url=UNUSED_REDIS_URL,
            redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
            provider_base_url=UNUSED_PROVIDER_BASE_URL,
        ),
        created=0,
    )
    outcome = {"event_kind": "proxy_usage", "phase": "outcome", "result": "success", "kid": "k1"}
    usages = [completion.body["usage"], {"total_tokens": 5}]
    _seed(
        lag_audit_dsn,
        [
            outcome | {"id": f"{n}-0", "occurred_at": _at(10), "provider_usage": usage}
            for n, usage in enumerate(usages, start=1)
        ],
    )

    summary = audit_admin.get("/api/usage/summary", params=_period(by="kid"))

    assert summary.json()["rows"] == [
        {"key": "k1", "requests": 2, "successes": 2, "total_tokens": 155}
    ]


BIGINT_MAX = 2**63 - 1


def test_a_token_count_past_bigint_counts_as_nothing_and_a_sum_past_it_stops_there(
    audit_admin, lag_audit_dsn
) -> None:
    # k1: one sane count and three a provider should never send -- one past bigint, a
    # negative one and an absurd float. k2: two counts each in range whose sum is not.
    _seed(
        lag_audit_dsn,
        [
            _outcome("1-0", _seoul(1, 9, 5), "k1", "dan", "success", 10),
            _outcome("2-0", _seoul(1, 9, 10), "k1", "dan", "success", BIGINT_MAX + 1),
            _outcome("3-0", _seoul(1, 9, 15), "k1", "dan", "success", -5),
            _outcome("4-0", _seoul(1, 9, 20), "k1", "dan", "success", 1e30),
            _outcome("5-0", _seoul(1, 10, 5), "k2", "dan", "success", BIGINT_MAX),
            _outcome("6-0", _seoul(1, 10, 10), "k2", "dan", "success", BIGINT_MAX),
        ],
    )
    period = {"since": _seoul(1, 9).isoformat(), "until": _seoul(1, 11).isoformat()}
    chart = {**period, "bucket": "hour", "tz": "Asia/Seoul"}

    by_kid = audit_admin.get("/api/usage/summary", params={**period, "by": "kid"})
    by_owner = audit_admin.get("/api/usage/summary", params={**period, "by": "owner"})
    usage = audit_admin.get("/api/usage/timeseries", params=chart)
    keys = audit_admin.get("/api/usage/timeseries", params={**chart, "group_by": "kid"})

    for response in (by_kid, by_owner, usage, keys):
        assert response.status_code == 200, response.text
    assert [(row["key"], row["total_tokens"]) for row in by_kid.json()["rows"]] == [
        ("k1", 10), ("k2", BIGINT_MAX),
    ]
    assert [(row["key"], row["total_tokens"]) for row in by_owner.json()["rows"]] == [
        ("dan", BIGINT_MAX),
    ]
    assert [point["total_tokens"] for point in usage.json()["points"]] == [10, BIGINT_MAX]
    assert [
        (item["key"], [point["total_tokens"] for point in item["points"]])
        for item in keys.json()["series"]
    ] == [("k1", [10, 0]), ("k2", [0, BIGINT_MAX])]


def test_an_unreachable_audit_database_is_a_503_not_a_500(make_admin_client) -> None:
    client, _settings = make_admin_client(
        database_url="postgresql://wm_user:unused@127.0.0.1:1/wm_db"
    )
    sign_in(client)

    response = client.get("/api/audit", params=_period())

    assert (response.status_code, response.json()) == (503, {"error": "audit_database_unavailable"})


# --- chart reads: buckets in the operator's zone --------------------------------------------

SEOUL = ZoneInfo("Asia/Seoul")


def _seoul(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, tzinfo=SEOUL)


def _outcome(id_: str, at: datetime, kid: str, owner: str, result: str, tokens: Any) -> dict:
    return {"id": id_, "event_kind": "proxy_usage", "phase": "outcome", "kid": kid,
            "owner": owner, "result": result, "occurred_at": at,
            "provider_usage": None if tokens is None else {"total_tokens": tokens}}


def test_the_timeseries_counts_outcomes_per_local_hour_and_fills_the_empty_ones(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(
        lag_audit_dsn,
        [
            _outcome("1-0", _seoul(1, 9, 10), "k1", "dan", "success", 10),
            _outcome("2-0", _seoul(1, 9, 50), "k1", "dan", "provider_error", None),
            _outcome("3-0", _seoul(1, 11, 5), "k2", "erin", "success", 7),
            # Not proxy outcomes, and outside the period: none of them counts.
            {"id": "4-0", "event_kind": "proxy_usage", "phase": "attempt", "kid": "k1",
             "owner": "dan", "occurred_at": _seoul(1, 9, 20)},
            {"id": "5-0", "event_kind": "admin_lifecycle", "occurred_at": _seoul(1, 10),
             "action": "issue", "actor": ALICE},
            _outcome("6-0", _seoul(1, 12, 0), "k1", "dan", "success", 1000),
        ],
    )
    period = {"since": _seoul(1, 9).isoformat(), "until": _seoul(1, 12).isoformat(),
              "bucket": "hour", "tz": "Asia/Seoul"}

    def points(**filters: Any) -> list[dict[str, Any]]:
        response = audit_admin.get("/api/usage/timeseries", params={**period, **filters})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["bucket"], body["tz"]) == ("hour", "Asia/Seoul")
        return body["points"]

    assert points() == [
        {"start": "2026-10-01T09:00:00+09:00", "requests": 2, "successes": 1, "total_tokens": 10},
        {"start": "2026-10-01T10:00:00+09:00", "requests": 0, "successes": 0, "total_tokens": 0},
        {"start": "2026-10-01T11:00:00+09:00", "requests": 1, "successes": 1, "total_tokens": 7},
    ]
    assert [p["requests"] for p in points(kid="k1")] == [2, 0, 0]
    assert [p["requests"] for p in points(owner="erin")] == [0, 0, 1]


def test_the_timeseries_by_kid_gives_the_leading_keys_and_folds_the_rest(
    audit_admin, lag_audit_dsn
) -> None:
    rows = []
    # k1 4 requests, k2 3, k3 2, k4 and k5 1 each; one outcome without a kid.
    for index, (kid, hour) in enumerate(
        [("k1", 9), ("k1", 9), ("k1", 10), ("k1", 11), ("k2", 9), ("k2", 11), ("k2", 11),
         ("k3", 10), ("k3", 10), ("k4", 9), ("k5", 11)]
    ):
        rows.append(_outcome(f"{index}-0", _seoul(1, hour, 5), kid, "dan", "success", 1))
    rows.append({"id": "x-0", "event_kind": "proxy_usage", "phase": "outcome",
                 "occurred_at": _seoul(1, 9, 30), "result": "auth_error"})
    _seed(lag_audit_dsn, rows)
    period = {"since": _seoul(1, 9).isoformat(), "until": _seoul(1, 12).isoformat(),
              "bucket": "hour", "tz": "Asia/Seoul", "group_by": "kid"}

    def series(**params: Any) -> list[tuple[Any, ...]]:
        response = audit_admin.get("/api/usage/timeseries", params={**period, **params})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["bucket"], body["tz"], body["group_by"]) == ("hour", "Asia/Seoul", "kid")
        return [
            (item["key"], item["other"], item.get("folded"),
             [point["requests"] for point in item["points"]])
            for item in body["series"]
        ]

    assert series() == [
        ("k1", False, None, [2, 1, 1]),
        ("k2", False, None, [1, 0, 2]),
        ("k3", False, None, [0, 2, 0]),
        (None, True, 2, [1, 0, 1]),
    ]
    assert series(top=1) == [("k1", False, None, [2, 1, 1]), (None, True, 4, [2, 2, 3])]
    assert series(top=10)[-1] == ("k5", False, None, [0, 0, 1])
    # The ungrouped form still counts the outcome without a kid; the grouped one, like the
    # summary, does not.
    ungrouped = audit_admin.get(
        "/api/usage/timeseries", params={k: v for k, v in period.items() if k != "group_by"}
    ).json()
    assert [point["requests"] for point in ungrouped["points"]] == [5, 3, 4]
    for refused in ({"top": 0}, {"top": 99}, {"group_by": "owner"}):
        assert audit_admin.get(
            "/api/usage/timeseries", params={**period, **refused}
        ).status_code == 422


# Tied kids whose order in this database's collation is not their code-point order: case,
# `-` and `_` weigh differently in each (en_US.utf8 sets punctuation and case aside first).
TIED_KIDS = ["kid-b", "kid_a", "KID-c", "Kid_d", "kidA", "kidb"]


def test_the_leading_keys_and_their_tie_order_are_the_summarys(
    audit_admin, lag_audit_dsn
) -> None:
    # One key ahead of the rest, then six tied at two outcomes each.
    rows = [_outcome(f"lead-{n}", _seoul(1, 9, n), "lead", "dan", "success", 1) for n in range(3)]
    for index, kid in enumerate(TIED_KIDS):
        rows += [
            _outcome(f"{index}-{hour}", _seoul(1, hour, 5), kid, "dan", "success", 1)
            for hour in (9, 10)
        ]
    _seed(lag_audit_dsn, rows)
    period = {"since": _seoul(1, 9).isoformat(), "until": _seoul(1, 11).isoformat()}

    summary = audit_admin.get("/api/usage/summary", params={**period, "by": "kid"})
    assert summary.status_code == 200, summary.text
    ordered = [row["key"] for row in summary.json()["rows"]]
    # The case the test is for: the summary's tie order is not the code-point one.
    assert ordered[0] == "lead"
    assert ordered[1:] != sorted(TIED_KIDS)
    for top in (1, 3, 5, len(ordered)):
        response = audit_admin.get(
            "/api/usage/timeseries",
            params={**period, "bucket": "hour", "tz": "Asia/Seoul", "group_by": "kid", "top": top},
        )
        assert response.status_code == 200, response.text
        series = response.json()["series"]
        leaders = [item["key"] for item in series if not item["other"]]
        assert leaders == ordered[:top], top
        folded = [item["folded"] for item in series if item["other"]]
        assert folded == ([len(ordered) - top] if top < len(ordered) else []), top


def test_a_day_is_the_operators_day_not_utcs(audit_admin, lag_audit_dsn) -> None:
    # 23:30 on 1 Oct and 08:00 on 2 Oct in Seoul are both 1 Oct in UTC.
    _seed(
        lag_audit_dsn,
        [
            _outcome("1-0", _seoul(1, 23, 30), "k1", "dan", "success", 1),
            _outcome("2-0", _seoul(2, 8, 0), "k1", "dan", "success", 1),
        ],
    )
    period = {"since": _seoul(1, 0).isoformat(), "until": _seoul(3, 0).isoformat(),
              "bucket": "day"}

    seoul = audit_admin.get("/api/usage/timeseries", params={**period, "tz": "Asia/Seoul"})
    utc = audit_admin.get("/api/usage/timeseries", params={**period, "tz": "UTC"})

    assert [(p["start"], p["requests"]) for p in seoul.json()["points"]] == [
        ("2026-10-01T00:00:00+09:00", 1),
        ("2026-10-02T00:00:00+09:00", 1),
    ]
    assert [(p["start"], p["requests"]) for p in utc.json()["points"]] == [
        ("2026-09-30T00:00:00+00:00", 0),
        ("2026-10-01T00:00:00+00:00", 2),
        ("2026-10-02T00:00:00+00:00", 0),
    ]


def test_the_histogram_counts_six_hour_buckets_under_the_searchs_own_filters(
    audit_admin, lag_audit_dsn
) -> None:
    def admin_event(id_: str, at: datetime, actor: dict[str, str]) -> dict[str, Any]:
        return {"id": id_, "event_kind": "admin_lifecycle", "occurred_at": at,
                "action": "issue", "kid": "k1", "actor": actor}

    _seed(
        lag_audit_dsn,
        [
            admin_event("1-0", _seoul(1, 1), ALICE),  # before the period
            admin_event("2-0", _seoul(1, 5, 59), ALICE),
            admin_event("3-0", _seoul(1, 6), BOOTSTRAP),
            admin_event("4-0", _seoul(1, 13), ALICE),
            admin_event("5-0", _seoul(1, 13, 30), BOOTSTRAP),
        ],
    )
    period = {"since": _seoul(1, 3).isoformat(), "until": _seoul(1, 19).isoformat()}

    def histogram(**filters: Any) -> list[tuple[str, int]]:
        response = audit_admin.get(
            "/api/audit/histogram",
            params={**period, "bucket": "6h", "tz": "Asia/Seoul", **filters},
        )
        assert response.status_code == 200, response.text
        return [(p["start"], p["count"]) for p in response.json()["points"]]

    assert histogram() == [
        ("2026-10-01T00:00:00+09:00", 1),
        ("2026-10-01T06:00:00+09:00", 1),
        ("2026-10-01T12:00:00+09:00", 2),
        ("2026-10-01T18:00:00+09:00", 0),
    ]
    alice = {"actor_kind": "admin_ui", "actor_id": "alice"}
    assert [count for _start, count in histogram(**alice)] == [1, 0, 1, 0]
    # The same filters, the same events: the histogram adds up to what the search lists.
    listed = audit_admin.get("/api/audit", params={**period, **alice}).json()["events"]
    assert len(listed) == 2


# Three events alike, and two that differ from them in the one field filtered on.
HISTOGRAM_FILTER_MATCH = {"event_kind": "admin_lifecycle", "action": "issue", "kid": "k1",
                          "owner": "dan", "team": "a"}
HISTOGRAM_FILTER_OTHER = {"event_kind": "console_lifecycle", "action": "revoke", "kid": "k2",
                          "owner": "erin", "team": "b"}


@pytest.mark.parametrize("field", sorted(HISTOGRAM_FILTER_MATCH))
def test_the_histogram_adds_up_to_what_the_search_lists_under_each_filter(
    audit_admin, lag_audit_dsn, field: str
) -> None:
    _seed(
        lag_audit_dsn,
        [{"id": f"{n}-0", "occurred_at": _at(10 + n), **HISTOGRAM_FILTER_MATCH} for n in range(3)]
        + [
            {"id": f"{n}-0", "occurred_at": _at(10 + n), **HISTOGRAM_FILTER_MATCH,
             field: HISTOGRAM_FILTER_OTHER[field]}
            for n in range(3, 5)
        ],
    )
    params = _period(**{field: HISTOGRAM_FILTER_MATCH[field]})

    histogram = audit_admin.get(
        "/api/audit/histogram", params={**params, "bucket": "hour", "tz": "UTC"}
    )
    listed = audit_admin.get("/api/audit", params=params)

    assert histogram.status_code == listed.status_code == 200, (histogram.text, listed.text)
    total = sum(point["count"] for point in histogram.json()["points"])
    assert total == len(listed.json()["events"]) == 3


def _ledger_rows(dsn: str) -> int:
    with psycopg.connect(dsn) as connection:
        row = connection.execute("select count(*) from lag_audit.usage_events").fetchone()
    assert row is not None
    return row[0]


def test_the_chart_reads_write_nothing_and_log_no_filter_value(
    audit_admin, lag_audit_dsn, caplog
) -> None:
    owner = "owner-sentinel-not-to-be-logged"
    _seed(
        lag_audit_dsn,
        [
            _outcome("1-0", _at(10), "k1", owner, "success", 1),
            {"id": "2-0", "event_kind": "admin_lifecycle", "occurred_at": _at(20),
             "action": "issue", "kid": "k1", "owner": owner, "actor": ALICE},
        ],
    )
    before = _ledger_rows(lag_audit_dsn)
    chart = _period(bucket="hour", tz="UTC", owner=owner)

    with caplog.at_level(logging.DEBUG):
        usage = audit_admin.get("/api/usage/timeseries", params=chart)
        by_kid = audit_admin.get("/api/usage/timeseries", params={**chart, "group_by": "kid"})
        histogram = audit_admin.get("/api/audit/histogram", params=chart)

    # Each read was served, and counted what was seeded.
    assert sum(point["requests"] for point in usage.json()["points"]) == 1
    (series,) = by_kid.json()["series"]
    assert sum(point["requests"] for point in series["points"]) == 1
    assert sum(point["count"] for point in histogram.json()["points"]) == 2
    assert _ledger_rows(lag_audit_dsn) == before == 2
    # The test's own client (httpx) logs every URL it sends, the filter included: proof that
    # the capture saw these reads. Every other record is the app's, and none carries it.
    client = [record for record in caplog.records if record.name == "httpx"]
    app = [record for record in caplog.records if record.name != "httpx"]
    assert any(owner in record.getMessage() for record in client)
    assert owner not in " ".join(str(record.__dict__) for record in app)


def test_the_chart_reads_refuse_an_unknown_zone_a_bucket_they_lack_and_too_many_buckets(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    day = {"since": _seoul(1, 0).isoformat(), "until": _seoul(2, 0).isoformat()}
    long = {"since": _seoul(1, 0).isoformat(),
            "until": (_seoul(1, 0) + timedelta(days=40)).isoformat()}

    for path, bucket in (("/api/usage/timeseries", "hour"), ("/api/audit/histogram", "6h")):
        unknown = audit_admin.get(path, params={**day, "bucket": bucket, "tz": "Mars/Olympus"})
        relative = audit_admin.get(path, params={**day, "bucket": bucket, "tz": "../UTC"})
        too_long = audit_admin.get(path, params={**long, "bucket": "hour", "tz": "UTC"})
        naive = audit_admin.get(
            path,
            params={"since": "2026-10-01T00:00:00", "until": "2026-10-02T00:00:00",
                    "bucket": "day", "tz": "UTC"},
        )
        assert (unknown.status_code, unknown.json()) == (400, {"error": "invalid_timezone"})
        assert (relative.status_code, relative.json()) == (400, {"error": "invalid_timezone"})
        assert (too_long.status_code, too_long.json()) == (
            400, {"error": "period_too_long_for_bucket"}
        )
        assert (naive.status_code, naive.json()) == (400, {"error": "period_needs_utc_offset"})
        assert audit_admin.get(path, params={**day, "tz": "UTC"}).status_code == 422
    assert audit_admin.get(
        "/api/usage/timeseries", params={**day, "bucket": "6h", "tz": "UTC"}
    ).status_code == 422
    # A day bucket over the same long period is fine.
    assert audit_admin.get(
        "/api/usage/timeseries", params={**long, "bucket": "day", "tz": "UTC"}
    ).status_code == 200


def test_a_nul_in_a_chart_reads_filter_is_refused_before_postgresql_sees_it(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    period = {"since": _seoul(1, 0).isoformat(), "until": _seoul(2, 0).isoformat(),
              "bucket": "hour", "tz": "Asia/Seoul"}

    for path, name in (
        ("/api/usage/timeseries", "kid"),
        ("/api/usage/timeseries", "owner"),
        ("/api/audit/histogram", "kid"),
        ("/api/audit/histogram", "actor_id"),
    ):
        response = audit_admin.get(path, params={**period, name: "a\x00b"})
        assert (response.status_code, response.json()) == (
            400, {"error": "invalid_filter"}
        ), (path, name)


def test_a_zone_postgresql_reads_as_a_fixed_offset_abbreviation_is_refused(
    audit_admin, lag_audit_dsn
) -> None:
    # Why: this PostgreSQL reads CET as the abbreviation (+01:00 all year), the tz database
    # as a zone with DST -- a summer day would start an hour apart on the two sides.
    summer = datetime(2026, 7, 1, 12, tzinfo=UTC)
    with psycopg.connect(lag_audit_dsn) as connection:
        row = connection.execute(
            "select date_trunc('day', %s::timestamptz, 'CET')", (summer,)
        ).fetchone()
    assert row is not None
    assert row[0] != local_midnight(summer, ZoneInfo("CET"))
    _seed(lag_audit_dsn, [_outcome("1-0", summer, "k1", "dan", "success", 1)])
    day = {"since": "2026-07-01T00:00:00+02:00", "until": "2026-07-02T00:00:00+02:00",
           "bucket": "day", "tz": "CET"}

    for path in ("/api/usage/timeseries", "/api/audit/histogram"):
        response = audit_admin.get(path, params=day)
        assert (response.status_code, response.json()) == (
            400, {"error": "invalid_timezone"}
        ), path


def test_the_refused_bare_names_are_this_hosts_that_postgresql_reads_as_abbreviations(
    lag_audit_dsn,
) -> None:
    # PostgreSQL looks a zone string up among its abbreviations first, case-insensitively.
    with psycopg.connect(lag_audit_dsn) as connection:
        setting = connection.execute("show timezone_abbreviations").fetchone()
        abbreviations = {
            abbrev.lower()
            for (abbrev,) in connection.execute("select abbrev from pg_timezone_abbrevs")
        }
    bare = {name for name in _known_time_zones() if "/" not in name}

    assert setting == ("Default",)
    assert PG_ABBREVIATION_ZONES == {name for name in bare if name.lower() in abbreviations}


def test_a_refused_bare_name_is_a_400_on_both_chart_reads(audit_admin, lag_audit_dsn) -> None:
    _seed(lag_audit_dsn, [_outcome("1-0", _seoul(1, 9, 10), "k1", "dan", "success", 1)])
    day = {"since": _seoul(1, 0).isoformat(), "until": _seoul(2, 0).isoformat(), "bucket": "day"}

    for name in sorted(PG_ABBREVIATION_ZONES - {"UTC"}):
        for path in ("/api/usage/timeseries", "/api/audit/histogram"):
            response = audit_admin.get(path, params={**day, "tz": name})
            assert (response.status_code, response.json()) == (
                400, {"error": "invalid_timezone"}
            ), (name, path)


def _postgresql_knows(dsn: str, name: str) -> bool:
    with psycopg.connect(dsn) as connection:
        try:
            connection.execute("select date_trunc('day', now(), %s)", (name,))
        except psycopg.errors.InvalidParameterValue:
            return False
    return True


def test_every_bare_name_taken_is_served_or_refused_by_postgresql_never_a_500(
    audit_admin, lag_audit_dsn
) -> None:
    # One row in the period: an empty scan never evaluates the zone.
    _seed(lag_audit_dsn, [_outcome("1-0", _seoul(1, 9, 10), "k1", "dan", "success", 1)])
    day = {"since": _seoul(1, 0).isoformat(), "until": _seoul(2, 0).isoformat(), "bucket": "day"}
    taken = sorted(
        name for name in _known_time_zones()
        if "/" not in name and name not in PG_ABBREVIATION_ZONES
    )

    assert taken
    for name in taken:
        expected = (200, None) if _postgresql_knows(lag_audit_dsn, name) else (
            400, {"error": "invalid_timezone"}
        )
        for path in ("/api/usage/timeseries", "/api/audit/histogram"):
            response = audit_admin.get(path, params={**day, "tz": name})
            body = None if response.status_code == 200 else response.json()
            assert (response.status_code, body) == expected, (name, path)


# A bare name PostgreSQL does not read as an abbreviation, whose zone keeps DST. On 1 Nov 2026
# it falls back at 02:00 EDT (-04:00) to 01:00 EST (-05:00): that day is 25 hours long.
# postgres:17 has no EST5EDT in its tz database and reads the name as a POSIX zone spec with
# today's US DST rule, which is the IANA zone's from 2007 on -- what this period exercises.
DST_BARE_ZONE = "EST5EDT"


def test_a_bare_zone_with_dst_buckets_its_days_alike_in_python_and_postgresql(
    audit_admin, lag_audit_dsn
) -> None:
    zone = ZoneInfo(DST_BARE_ZONE)
    since = datetime(2026, 10, 31, 0, tzinfo=zone)
    until = datetime(2026, 11, 3, 0, tzinfo=zone)
    # Every half hour of the period, as instants: each side's day for each.
    instants = [
        since.astimezone(UTC) + timedelta(minutes=30 * n)
        for n in range(int((until - since) / timedelta(minutes=30)))
    ]
    with psycopg.connect(lag_audit_dsn) as connection:
        sql_days = [
            row[0]
            for row in connection.execute(
                "select date_trunc('day', t, %s) from unnest(%s::timestamptz[]) as t",
                (DST_BARE_ZONE, instants),
            ).fetchall()
        ]
    assert sql_days == [local_midnight(instant, zone) for instant in instants]

    # And through the app: the axis computed here is the one the query's rows land on --
    # an hour off on either side would add a bucket rather than fill one.
    at = [
        datetime(2026, 10, 31, 23, 30, tzinfo=zone),
        datetime(2026, 11, 1, 1, 30, tzinfo=zone),  # the first 01:30, EDT
        datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=zone),  # the second, EST
        datetime(2026, 11, 1, 23, 30, tzinfo=zone),
        datetime(2026, 11, 2, 0, 30, tzinfo=zone),
    ]
    _seed(
        lag_audit_dsn,
        [_outcome(f"{n}-0", instant, "k1", "dan", "success", 1) for n, instant in enumerate(at)],
    )
    axis = bucket_starts("day", since, until, zone, local_midnight(since, zone))
    params = {"since": since.isoformat(), "until": until.isoformat(), "bucket": "day",
              "tz": DST_BARE_ZONE}

    usage = audit_admin.get("/api/usage/timeseries", params=params)
    histogram = audit_admin.get("/api/audit/histogram", params=params)

    assert usage.status_code == histogram.status_code == 200, (usage.text, histogram.text)
    expected = list(zip([start.isoformat() for start in axis], [1, 3, 1], strict=True))
    assert [(p["start"], p["requests"]) for p in usage.json()["points"]] == expected
    assert [(p["start"], p["count"]) for p in histogram.json()["points"]] == expected


AZORES = "Atlantic/Azores"


def _azores(day: int, hour: int, minute: int = 0, *, fold: int = 0) -> datetime:
    return datetime(2026, 10, day, hour, minute, fold=fold, tzinfo=ZoneInfo(AZORES))


def test_a_day_whose_midnight_a_dst_change_repeats_is_one_bucket(
    audit_admin, lag_audit_dsn
) -> None:
    # 25 Oct 2026, the Azores fall back at 01:00 (+00:00) to 00:00 (-01:00): midnight
    # happens twice, and date_trunc starts the day at the second.
    _seed(
        lag_audit_dsn,
        [
            _outcome("1-0", _azores(24, 12), "k1", "dan", "success", 1),
            _outcome("2-0", _azores(25, 0, 30), "k1", "dan", "success", 1),  # first 00:30
            _outcome("3-0", _azores(25, 0, 30, fold=1), "k1", "dan", "success", 1),  # second
            _outcome("4-0", _azores(25, 12), "k1", "dan", "success", 1),
            _outcome("5-0", _azores(26, 12), "k1", "dan", "success", 1),
        ],
    )
    period = {"since": _azores(24, 0).isoformat(), "until": _azores(27, 0).isoformat(),
              "bucket": "day", "tz": AZORES}
    days = ["2026-10-24T00:00:00+00:00", "2026-10-25T00:00:00-01:00",
            "2026-10-26T00:00:00-01:00"]

    usage = audit_admin.get("/api/usage/timeseries", params=period)
    by_kid = audit_admin.get("/api/usage/timeseries", params={**period, "group_by": "kid"})
    histogram = audit_admin.get("/api/audit/histogram", params=period)

    assert [(p["start"], p["requests"]) for p in usage.json()["points"]] == list(
        zip(days, [1, 3, 1], strict=True)
    )
    (series,) = by_kid.json()["series"]
    assert [(p["start"], p["requests"]) for p in series["points"]] == list(
        zip(days, [1, 3, 1], strict=True)
    )
    assert [(p["start"], p["count"]) for p in histogram.json()["points"]] == list(
        zip(days, [1, 3, 1], strict=True)
    )


def test_a_period_whose_buckets_leave_the_years_a_datetime_holds_is_a_400_not_a_500(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    # Year 1 in UTC is year 0 in New York; the last day of 9999 in UTC reaches 10000 in Seoul;
    # year 1 in Tokyo starts its first local day in year 0 in UTC.
    first = {"since": "0001-01-01T00:00:00Z", "until": "0001-01-02T00:00:00Z"}
    last = {"since": "9999-12-31T00:00:00Z", "until": "9999-12-31T23:59:00Z"}
    reads = [
        ("/api/audit/histogram", bucket, {}) for bucket in HISTOGRAM_BUCKETS
    ] + [
        ("/api/usage/timeseries", bucket, extra)
        for bucket in USAGE_BUCKETS
        for extra in ({}, {"group_by": "kid"})
    ]

    for path, bucket, extra in reads:
        for period, tz in (
            (first, "America/New_York"), (last, "Asia/Seoul"), (first, "Asia/Tokyo")
        ):
            response = audit_admin.get(
                path, params={**period, **extra, "bucket": bucket, "tz": tz}
            )
            assert (response.status_code, response.json()) == (
                400, {"error": "period_out_of_range"}
            ), (path, bucket, extra, period, tz)
        # The same first day, in UTC, stays inside the years and is served.
        served = audit_admin.get(
            path, params={**first, **extra, "bucket": bucket, "tz": "UTC"}
        )
        assert served.status_code == 200, (path, bucket, extra, served.text)


# A real zone's TZif file, copied under a name no tz database carries: Python's check then
# takes the name while PostgreSQL's own tz database does not know it.
FAKE_ZONE = "Lag/Test_Zone"
FAKE_ZONE_SOURCE = "Asia/Seoul"


def _tzif(name: str) -> bytes:
    """`name`'s TZif file: from the first zoneinfo.TZPATH entry holding it, else tzdata."""
    for directory in zoneinfo.TZPATH:
        candidate = Path(directory, *name.split("/"))
        if candidate.is_file():
            return candidate.read_bytes()
    try:
        package = importlib.resources.files("tzdata.zoneinfo")
    except ModuleNotFoundError:
        pytest.fail(
            f"no TZif file for {name}: none under zoneinfo.TZPATH {zoneinfo.TZPATH}, "
            "and the tzdata package is not importable"
        )
    return package.joinpath(*name.split("/")).read_bytes()


def test_a_zone_python_knows_and_postgresql_lacks_is_a_400_not_a_500(
    audit_admin, lag_audit_dsn, tmp_path
) -> None:
    fake = tmp_path.joinpath(*FAKE_ZONE.split("/"))
    fake.parent.mkdir(parents=True)
    fake.write_bytes(_tzif(FAKE_ZONE_SOURCE))
    # One row in the period: an empty scan never evaluates the zone.
    _seed(lag_audit_dsn, [_outcome("1-0", _seoul(1, 9, 10), "k1", "dan", "success", 1)])
    params = {"since": _seoul(1, 9).isoformat(), "until": _seoul(1, 12).isoformat(),
              "bucket": "hour", "tz": FAKE_ZONE}

    original = zoneinfo.TZPATH
    zoneinfo.reset_tzpath(to=[str(tmp_path), *original])
    _known_time_zones.cache_clear()
    try:
        # Python's check lets it through, so a refusal can only come from PostgreSQL.
        assert resolve_time_zone(FAKE_ZONE).key == FAKE_ZONE
        responses = {
            path: audit_admin.get(path, params=params)
            for path in ("/api/usage/timeseries", "/api/audit/histogram")
        }
        # The 6h SQL carries no zone -- date_bin's origin is computed here -- so PostgreSQL
        # never reads it, and the read is served from this host's tz database alone.
        six_hours = audit_admin.get("/api/audit/histogram", params={**params, "bucket": "6h"})
    finally:
        zoneinfo.reset_tzpath(to=original)
        _known_time_zones.cache_clear()
        ZoneInfo.clear_cache(only_keys=[FAKE_ZONE])

    # Restored: later tests see this host's tz database again.
    with pytest.raises(ValueError, match="unknown time zone"):
        resolve_time_zone(FAKE_ZONE)
    for path, response in responses.items():
        assert (response.status_code, response.json()) == (
            400, {"error": "invalid_timezone"}
        ), path
    assert six_hours.status_code == 200, six_hours.text
    assert six_hours.json()["points"] == [{"start": "2026-10-01T06:00:00+09:00", "count": 1}]


# --- the statement timeout: local to each read's transaction --------------------------------


async def _statement_timeouts(dsn: str) -> tuple[str, str, str]:
    """statement_timeout inside a read, after that read's transaction commits on the same
    connection, and on a fresh plain connection of the same role."""

    async def show(connection: psycopg.AsyncConnection[Any]) -> str:
        row = await (await connection.execute("show statement_timeout")).fetchone()
        assert row is not None
        return row["statement_timeout"]

    async with AuditReader(dsn).read_only_connection() as connection:
        inside = await show(connection)
        # Nothing was written; a commit is the ending after which a session-level value
        # would still be set (after a rollback even that one is gone).
        await connection.commit()
        after_commit = await show(connection)
    async with await psycopg.AsyncConnection.connect(dsn, row_factory=dict_row) as fresh:
        default = await show(fresh)
    return inside, after_commit, default


def test_a_reads_statement_timeout_ends_with_its_transaction_even_a_committed_one(
    lag_audit_dsn,
) -> None:
    inside, after_commit, default = asyncio.run(_statement_timeouts(lag_audit_dsn))

    assert inside == f"{PG_STATEMENT_TIMEOUT_SECONDS}s"
    assert default != inside
    assert after_commit == default


@contextmanager
def _usage_events_locked(dsn: str) -> Iterator[None]:
    """lag_audit.usage_events held under ACCESS EXCLUSIVE by another session: every read of
    it waits, as it would behind a long write, until the block ends."""
    with psycopg.connect(dsn) as connection:
        connection.execute("lock table lag_audit.usage_events in access exclusive mode")
        try:
            yield
        finally:
            connection.rollback()


def test_a_read_cancelled_by_its_statement_timeout_is_a_504_not_a_database_outage(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    chart = _period(bucket="hour", tz="UTC")

    with _usage_events_locked(lag_audit_dsn):
        started = time.monotonic()
        response = audit_admin.get("/api/usage/timeseries", params=chart)
        waited = time.monotonic() - started

    # PostgreSQL cancelled it (QueryCanceled, an OperationalError), after the timeout.
    assert (response.status_code, response.json()) == (504, {"error": "audit_query_timeout"})
    assert waited >= PG_STATEMENT_TIMEOUT_SECONDS
    # The lock gone, the same read is served: nothing was left broken.
    assert audit_admin.get("/api/usage/timeseries", params=chart).status_code == 200


def _reads_waiting_on_a_lock(dsn: str) -> int:
    with psycopg.connect(dsn) as connection:
        row = connection.execute(
            "select count(*) from pg_stat_activity where datname = current_database() "
            "and wait_event_type = 'Lock' and pid <> pg_backend_pid()"
        ).fetchone()
    assert row is not None
    return row[0]


def test_a_chart_read_past_the_cap_waits_briefly_then_is_a_503_and_the_cap_is_shared(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    chart = _period(bucket="hour", tz="UTC")
    paths = ("/api/usage/timeseries", "/api/audit/histogram")

    with ThreadPoolExecutor(max_workers=CHART_READS_MAX) as pool:
        with _usage_events_locked(lag_audit_dsn):
            # Every slot taken by a read of either kind, each held inside PostgreSQL behind
            # the lock -- well before its statement timeout would end it.
            held = [
                pool.submit(audit_admin.get, paths[n % 2], params=chart)
                for n in range(CHART_READS_MAX)
            ]
            deadline = time.monotonic() + PG_STATEMENT_TIMEOUT_SECONDS / 2
            while _reads_waiting_on_a_lock(lag_audit_dsn) < CHART_READS_MAX:
                assert time.monotonic() < deadline, "the reads never reached PostgreSQL"
                time.sleep(0.05)

            refused = []
            for path in paths:
                started = time.monotonic()
                response = audit_admin.get(path, params=chart)
                refused.append((path, response, time.monotonic() - started))
            # None of the refused reads got as far as PostgreSQL.
            assert _reads_waiting_on_a_lock(lag_audit_dsn) == CHART_READS_MAX
        served = [future.result() for future in held]

    for path, response, waited in refused:
        assert (response.status_code, response.json()) == (
            503, {"error": "audit_reads_busy"}
        ), path
        assert waited >= CHART_READ_WAIT_SECONDS, path
    assert [response.status_code for response in served] == [200] * CHART_READS_MAX
    # The slots came back with the reads that held them.
    for path in paths:
        assert audit_admin.get(path, params=chart).status_code == 200, path


# --- CSV exports and the keys' last use (#95) -----------------------------------------------

AUDIT_EXPORT = "/api/audit/export"
SUMMARY_EXPORT = "/api/usage/summary/export"
UTF8_BOM_BYTES = b"\xef\xbb\xbf"
# Events sharing one occurred_at: every page and chunk boundary then falls inside a tie.
TIE = 7
# The characters a spreadsheet starts a formula with (OWASP "CSV Injection"), by hand.
FORMULA_STARTS = ["=", "+", "-", "@", "\t", "\r"]
_EVENT_INSERT_COLUMNS = (
    "stream_entry_id", "event_kind", "phase", "occurred_at", "route", "kid", "owner", "team",
    "project", "model", "result", "http_status", "provider_usage", "action", "actor",
    "status_after", "label",
)


def _seed_events(dsn: str, rows: list[dict[str, Any]]) -> None:
    """Like _seed, for many rows, every promoted column the exports write, and `raw`."""
    values = []
    for row in rows:
        full = {name: None for name in _EVENT_INSERT_COLUMNS} | row
        for name in ("actor", "provider_usage"):
            if full[name] is not None:
                full[name] = Jsonb(full[name])
        full["raw"] = Jsonb(row.get("raw", {}))
        values.append(full)
    columns = ", ".join(_EVENT_INSERT_COLUMNS)
    placeholders = ", ".join(f"%({name})s" for name in _EVENT_INSERT_COLUMNS)
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("truncate lag_audit.usage_events")
        with connection.cursor() as cursor:
            cursor.executemany(
                f"insert into lag_audit.usage_events ({columns}, raw) "
                f"values ({placeholders}, %(raw)s)",
                values,
            )


def _csv_rows(response: Any) -> list[list[str]]:
    """A CSV export's lines, after checking it is one: its type and its byte-order mark."""
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.content.startswith(UTF8_BOM_BYTES)
    text = response.content.decode("utf-8").removeprefix("\ufeff")
    return list(csv.reader(io.StringIO(text, newline="")))


def _as_cell(value: Any) -> str:
    """What a CSV cell holds for a value the JSON API returned: nothing for null, compact JSON
    for an object (a jsonb column), the digits of a number, text as it is."""
    if value is None:
        return ""
    if isinstance(value, dict | list):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def _paged_to_the_end(client: Any, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Every event /api/audit returns for `params`, paged at its largest page with cursors."""
    events: list[dict[str, Any]] = []
    cursor = None
    while True:
        page = client.get(
            "/api/audit",
            params={**params, "limit": 200, **({"cursor": cursor} if cursor else {})},
        )
        assert page.status_code == 200, page.text
        events.extend(page.json()["events"])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            return events


def _export_event(n: int) -> dict[str, Any]:
    """One of a varied run of events: three kinds, Korean, JSON, empty columns, fields only `raw`
    has, and labels that need quoting -- none starting a formula."""
    kind = ("proxy_usage", "admin_lifecycle", "model_lifecycle")[n % 3]
    proxy = kind == "proxy_usage"
    raw = {
        "proxy_usage": {"provider": "azure"},
        "admin_lifecycle": {},
        "model_lifecycle": {"changes": json.dumps({"max_output_tokens": [n, None]})},
    }[kind]
    return {
        # Text order is not number order ("10-0" sorts before "9-0"), inside a tie too.
        "stream_entry_id": f"{n}-{n % 2}",
        "event_kind": kind,
        "phase": "outcome" if proxy else None,
        "occurred_at": _at(60) + timedelta(seconds=n // TIE),
        "route": "/v1/chat/completions" if proxy else "/api/keys",
        "kid": f"k{n % 11}",
        "owner": ("김민지", "dan", None)[n % 3],
        "team": "core",
        "project": "wmah-be" if n % 5 == 0 else None,
        "model": "gpt-test" if proxy else None,
        "result": ("success", "provider_error")[n % 2] if proxy else None,
        "http_status": (200, 502)[n % 2] if proxy else None,
        "provider_usage": {"total_tokens": n, "prompt_tokens": n // 2} if proxy else None,
        "action": None if proxy else "issue",
        "actor": None if proxy else {"kind": "admin_ui", "id": "alice"},
        "status_after": None if proxy else "active",
        "label": f'라벨 {n}, "quoted"\nsecond line' if n % 4 == 0 else None,
        "raw": raw,
    }


@pytest.mark.parametrize("filters", [{}, {"event_kind": "proxy_usage"}])
def test_an_audit_export_holds_every_row_the_search_pages_through_in_its_order(
    audit_admin, lag_audit_dsn, filters: dict[str, str]
) -> None:
    # A third of the events are proxy outcomes: the filtered export spans chunks too.
    count = 3 * EXPORT_CHUNK_ROWS + EXPORT_CHUNK_ROWS // 2
    _seed_events(lag_audit_dsn, [_export_event(n) for n in range(count)])
    params = _period(**filters)

    events = _paged_to_the_end(audit_admin, params)
    lines = _csv_rows(audit_admin.get(AUDIT_EXPORT, params=params))

    # More than one chunk, and the unfiltered run ties across the chunk boundary itself.
    assert len(events) > EXPORT_CHUNK_ROWS
    if not filters:
        boundary = events[EXPORT_CHUNK_ROWS - 1 : EXPORT_CHUNK_ROWS + 1]
        assert boundary[0]["occurred_at"] == boundary[1]["occurred_at"]
    columns = list(events[0])
    assert lines[0] == columns
    assert lines[1:] == [[_as_cell(event[name]) for name in columns] for event in events]


def _as_the_sink_copies(entry_id: str, event: UsageEvent) -> dict[str, Any]:
    """The row wmah-data's sink makes of a stream entry: its columns where it has them, and in
    `raw` every field as the text the stream holds."""
    fields = event.to_redis_fields()
    row: dict[str, Any] = {
        name: value for name, value in fields.items() if name in _EVENT_INSERT_COLUMNS and value
    }
    if "actor" in row:
        row["actor"] = json.loads(row["actor"])
    return {**row, "stream_entry_id": entry_id, "raw": fields}


def test_the_search_and_the_export_end_with_the_provider_and_the_changes_of_an_event(
    audit_admin, lag_audit_dsn
) -> None:
    changes = {"prices": [[{"input_per_1m": "1.00"}], [{"input_per_1m": "2.00"}]]}
    call = {"route": "/v1/responses", "phase": UsageEventPhase.OUTCOME, "model": "demo-small"}
    _seed_events(
        lag_audit_dsn,
        [
            _as_the_sink_copies(
                "3-0",
                UsageEvent(**call, correlation_id="c3", occurred_at=_at(1).isoformat(),
                           provider="azure"),
            ),
            _as_the_sink_copies(
                "2-0", UsageEvent(**call, correlation_id="c2", occurred_at=_at(2).isoformat())
            ),
            _as_the_sink_copies(
                "1-0",
                UsageEvent(
                    event_kind=UsageEventKind.MODEL_LIFECYCLE,
                    correlation_id="c1",
                    occurred_at=_at(3).isoformat(),
                    route="/api/models/edit",
                    actor=ALICE,
                    action="update",
                    model="demo-small",
                    changes=changes,
                ),
            ),
        ],
    )

    events = audit_admin.get("/api/audit", params=_period()).json()["events"]
    header, *lines = _csv_rows(audit_admin.get(AUDIT_EXPORT, params=_period()))

    assert [(event["provider"], event["changes"]) for event in events] == [
        ("azure", None), (None, None), (None, changes)
    ]
    model_event = events[-1]
    assert (model_event["actor"], model_event["action"]) == (ALICE, "update")
    assert (model_event["route"], model_event["model"]) == ("/api/models/edit", "demo-small")
    assert header[-2:] == ["provider", "changes"]
    assert [line[-2:] for line in lines] == [["azure", ""], ["", ""], ["", _as_cell(changes)]]


def test_a_usage_summary_export_holds_every_group_past_the_summarys_cap(
    audit_admin, lag_audit_dsn
) -> None:
    kids = SUMMARY_MAX_ROWS + 50
    rows, expected = [], {}
    for i in range(kids):
        outcomes = i % 4 + 1
        kid = f"kid-{i:03d}"
        for j in range(outcomes):
            rows.append(
                _outcome(f"{i}-{j}", _at(30), kid, f"owner-{i % 7}",
                         "success" if j % 3 == 0 else "provider_error", i + j)
            )
        successes = len([j for j in range(outcomes) if j % 3 == 0])
        tokens = sum(i + j for j in range(outcomes))
        expected[kid] = [str(outcomes), str(successes), str(tokens)]
    _seed(lag_audit_dsn, rows)

    lines = _csv_rows(audit_admin.get(SUMMARY_EXPORT, params=_period(by="kid")))
    capped = audit_admin.get("/api/usage/summary", params=_period(by="kid")).json()["rows"]

    assert lines[0] == ["key", "requests", "successes", "total_tokens"]
    assert len(lines) - 1 == kids > SUMMARY_MAX_ROWS == len(capped)
    assert {line[0]: line[1:] for line in lines[1:]} == expected
    # The summary's own rows are the export's first ones, in its order.
    assert lines[1 : SUMMARY_MAX_ROWS + 1] == [
        [_as_cell(row[name]) for name in lines[0]] for row in capped
    ]
    # Per owner, every group fits under the cap: the export is the summary.
    by_owner = audit_admin.get("/api/usage/summary", params=_period(by="owner")).json()["rows"]
    assert _csv_rows(audit_admin.get(SUMMARY_EXPORT, params=_period(by="owner")))[1:] == [
        [_as_cell(row[name]) for name in lines[0]] for row in by_owner
    ]


def test_a_cell_that_would_start_a_formula_is_neutralized_and_quoting_round_trips(
    audit_admin, lag_audit_dsn
) -> None:
    typed = {f"f{index}": f"{start}HYPERLINK(\"x\")" for index, start in enumerate(FORMULA_STARTS)}
    safe = {"plain": "plain", "space": " =after a space", "apostrophe": "'quoted",
            "quoting": 'a,b "c"\r\nd'}
    rows = [
        {**_outcome(name, _at(10), f"kid-{name}", value, "success", 1),
         "label": value, "project": value}
        for name, value in {**typed, **safe}.items()
    ]
    _seed_events(
        lag_audit_dsn,
        [{**{k: v for k, v in row.items() if k != "id"}, "stream_entry_id": row["id"]}
         for row in rows],
    )

    lines = _csv_rows(audit_admin.get(AUDIT_EXPORT, params=_period()))
    header, body = lines[0], lines[1:]
    by_id = {line[header.index("stream_entry_id")]: dict(zip(header, line, strict=True))
             for line in body}
    owners = {line[0]: line for line in _csv_rows(
        audit_admin.get(SUMMARY_EXPORT, params=_period(by="owner"))
    )[1:]}

    for name, value in typed.items():
        for column in ("owner", "label", "project"):
            assert by_id[name][column] == f"'{value}", (name, column)
        assert f"'{value}" in owners, name
    for name, value in safe.items():
        for column in ("owner", "label", "project"):
            assert by_id[name][column] == value, (name, column)
        assert value in owners, name


def test_the_exports_need_a_session_and_answer_a_csv_attachment_named_for_the_period(
    make_admin_client, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [_outcome("1-0", _seoul(1, 12), "k1", "dan", "success", 3)])
    client, _settings = make_admin_client(database_url=lag_audit_dsn)
    period = {"since": "2026-10-01T09:00:00+09:00", "until": "2026-10-02T00:00:00Z"}

    for path in (AUDIT_EXPORT, SUMMARY_EXPORT):
        refused = client.get(path, params=period)
        assert (refused.status_code, refused.json()) == (401, {"error": "unauthenticated"})

    sign_in(client)
    audit = client.get(AUDIT_EXPORT, params=period)
    by_kid = client.get(SUMMARY_EXPORT, params=period)
    by_owner = client.get(SUMMARY_EXPORT, params={**period, "by": "owner"})

    names = {
        "lag-audit_20261001T000000Z_20261002T000000Z.csv": audit,
        "lag-usage-by-kid_20261001T000000Z_20261002T000000Z.csv": by_kid,
        "lag-usage-by-owner_20261001T000000Z_20261002T000000Z.csv": by_owner,
    }
    for name, response in names.items():
        assert response.headers["content-disposition"] == f'attachment; filename="{name}"'
        assert response.headers["cache-control"] == "no-store"
    # The header is the API's own field names, in its order.
    (event,) = client.get("/api/audit", params=period).json()["events"]
    (row,) = client.get("/api/usage/summary", params=period).json()["rows"]
    assert _csv_rows(audit)[0] == list(event)
    assert _csv_rows(by_kid) == [list(row), ["k1", "1", "1", "3"]]
    assert _csv_rows(by_owner) == [list(row), ["dan", "1", "1", "3"]]


def test_the_exports_refuse_what_the_reads_they_export_refuse_and_have_no_page(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [_outcome(f"{n}-0", _at(10 + n), "k1", "dan", "success", 1)
                          for n in range(3)])
    naive = {"since": "2026-10-01T00:00:00", "until": "2026-10-02T00:00:00"}
    empty = {"since": _at(10).isoformat(), "until": _at(10).isoformat()}

    for read, export in (("/api/audit", AUDIT_EXPORT), ("/api/usage/summary", SUMMARY_EXPORT)):
        for params in ({"since": _at(60).isoformat()}, naive, empty):
            expected = audit_admin.get(read, params=params)
            got = audit_admin.get(export, params=params)
            assert expected.status_code in (400, 422), (read, params)
            assert (got.status_code, got.json()["error"]) == (
                expected.status_code, expected.json()["error"]
            ), (export, params)
    for params in (_period(kid="a\x00b"), _period(kid="k" * 201), _period(actor_kind="")):
        expected = audit_admin.get("/api/audit", params=params)
        got = audit_admin.get(AUDIT_EXPORT, params=params)
        assert expected.status_code in (400, 422), params
        assert (got.status_code, got.json()["error"]) == (
            expected.status_code, expected.json()["error"]
        ), params
    assert audit_admin.get(SUMMARY_EXPORT, params=_period(by="team")).status_code == 422
    # The search's page parameters mean nothing to an export: every row, whatever they say.
    paged = audit_admin.get(AUDIT_EXPORT, params=_period(limit=1, cursor="not-a-cursor"))
    assert len(_csv_rows(paged)) == 1 + 3
    # A day of year 1 east of UTC has no UTC instant to name the file by.
    first_day = {"since": "0001-01-01T00:00:00+09:00", "until": "0001-01-02T00:00:00+09:00"}
    for export in (AUDIT_EXPORT, SUMMARY_EXPORT):
        response = audit_admin.get(export, params=first_day)
        assert (response.status_code, response.json()) == (
            400, {"error": "period_out_of_range"}
        ), export


def test_with_the_audit_database_unreachable_an_export_is_a_503_json_answer(
    make_admin_client,
) -> None:
    client, _settings = make_admin_client(
        database_url="postgresql://wm_user:unused@127.0.0.1:1/wm_db"
    )
    sign_in(client)

    for path in (AUDIT_EXPORT, SUMMARY_EXPORT):
        response = client.get(path, params=_period())
        assert (response.status_code, response.json()) == (
            503, {"error": "audit_database_unavailable"}
        ), path
        assert response.headers["content-type"] == "application/json", path


DSN_PASSWORD_SENTINEL = "dsn-password-sentinel-not-to-be-logged"


def test_with_the_audit_database_unreachable_the_key_list_answers_without_last_use(
    make_admin_client, caplog
) -> None:
    client, _settings = make_admin_client(
        database_url=f"postgresql://wm_user:{DSN_PASSWORD_SENTINEL}@127.0.0.1:1/wm_db"
    )
    token = sign_in(client)

    with caplog.at_level(logging.DEBUG):
        # No key: no kid to ask about, so nothing is read and nothing is missing.
        empty = client.get("/api/keys")
        issued = client.post("/api/keys", json={"owner": "dan", "team": "a"}, headers=csrf(token))
        listed = client.get("/api/keys")

    assert (empty.status_code, empty.json()) == (200, {"keys": [], "last_used_available": True})
    assert issued.status_code == 201, issued.text
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["last_used_available"] is False
    assert [(key["kid"], key["last_used_at"]) for key in body["keys"]] == [
        (issued.json()["kid"], None)
    ]
    (warning,) = [r for r in caplog.records if r.getMessage() == "lag_admin_last_used_unavailable"]
    assert warning.levelno == logging.WARNING
    assert warning.lag_error_class == "OperationalError"
    # Log extras are never redacted (logging.py): the DSN, password and all, is in none.
    app = [record for record in caplog.records if record.name.startswith("llm_auth_gateway")]
    assert app
    assert DSN_PASSWORD_SENTINEL not in " ".join(str(record.__dict__) for record in app)


def _last_outcome_that_counts(dsn: str, kid: str) -> datetime | None:
    """The definition, in SQL of its own: the latest proxy outcome of the kid that is not a
    refused claim."""
    with psycopg.connect(dsn) as connection:
        row = connection.execute(
            "select max(occurred_at) from lag_audit.usage_events where kid = %s "
            "and event_kind = 'proxy_usage' and phase = 'outcome' "
            "and result is distinct from 'auth_failure'",
            (kid,),
        ).fetchone()
    assert row is not None
    return row[0]


def test_a_keys_last_use_is_its_latest_proxy_outcome_that_is_not_a_refused_claim(
    make_admin_client, lag_audit_dsn
) -> None:
    client, _settings = make_admin_client(database_url=lag_audit_dsn)
    token = sign_in(client)

    def issue(owner: str) -> str:
        response = client.post("/api/keys", json={"owner": owner, "team": "a"}, headers=csrf(token))
        assert response.status_code == 201, response.text
        return response.json()["kid"]

    used, claimed, unused = issue("used-owner"), issue("claimed-owner"), issue("unused-owner")

    def event(id_: str, kid: str, minutes: int, **fields: Any) -> dict[str, Any]:
        return {"id": id_, "kid": kid, "occurred_at": _at(minutes), **fields}

    proxy = {"event_kind": "proxy_usage"}
    _seed(
        lag_audit_dsn,
        [
            event("1-0", used, 50, **proxy, phase="outcome", result="success"),
            event("2-0", used, 30, **proxy, phase="outcome", result="provider_error"),
            # Newer, and none of them use: a refused claim, an attempt, a lifecycle event.
            event("3-0", used, 10, **proxy, phase="outcome", result="auth_failure"),
            event("4-0", used, 8, **proxy, phase="attempt"),
            event("5-0", used, 5, event_kind="admin_lifecycle", action="revoke", actor=ALICE),
            # A kid anyone could have claimed, never once served.
            event("6-0", claimed, 20, **proxy, phase="outcome", result="auth_failure"),
            event("7-0", claimed, 19, **proxy, phase="attempt"),
            event("8-0", claimed, 60, event_kind="admin_lifecycle", action="issue", actor=ALICE),
            # Used long before any period a screen would ask for: last use has no period.
            event("9-0", "not-in-redis", 1, **proxy, phase="outcome", result="success"),
        ],
    )

    listed = client.get("/api/keys")
    filtered = client.get("/api/keys", params={"owner": "used-owner"})

    assert listed.status_code == filtered.status_code == 200, (listed.text, filtered.text)
    assert listed.json()["last_used_available"] is True
    last = {key["kid"]: key["last_used_at"] for key in listed.json()["keys"]}
    assert set(last) == {used, claimed, unused}
    expected = _last_outcome_that_counts(lag_audit_dsn, used)
    assert expected == _at(30)
    assert last[used] is not None and datetime.fromisoformat(last[used]) == expected
    assert _last_outcome_that_counts(lag_audit_dsn, claimed) is None
    assert last[claimed] is None
    assert last[unused] is None
    assert [(key["kid"], key["last_used_at"]) for key in filtered.json()["keys"]] == [
        (used, last[used])
    ]


def test_the_key_list_waits_for_last_use_at_most_its_bound_then_answers_without_it(
    make_admin_client, lag_audit_dsn, caplog
) -> None:
    _seed(lag_audit_dsn, [])
    client, _settings = make_admin_client(database_url=lag_audit_dsn)
    token = sign_in(client)
    issued = client.post("/api/keys", json={"owner": "dan", "team": "a"}, headers=csrf(token))
    assert issued.status_code == 201, issued.text

    with _usage_events_locked(lag_audit_dsn), caplog.at_level(logging.WARNING):
        started = time.monotonic()
        listed = client.get("/api/keys")
        waited = time.monotonic() - started
        # The read was cancelled on the server too, not left queued behind the lock.
        left_waiting = _reads_waiting_on_a_lock(lag_audit_dsn)

    assert listed.status_code == 200, listed.text
    assert listed.json()["last_used_available"] is False
    assert [key["last_used_at"] for key in listed.json()["keys"]] == [None]
    # Its own bound, not PostgreSQL's statement timeout, ended the wait.
    assert LAST_USED_WAIT_SECONDS <= waited < PG_STATEMENT_TIMEOUT_SECONDS
    assert left_waiting == 0
    (warning,) = [r for r in caplog.records if r.getMessage() == "lag_admin_last_used_unavailable"]
    assert warning.lag_error_class == "TimeoutError"
    # The lock gone, the times are back.
    assert client.get("/api/keys").json()["last_used_available"] is True


def test_an_export_past_the_cap_waits_briefly_then_is_a_503_and_takes_no_chart_slot(
    audit_admin, lag_audit_dsn
) -> None:
    _seed(lag_audit_dsn, [])
    exports = (AUDIT_EXPORT, SUMMARY_EXPORT)
    chart = ("/api/usage/timeseries", _period(bucket="hour", tz="UTC"))

    with ThreadPoolExecutor(max_workers=CSV_EXPORTS_MAX + 1) as pool:
        with _usage_events_locked(lag_audit_dsn):
            # Every export slot taken, each export held inside PostgreSQL behind the lock.
            held = [
                pool.submit(audit_admin.get, exports[n % 2], params=_period())
                for n in range(CSV_EXPORTS_MAX)
            ]
            deadline = time.monotonic() + PG_STATEMENT_TIMEOUT_SECONDS / 2
            while _reads_waiting_on_a_lock(lag_audit_dsn) < CSV_EXPORTS_MAX:
                assert time.monotonic() < deadline, "the exports never reached PostgreSQL"
                time.sleep(0.05)

            refused = []
            for path in exports:
                started = time.monotonic()
                response = audit_admin.get(path, params=_period())
                refused.append((path, response, time.monotonic() - started))
            # None of the refused exports got as far as PostgreSQL.
            assert _reads_waiting_on_a_lock(lag_audit_dsn) == CSV_EXPORTS_MAX
            # A chart read is not held back by them: it passes its own cap and reaches it.
            charted = pool.submit(audit_admin.get, chart[0], params=chart[1])
            while _reads_waiting_on_a_lock(lag_audit_dsn) < CSV_EXPORTS_MAX + 1:
                assert time.monotonic() < deadline, "the chart read never reached PostgreSQL"
                time.sleep(0.05)
        served = [future.result() for future in held]

    for path, response, waited in refused:
        assert (response.status_code, response.json()) == (
            503, {"error": "audit_reads_busy"}
        ), path
        assert waited >= CSV_EXPORT_WAIT_SECONDS, path
    assert [response.status_code for response in served] == [200] * CSV_EXPORTS_MAX
    assert charted.result().status_code == 200
    # The slots came back with the exports that held them.
    for path in exports:
        assert audit_admin.get(path, params=_period()).status_code == 200, path


class _LockAfterTheFirstPiece:
    """An ASGI wrapper: once an audit export's first piece has gone out, another session takes
    ACCESS EXCLUSIVE on the table, so the export's next chunk waits until PostgreSQL cancels
    it -- a database failure after the response has started."""

    def __init__(self, app: Any, dsn: str) -> None:
        self.app = app
        self.dsn = dsn
        self.lock: psycopg.Connection[Any] | None = None
        self.sent: list[dict[str, Any]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != AUDIT_EXPORT:
            await self.app(scope, receive, send)
            return

        async def watched(message: dict[str, Any]) -> None:
            self.sent.append(message)
            await send(message)
            if message["type"] == "http.response.body" and self.lock is None:
                self.lock = psycopg.connect(self.dsn)
                self.lock.execute("lock table lag_audit.usage_events in access exclusive mode")

        await self.app(scope, receive, watched)

    def release(self) -> None:
        if self.lock is not None and not self.lock.closed:
            self.lock.rollback()
            self.lock.close()


def test_a_database_failure_after_an_export_has_started_cuts_its_response_short(
    make_admin_client, lag_audit_dsn, caplog
) -> None:
    _seed_events(lag_audit_dsn, [_export_event(n) for n in range(EXPORT_CHUNK_ROWS + 1)])
    wrappers: list[_LockAfterTheFirstPiece] = []

    def wrap(app: Any) -> _LockAfterTheFirstPiece:
        wrappers.append(_LockAfterTheFirstPiece(app, lag_audit_dsn))
        return wrappers[-1]

    client, _settings = make_admin_client(database_url=lag_audit_dsn, app_wrapper=wrap)
    sign_in(client)
    (wrapper,) = wrappers
    try:
        with caplog.at_level(logging.WARNING), pytest.raises(ExportEndedEarly):
            client.get(AUDIT_EXPORT, params=_period())
    finally:
        wrapper.release()

    start, *bodies = wrapper.sent
    assert (start["type"], start["status"]) == ("http.response.start", 200)
    # One piece -- the mark, the header and the first chunk -- and never the end of the body.
    assert [message.get("more_body") for message in bodies] == [True]
    first = bodies[0]["body"].decode("utf-8").removeprefix("\ufeff")
    assert len(list(csv.reader(io.StringIO(first, newline="")))) == 1 + EXPORT_CHUNK_ROWS
    (warning,) = [r for r in caplog.records if r.getMessage() == "lag_admin_export_ended_early"]
    assert (warning.lag_route, warning.lag_error_class) == (AUDIT_EXPORT, "QueryCanceled")
    # Its export slot came back with it.
    assert len(_csv_rows(client.get(AUDIT_EXPORT, params=_period()))) == 2 + EXPORT_CHUNK_ROWS


def test_an_export_holds_its_slot_until_its_last_chunk_not_just_its_first(
    make_admin_client, lag_audit_dsn
) -> None:
    _seed_events(lag_audit_dsn, [_export_event(n) for n in range(EXPORT_CHUNK_ROWS + 1)])
    wrappers: list[_LockAfterTheFirstPiece] = []

    def wrap(app: Any) -> _LockAfterTheFirstPiece:
        wrappers.append(_LockAfterTheFirstPiece(app, lag_audit_dsn))
        return wrappers[-1]

    client, _settings = make_admin_client(database_url=lag_audit_dsn, app_wrapper=wrap)
    sign_in(client)
    (wrapper,) = wrappers
    assert CSV_EXPORTS_MAX == 2, "the steps below fill exactly two slots"
    deadline = time.monotonic() + PG_STATEMENT_TIMEOUT_SECONDS / 2

    def waiting(count: int, what: str) -> None:
        while _reads_waiting_on_a_lock(lag_audit_dsn) < count:
            assert time.monotonic() < deadline, what
            time.sleep(0.05)

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            # The first export sends its first piece; its second chunk then waits behind the
            # lock that piece set off -- still inside its export.
            first = pool.submit(client.get, AUDIT_EXPORT, params=_period())
            waiting(1, "the first export's second chunk never reached PostgreSQL")
            # The second export takes the other slot and waits on its first chunk.
            second = pool.submit(client.get, SUMMARY_EXPORT, params=_period())
            waiting(2, "the second export never reached PostgreSQL")
            # So a third has no slot: the first export still holds one, mid-file.
            third = client.get(AUDIT_EXPORT, params=_period())
            assert (third.status_code, third.json()) == (503, {"error": "audit_reads_busy"})
            assert _reads_waiting_on_a_lock(lag_audit_dsn) == 2
        finally:
            wrapper.release()
        exported = first.result()
        assert second.result().status_code == 200

    # Released in time, the first export ends whole: every row, after its header.
    assert len(_csv_rows(exported)) == 1 + EXPORT_CHUNK_ROWS + 1


# --- an audit database the app reaches but cannot use (#95) ---------------------------------
#
# Unreachable is one way the audit database fails the app. Two more answer at once: the app's
# role may not read lag_audit (42501), or the table is not there (42P01). Both are deployment
# faults, as an outage is, so the key list goes out without last use and every audit read is a
# 503. An error in the app's own SQL is neither, and is still raised.

AUDIT_READS = (
    ("/api/audit", {}),
    (AUDIT_EXPORT, {}),
    ("/api/audit/histogram", {"bucket": "hour", "tz": "UTC"}),
    ("/api/usage/summary", {}),
    (SUMMARY_EXPORT, {}),
    ("/api/usage/timeseries", {"bucket": "hour", "tz": "UTC"}),
)
RESTRICTED_ROLE = "lag_audit_restricted"
RESTRICTED_PASSWORD = "lag_audit_restricted_local_pw"  # throwaway container only
OTHER_DATABASE = "wm_db_other"
SCHEMA_USAGE = "usage on schema lag_audit"
TABLE_SELECT = "select on lag_audit.usage_events"


def _superuser(dsn: str) -> str:
    """`dsn` as the container's superuser, on the same database."""
    return make_conninfo(dsn, user="postgres", password=SUPERUSER_PASSWORD)


@contextmanager
def _restricted_role(dsn: str, *privileges: str) -> Iterator[str]:
    """A DSN for a login role granted only `privileges` on `dsn`'s database -- none, unless some
    are named. The role and its grants are dropped when the block ends, a failed grant
    included, so the next test can create it again."""
    root = _superuser(dsn)
    with psycopg.connect(root, autocommit=True) as connection:
        connection.execute(f"create role {RESTRICTED_ROLE} login password '{RESTRICTED_PASSWORD}'")
    try:
        with psycopg.connect(root, autocommit=True) as connection:
            for privilege in privileges:
                connection.execute(f"grant {privilege} to {RESTRICTED_ROLE}")
        yield make_conninfo(dsn, user=RESTRICTED_ROLE, password=RESTRICTED_PASSWORD)
    finally:
        with psycopg.connect(root, autocommit=True) as connection:
            connection.execute(f"drop owned by {RESTRICTED_ROLE}")
            connection.execute(f"drop role {RESTRICTED_ROLE}")


@contextmanager
def _other_database(dsn: str, setup: str | None = None) -> Iterator[str]:
    """A DSN for the app's own role on a new database it owns, one wmah-data's V003 never ran
    on: `setup`, run as that role, is all it holds. Dropped when the block ends."""
    root = _superuser(dsn)
    owner = conninfo_to_dict(dsn)["user"]
    with psycopg.connect(root, autocommit=True) as connection:
        connection.execute(f"create database {OTHER_DATABASE} owner {owner}")
    try:
        other = make_conninfo(dsn, dbname=OTHER_DATABASE)
        if setup is not None:
            with psycopg.connect(other, autocommit=True) as connection:
                connection.execute(setup)
        yield other
    finally:
        with psycopg.connect(root, autocommit=True) as connection:
            connection.execute(f"drop database {OTHER_DATABASE} with (force)")


def _sqlstate_of_a_read(dsn: str) -> str | None:
    """What PostgreSQL itself answers `dsn` reading the table: the premise, apart from the app."""
    try:
        with psycopg.connect(dsn) as connection:
            connection.execute("select 1 from lag_audit.usage_events limit 1")
    except psycopg.Error as exc:
        return exc.sqlstate
    return None


def _assert_answered_as_unusable(
    make_admin_client: Any, dsn: str, caplog: Any, error_class: str, password: str
) -> None:
    """The key list without last use, and every audit read a 503, each logged with
    `error_class` alone -- the DSN's password in no record."""
    client, _settings = make_admin_client(database_url=dsn)
    token = sign_in(client)
    issued = client.post("/api/keys", json={"owner": "dan", "team": "a"}, headers=csrf(token))
    assert issued.status_code == 201, issued.text

    with caplog.at_level(logging.WARNING):
        listed = client.get("/api/keys")
        reads = {path: client.get(path, params=_period(**params)) for path, params in AUDIT_READS}

    assert listed.status_code == 200, listed.text
    assert listed.json()["last_used_available"] is False
    assert [(key["kid"], key["last_used_at"]) for key in listed.json()["keys"]] == [
        (issued.json()["kid"], None)
    ]
    (warning,) = [r for r in caplog.records if r.getMessage() == "lag_admin_last_used_unavailable"]
    assert warning.lag_error_class == error_class
    for path, response in reads.items():
        assert (response.status_code, response.json()) == (
            503, {"error": "audit_database_unavailable"}
        ), path
    assert [
        record.lag_error_class
        for record in caplog.records
        if record.getMessage() == "lag_admin_audit_database_unavailable"
    ] == [error_class] * len(AUDIT_READS)
    app = [record for record in caplog.records if record.name.startswith("llm_auth_gateway")]
    assert password not in " ".join(str(record.__dict__) for record in app)


@pytest.mark.parametrize(
    "privileges", [(), (SCHEMA_USAGE,)], ids=["no_usage_on_the_schema", "no_select_on_the_table"]
)
def test_an_audit_table_the_apps_role_may_not_read_is_unusable_not_a_500(
    make_admin_client, lag_audit_dsn, caplog, privileges
) -> None:
    with _restricted_role(lag_audit_dsn, *privileges) as dsn:
        assert _sqlstate_of_a_read(dsn) == "42501"
        _assert_answered_as_unusable(
            make_admin_client, dsn, caplog, "InsufficientPrivilege", RESTRICTED_PASSWORD
        )


@pytest.mark.parametrize(
    "setup", [None, "create schema lag_audit"], ids=["no_schema", "the_schema_without_the_table"]
)
def test_an_audit_database_without_the_table_is_unusable_not_a_500(
    make_admin_client, lag_audit_dsn, caplog, setup
) -> None:
    with _other_database(lag_audit_dsn, setup) as dsn:
        # A missing schema too: PostgreSQL names the relation, not the schema, for a read.
        assert _sqlstate_of_a_read(dsn) == "42P01"
        _assert_answered_as_unusable(
            make_admin_client, dsn, caplog, "UndefinedTable", APP_PASSWORD
        )


def test_an_error_in_the_apps_own_sql_is_still_raised_not_taken_for_an_unusable_database(
    make_admin_client, lag_audit_dsn, caplog
) -> None:
    # The table is there and readable, without the columns the app's SQL names: the SQL is
    # wrong for it (42703). That is a bug to see, not an outage to ride out, so nothing catches
    # it: it leaves every handler, and Starlette answers it 500.
    drifted = (
        "create schema lag_audit; create table lag_audit.usage_events "
        "(stream_entry_id text primary key, occurred_at timestamptz not null)"
    )
    with _other_database(lag_audit_dsn, drifted) as dsn:
        client, _settings = make_admin_client(database_url=dsn)
        token = sign_in(client)
        issued = client.post("/api/keys", json={"owner": "dan", "team": "a"}, headers=csrf(token))
        assert issued.status_code == 201, issued.text

        with caplog.at_level(logging.WARNING):
            for path, params in (("/api/keys", None), ("/api/audit", _period())):
                with pytest.raises(psycopg.errors.UndefinedColumn):
                    client.get(path, params=params)

    handled = {"lag_admin_last_used_unavailable", "lag_admin_audit_database_unavailable"}
    assert [record for record in caplog.records if record.getMessage() in handled] == []


class _RevokeAfterTheFirstPiece:
    """An ASGI wrapper: once an audit export's first piece has gone out, the superuser takes
    SELECT on the table away from the restricted role, so the export's next chunk is refused
    (42501) -- the database stops being usable after the response has started."""

    def __init__(self, app: Any, dsn: str) -> None:
        self.app = app
        self.dsn = dsn
        self.revoked = False
        self.sent: list[dict[str, Any]] = []

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != AUDIT_EXPORT:
            await self.app(scope, receive, send)
            return

        async def watched(message: dict[str, Any]) -> None:
            self.sent.append(message)
            await send(message)
            if message["type"] == "http.response.body" and not self.revoked:
                self.revoked = True
                with psycopg.connect(_superuser(self.dsn), autocommit=True) as connection:
                    connection.execute(f"revoke {TABLE_SELECT} from {RESTRICTED_ROLE}")

        await self.app(scope, receive, watched)


def test_a_table_refused_after_an_export_has_started_cuts_its_response_short(
    make_admin_client, lag_audit_dsn, caplog
) -> None:
    _seed_events(lag_audit_dsn, [_export_event(n) for n in range(EXPORT_CHUNK_ROWS + 1)])
    wrappers: list[_RevokeAfterTheFirstPiece] = []

    def wrap(app: Any) -> _RevokeAfterTheFirstPiece:
        wrappers.append(_RevokeAfterTheFirstPiece(app, lag_audit_dsn))
        return wrappers[-1]

    with _restricted_role(lag_audit_dsn, SCHEMA_USAGE, TABLE_SELECT) as dsn:
        client, _settings = make_admin_client(database_url=dsn, app_wrapper=wrap)
        sign_in(client)
        with caplog.at_level(logging.WARNING), pytest.raises(ExportEndedEarly):
            client.get(AUDIT_EXPORT, params=_period())

    (wrapper,) = wrappers
    start, *bodies = wrapper.sent
    assert (start["type"], start["status"]) == ("http.response.start", 200)
    # One piece, and never the end of the body: the cut, as for any database failure there.
    assert [message.get("more_body") for message in bodies] == [True]
    (warning,) = [r for r in caplog.records if r.getMessage() == "lag_admin_export_ended_early"]
    assert (warning.lag_route, warning.lag_error_class) == (AUDIT_EXPORT, "InsufficientPrivilege")


# --- a client that goes away mid-file, against a real uvicorn ---------------------------------

# How long a dropped export may keep its slot. The server sees the connection close at once, so
# this only absorbs scheduling; it is far below the statement timeout, so a slot that came back
# only because PostgreSQL gave up on a read would not pass.
SLOT_RETURN_SECONDS = 3.0
# How long the real server may take to start, Redis master election included.
SERVER_START_SECONDS = 30.0
POLL_SECONDS = 0.05
# Polls in a row that a body send has been under way: the server is blocked writing it.
BLOCKED_SEND_POLLS = 5
# The socket buffers of a client that stops reading and of the server writing to it: small, so
# the first chunk outgrows them. Left alone, loopback's 64 KiB segments let the kernel grow the
# server's send buffer past a whole export, and nothing would ever block.
SMALL_SOCKET_BUFFER = 4096
# A new export's whole request: it may wait behind the test's lock, then reads the period.
EXPORT_REQUEST_SECONDS = 3 * PG_STATEMENT_TIMEOUT_SECONDS


@contextmanager
def _served(
    settings: Any, app_wrapper: Any = None, send_buffer: int | None = None
) -> Iterator[tuple[str, int]]:
    """The admin app under a real uvicorn, configured as wmah-lag-admin runs it
    (main.uvicorn_config), on a free loopback port in a thread of its own. `send_buffer` sets
    the listening socket's SO_SNDBUF, which every accepted connection inherits."""
    listener = socket.socket()
    if send_buffer is not None:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, send_buffer)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    config = uvicorn_config(settings.model_copy(update={"port": port}))
    if app_wrapper is not None:
        config.app = app_wrapper(config.app)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        _wait_until(lambda: server.started, SERVER_START_SECONDS, "uvicorn never started")
        yield "127.0.0.1", port
    finally:
        server.should_exit = True
        thread.join(SERVER_START_SECONDS)
        listener.close()


def _wait_until(condition: Any, seconds: float, what: str) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, what
        time.sleep(POLL_SECONDS)


def _session_cookie(host: str, port: int) -> str:
    """Sign in as alice over HTTP; the cookie pair, carried by hand (it is Secure, and this is
    plain loopback HTTP)."""
    response = httpx.post(
        f"http://{host}:{port}/auth/login",
        json={"username": "alice", "password": ALICE_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return response.headers["set-cookie"].split(";", 1)[0]


def _export_request(host: str, port: int, cookie: str) -> bytes:
    return (
        f"GET {AUDIT_EXPORT}?{urlencode(_period())} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\nCookie: {cookie}\r\nConnection: close\r\n\r\n"
    ).encode("ascii")


def _export_over_httpx(host: str, port: int, cookie: str) -> httpx.Response:
    return httpx.get(
        f"http://{host}:{port}{AUDIT_EXPORT}",
        params=_period(),
        headers={"cookie": cookie},
        timeout=EXPORT_REQUEST_SECONDS,
    )


@contextmanager
def _released(wrappers: list[Any]) -> Iterator[None]:
    """Whatever lock a wrapper still holds is let go on the way out, so the server can stop."""
    try:
        yield
    finally:
        for wrapper in wrappers:
            if isinstance(wrapper, _LockAfterTheFirstPiece):
                wrapper.release()


class _WatchedSends:
    """An ASGI wrapper counting an audit export's body sends: those the app began and those the
    server finished. One begun and not finished, poll after poll, is the server blocked
    writing to a client that stopped reading."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.begun = 0
        self.finished = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["path"] != AUDIT_EXPORT:
            await self.app(scope, receive, send)
            return

        async def watched(message: dict[str, Any]) -> None:
            body = message["type"] == "http.response.body"
            self.begun += body
            await send(message)
            self.finished += body

        await self.app(scope, receive, watched)


@pytest.mark.parametrize("phase", ["waiting_on_its_next_chunk", "blocked_writing"])
def test_an_export_whose_client_goes_away_mid_file_gives_its_slot_back(
    lag_audit_dsn, redis_url, redis_key_prefix, ui_dist, phase: str
) -> None:
    rows = 2 * EXPORT_CHUNK_ROWS + EXPORT_CHUNK_ROWS // 2
    _seed_events(lag_audit_dsn, [_export_event(n) for n in range(rows)])
    settings = admin_settings(
        redis_url=redis_url, redis_key_prefix=redis_key_prefix, ui_dist=ui_dist,
        database_url=lag_audit_dsn,
    )
    wrappers: list[Any] = []

    def wrap(app: Any) -> Any:
        wrappers.append(
            _LockAfterTheFirstPiece(app, lag_audit_dsn) if phase == "waiting_on_its_next_chunk"
            else _WatchedSends(app)
        )
        return wrappers[-1]

    # The slot must come back because the export is closed, not because a collection happened
    # to finalize its generators: the cyclic garbage collector is off for the test.
    collecting = gc.isenabled()
    gc.disable()
    try:
        blocking = phase == "blocked_writing"
        with _served(
            settings, wrap, SMALL_SOCKET_BUFFER if blocking else None
        ) as (host, port), ThreadPoolExecutor(
            max_workers=CSV_EXPORTS_MAX
        ) as pool, _released(wrappers):
            (wrapper,) = wrappers
            cookie = _session_cookie(host, port)
            client = socket.socket()
            if blocking:
                client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SMALL_SOCKET_BUFFER)
            client.connect((host, port))
            client.sendall(_export_request(host, port, cookie))
            received = b""
            while b"\r\n\r\n" not in received:
                received += client.recv(1)
            assert received.startswith(b"HTTP/1.1 200"), received
            if phase == "waiting_on_its_next_chunk":
                # The first piece went out; the second chunk waits behind the lock it set off.
                _wait_until(
                    lambda: _reads_waiting_on_a_lock(lag_audit_dsn) == 1,
                    SLOT_RETURN_SECONDS, "the export's next chunk never waited on the lock",
                )
            else:
                # Nothing more is read: a body send stays under way, poll after poll.
                busy = [0]

                def blocked() -> bool:
                    busy[0] = busy[0] + 1 if wrapper.begun > wrapper.finished >= 1 else 0
                    return busy[0] >= BLOCKED_SEND_POLLS

                _wait_until(blocked, SLOT_RETURN_SECONDS, "the server never blocked writing")
            client.close()
            started = time.monotonic()
            with ExitStack() as locked:
                # The table locked while the new exports start, so each holds its slot inside
                # PostgreSQL: none can end but by a refusal. A slot the dropped export still held
                # would refuse one of them with a 503 after CSV_EXPORT_WAIT_SECONDS.
                if blocking:
                    locked.enter_context(_usage_events_locked(lag_audit_dsn))
                else:
                    locked.callback(wrapper.release)
                exports = [
                    pool.submit(_export_over_httpx, host, port, cookie)
                    for _ in range(CSV_EXPORTS_MAX)
                ]
                while time.monotonic() - started < SLOT_RETURN_SECONDS:
                    refused = [export.result() for export in exports if export.done()]
                    assert refused == [], [response.text for response in refused]
                    time.sleep(POLL_SECONDS)
            served = [export.result() for export in exports]
    finally:
        if collecting:
            gc.enable()

    assert [response.status_code for response in served] == [200] * CSV_EXPORTS_MAX, [
        response.text[:200] for response in served
    ]
    for response in served:
        assert len(_csv_rows(response)) == 1 + rows


def test_the_slot_bound_outlasts_an_exports_own_wait_and_ends_before_postgresql_gives_up() -> None:
    # Within SLOT_RETURN_SECONDS a leaked slot shows as a refusal, and a slot that came back
    # only because a read hit its statement timeout does not count as given back.
    assert CSV_EXPORT_WAIT_SECONDS < SLOT_RETURN_SECONDS < PG_STATEMENT_TIMEOUT_SECONDS / 2
