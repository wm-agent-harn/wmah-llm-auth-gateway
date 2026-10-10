"""Read-only queries over the PostgreSQL copy of the usage ledger (`lag_audit.usage_events`).

The Redis stream keeps seven days; wmah-data's sink copies it here, and after the trim this
table is the only copy (wmah-data V003). Columns are the ones that migration defines and
the sink promotes; empty values arrive as NULL.

Every query is bounded by a period (`since` <= occurred_at < `until`), which the
occurred_at indexes serve. A search by actor, owner or kind alone would scan the table.

The DSN is the shared wm_user one. psycopg opens every transaction as `BEGIN READ ONLY`
(read_only=True with autocommit off): pgbouncer does not forward startup `options`, so a
default_transaction_read_only carried in the DSN would never reach the server. wm_user owns
the schema, so this prevents a bug from writing; it does not stop a compromised app from
opening a read-write transaction of its own.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
from psycopg.rows import dict_row

PG_CONNECT_TIMEOUT_SECONDS = 5
SEARCH_DEFAULT_LIMIT = 50
SEARCH_MAX_LIMIT = 200
SUMMARY_MAX_ROWS = 200

_EVENT_COLUMNS = (
    "stream_entry_id",
    "event_kind",
    "phase",
    "occurred_at",
    "correlation_id",
    "route",
    "kid",
    "owner",
    "team",
    "project",
    "model",
    "result",
    "http_status",
    "error_category",
    "provider_status_code",
    "provider_usage",
    "action",
    "actor",
    "status_after",
    "label",
)

# The grouping column is chosen from this map and never from the request text.
SUMMARY_GROUPS = {"kid": "kid", "owner": "owner"}


@dataclass(frozen=True)
class AuditCursor:
    """Keyset position: the (occurred_at, stream_entry_id) of the last row served.

    stream_entry_id only breaks ties between rows with the same occurred_at, so a page
    boundary inside a tie neither repeats nor skips a row. It is not a time order itself
    ("...-10" sorts before "...-2"), which is why it is never the primary key of the sort.
    """

    occurred_at: datetime
    entry_id: str

    def encode(self) -> str:
        payload = {"t": self.occurred_at.isoformat(), "id": self.entry_id}
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, text: str) -> AuditCursor:
        try:
            raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
            payload = json.loads(raw.decode("utf-8"))
            occurred_at = datetime.fromisoformat(payload["t"])
            entry_id = payload["id"]
        except (binascii.Error, ValueError, KeyError, TypeError):
            raise ValueError("audit cursor is not readable") from None
        # PostgreSQL text cannot hold U+0000; a forged cursor carrying one would surface as
        # a driver error (a 500) instead of a refusal.
        if (
            occurred_at.tzinfo is None
            or not isinstance(entry_id, str)
            or not entry_id
            or "\x00" in entry_id
        ):
            raise ValueError("audit cursor is not readable")
        return cls(occurred_at=occurred_at, entry_id=entry_id)


@dataclass(frozen=True)
class AuditSearch:
    since: datetime
    until: datetime
    limit: int = SEARCH_DEFAULT_LIMIT
    event_kind: str | None = None
    action: str | None = None
    kid: str | None = None
    owner: str | None = None
    team: str | None = None
    actor_kind: str | None = None
    actor_id: str | None = None
    cursor: AuditCursor | None = None


class AuditReader:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @asynccontextmanager
    async def read_only_connection(self) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        """The one way this app talks to PostgreSQL: a fresh, read-only, non-autocommit
        connection, rolled back and closed when the block ends."""
        connection = await psycopg.AsyncConnection.connect(
            self._dsn,
            autocommit=False,
            row_factory=dict_row,
            connect_timeout=PG_CONNECT_TIMEOUT_SECONDS,
        )
        try:
            await connection.set_read_only(True)
            yield connection
            await connection.rollback()
        finally:
            await connection.close()

    async def search(self, search: AuditSearch) -> dict[str, Any]:
        clauses = ["occurred_at >= %(since)s", "occurred_at < %(until)s"]
        params: dict[str, Any] = {
            "since": search.since,
            "until": search.until,
            "limit": search.limit + 1,
        }
        for column_sql, name, value in (
            ("event_kind", "event_kind", search.event_kind),
            ("action", "action", search.action),
            ("kid", "kid", search.kid),
            ("owner", "owner", search.owner),
            ("team", "team", search.team),
            ("actor->>'kind'", "actor_kind", search.actor_kind),
            ("actor->>'id'", "actor_id", search.actor_id),
        ):
            if value is not None:
                clauses.append(f"{column_sql} = %({name})s")
                params[name] = value
        if search.cursor is not None:
            clauses.append("(occurred_at, stream_entry_id) < (%(cursor_at)s, %(cursor_id)s)")
            params["cursor_at"] = search.cursor.occurred_at
            params["cursor_id"] = search.cursor.entry_id
        query = (
            f"select {', '.join(_EVENT_COLUMNS)} from lag_audit.usage_events "
            f"where {' and '.join(clauses)} "
            "order by occurred_at desc, stream_entry_id desc limit %(limit)s"
        )
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, params)).fetchall()
        page = rows[: search.limit]
        next_cursor = None
        if len(rows) > search.limit:
            last = page[-1]
            next_cursor = AuditCursor(last["occurred_at"], last["stream_entry_id"]).encode()
        return {"events": [_event(row) for row in page], "next_cursor": next_cursor}

    async def summary(self, *, by: str, since: datetime, until: datetime) -> dict[str, Any]:
        """Proxy outcomes per key or per owner over the period: requests, successes, tokens."""
        column = SUMMARY_GROUPS[by]
        query = f"""
select {column} as key,
       count(*)::int as requests,
       count(*) filter (where result = 'success')::int as successes,
       coalesce(sum(case when jsonb_typeof(provider_usage->'total_tokens') = 'number'
                         then (provider_usage->>'total_tokens')::numeric end), 0)::bigint
         as total_tokens
from lag_audit.usage_events
where event_kind = 'proxy_usage' and phase = 'outcome'
  and occurred_at >= %(since)s and occurred_at < %(until)s
  and {column} is not null
group by {column}
order by requests desc, key
limit %(limit)s
"""
        params = {"since": since, "until": until, "limit": SUMMARY_MAX_ROWS}
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, params)).fetchall()
        return {"by": by, "rows": [dict(row) for row in rows]}


def _event(row: dict[str, Any]) -> dict[str, Any]:
    event = dict(row)
    event["occurred_at"] = row["occurred_at"].isoformat()
    return event
