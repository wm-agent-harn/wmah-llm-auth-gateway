"""The audit database the admin app reads, for the tests that need a real PostgreSQL (#64).

The schema is not restated here: a disposable postgres:17 gets wmah-data's own
`V003__lag_audit_schema.sql`, read from the sibling checkout -- WMAH_DATA_MIGRATION_DIR, or
`../wmah-data/migration` next to this repository. Without docker or that file the tests
skip; LAG_ADMIN_REQUIRE_PG=1 turns the skip into a failure.

As in production, the app connects as a role that OWNS lag_audit.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb

from llm_auth_gateway.usage import UsageEvent
from tests.integration.admin_app_harness import sign_in

REQUIRE_ENV = "LAG_ADMIN_REQUIRE_PG"
MIGRATION_DIR_ENV = "WMAH_DATA_MIGRATION_DIR"
V003 = "V003__lag_audit_schema.sql"
POSTGRES_IMAGE = os.environ.get("LAG_TEST_POSTGRES_IMAGE", "postgres:17")
SUPERUSER_PASSWORD = "pg_root_local_pw"  # throwaway container only
APP_PASSWORD = "wm_user_local_pw"  # throwaway container only
EVENT_INSERT_COLUMNS = (
    "stream_entry_id", "event_kind", "phase", "occurred_at", "correlation_id", "route", "kid",
    "owner", "team", "project", "model", "result", "http_status", "provider_status_code",
    "provider_usage", "action", "actor", "status_after", "label",
)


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


@pytest.fixture
def audit_admin(make_admin_client, lag_audit_dsn):
    client, _settings = make_admin_client(database_url=lag_audit_dsn)
    sign_in(client)
    return client


def seed_events(dsn: str, rows: list[dict[str, Any]]) -> None:
    """Replace the table's rows with `rows`: any of EVENT_INSERT_COLUMNS, and `raw`."""
    values = []
    for row in rows:
        full = {name: None for name in EVENT_INSERT_COLUMNS} | row
        for name in ("actor", "provider_usage"):
            if full[name] is not None:
                full[name] = Jsonb(full[name])
        full["raw"] = Jsonb(row.get("raw", {}))
        values.append(full)
    columns = ", ".join(EVENT_INSERT_COLUMNS)
    placeholders = ", ".join(f"%({name})s" for name in EVENT_INSERT_COLUMNS)
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("truncate lag_audit.usage_events")
        with connection.cursor() as cursor:
            cursor.executemany(
                f"insert into lag_audit.usage_events ({columns}, raw) "
                f"values ({placeholders}, %(raw)s)",
                values,
            )


def as_the_sink_copies(entry_id: str, event: UsageEvent) -> dict[str, Any]:
    """The row wmah-data's sink makes of a stream entry: its columns where it has them, and in
    `raw` every field as the text the stream holds."""
    fields = event.to_redis_fields()
    row: dict[str, Any] = {
        name: value for name, value in fields.items() if name in EVENT_INSERT_COLUMNS and value
    }
    for name in ("actor", "provider_usage"):
        if name in row:
            row[name] = json.loads(row[name])
    return {**row, "stream_entry_id": entry_id, "raw": fields}
