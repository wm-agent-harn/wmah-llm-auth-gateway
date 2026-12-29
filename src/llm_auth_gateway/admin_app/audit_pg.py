"""Read-only queries over the PostgreSQL copy of the usage ledger (`lag_audit.usage_events`).

The Redis stream keeps seven days; wmah-data's sink copies it here, and after the trim this
table is the only copy (wmah-data V003). Columns are the ones that migration defines and
the sink promotes, and two it leaves in `raw` (RAW_EVENT_COLUMNS); empty values arrive as NULL.

Every query is bounded by a period (`since` <= occurred_at < `until`), which the
occurred_at indexes serve. A search by actor, owner or kind alone would scan the table. Two
differ: latency() looks for a request's start from an hour before the period, and last_used()
names its kids instead and reads the (kid, occurred_at) index.

The trend reads (`timeseries`, `histogram`) put each row into a bucket aligned in the
operator's time zone, and return every bucket of the period -- the empty ones as zeros, so
an axis has no holes. The bucket starts are computed here (`bucket_starts`), from the same
rule the SQL applies, which is also where a period too long for its bucket is refused.

The DSN is the shared wm_user one. psycopg opens every transaction as `BEGIN READ ONLY`
(read_only=True with autocommit off): pgbouncer does not forward startup `options`, so a
default_transaction_read_only carried in the DSN would never reach the server. wm_user owns
the schema, so this prevents a bug from writing; it does not stop a compromised app from
opening a read-write transaction of its own.
"""

from __future__ import annotations

import base64
import binascii
import functools
import json
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, get_args
from zoneinfo import ZoneInfo, available_timezones

import psycopg
from psycopg.rows import dict_row

from llm_auth_gateway.cost import Cost, price_on
from llm_auth_gateway.model_table import Price
from llm_auth_gateway.openai_errors import UPSTREAM_TIMEOUT

PG_CONNECT_TIMEOUT_SECONDS = 5
# How long one statement of a read may run before PostgreSQL cancels it. The cancellation is
# QueryCanceled, an OperationalError, but app.py answers it with its own 504
# audit_query_timeout rather than the 503 of an unreachable database: the database answered,
# the period was too much for it, and the UI says to shorten it. The database is shared with
# wmah-data, and a day-bucket chart may span MAX_BUCKETS days.
PG_STATEMENT_TIMEOUT_SECONDS = 10
SEARCH_DEFAULT_LIMIT = 50
SEARCH_MAX_LIMIT = 200
SUMMARY_MAX_ROWS = 200
# An audit export reads the search's rows this many at a time, each chunk one statement on a
# connection of its own (export_chunks): no transaction stays open while a slow client takes
# the file, and no statement reads more than a chunk -- well inside the statement timeout.
EXPORT_CHUNK_ROWS = 1000

# Fields of an event the sink gives no column. `raw` keeps them as the text the stream held, so
# `changes` is JSON text in there, not an object.
RAW_EVENT_COLUMNS = {
    "provider": "raw->>'provider'",
    "changes": "(raw->>'changes')::jsonb",
}
EVENT_COLUMNS = (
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
    *RAW_EVENT_COLUMNS,
)
_EVENT_SELECT_SQL = ", ".join(
    f"{RAW_EVENT_COLUMNS[name]} as {name}" if name in RAW_EVENT_COLUMNS else name
    for name in EVENT_COLUMNS
)
# Of those, the ones read as jsonb: an export writes them as compact JSON text.
JSON_EVENT_COLUMNS = frozenset({"provider_usage", "actor", "changes"})

# What a row is grouped by is chosen from this map and never from the request text. A request
# whose key was refused names no model: anybody can send one, and enough made-up names would
# push the real ones past SUMMARY_MAX_ROWS.
SUMMARY_GROUPS = {
    "kid": "kid",
    "owner": "owner",
    "team": "team",
    "project": "project",
    "model": "case when result is distinct from 'auth_failure' then model end",
}
# The `by` values the routes take: the keys above, as TimeseriesGroup below is made.
SummaryGroup = Literal[tuple(SUMMARY_GROUPS)]
# A group's fields in the order an export's header has them. Behind them it has one column for
# each currency the period was priced in.
SUMMARY_COLUMNS = (
    "key", "requests", "successes", "total_tokens", "unpriced_requests", "unmeasured_requests"
)

# The per-key usage trend: the column its series are grouped by -- chosen from this map and
# never from the request text -- and how many leading keys get a series of their own (the
# rest are folded into one "other" series).
TIMESERIES_GROUPS = {"kid": "kid"}
# The group_by values the route takes: the keys above, so a group added there is accepted
# with no second list to keep. A static type checker cannot follow a Literal built at run
# time; FastAPI, which validates the query, can.
TimeseriesGroup = Literal[tuple(TIMESERIES_GROUPS)]
TIMESERIES_TOP_DEFAULT = 3
TIMESERIES_TOP_MAX = 10

# A chart axis carries at most this many buckets -- a month of hours. A longer period needs
# a coarser bucket; the UI switches long before this.
MAX_BUCKETS = 31 * 24

# How a row is put into its bucket. The expression is chosen from this map and never from
# the request text; the zone and the 6-hour origin are bound parameters. hour and day are
# aligned on the operator's wall clock; 6h counts six-hour steps from the local midnight of
# `since` (date_bin), so its edges are 00, 06, 12 and 18 local time outside a DST change.
BUCKET_SQL = {
    "hour": "date_trunc('hour', occurred_at, %(tz)s)",
    "day": "date_trunc('day', occurred_at, %(tz)s)",
    "6h": "date_bin('6 hours', occurred_at, %(origin)s)",
}
# The buckets each trend read takes: the endpoints' parameter types, and the one source of
# the value tuples below.
UsageBucket = Literal["hour", "day"]
HistogramBucket = Literal["hour", "6h", "day"]
USAGE_BUCKETS: tuple[str, ...] = get_args(UsageBucket)
HISTOGRAM_BUCKETS: tuple[str, ...] = get_args(HistogramBucket)
_STEP = {"hour": timedelta(hours=1), "6h": timedelta(hours=6)}

# The largest total_tokens a read reports: PostgreSQL's bigint, which the JSON answer carries.
TOTAL_TOKENS_MAX = 2**63 - 1
# The tokens of a period, as summary() and timeseries() both count them. provider_usage is
# what the provider sent, so nothing bounds it:
#   - a total_tokens that is a JSON number in [0, TOTAL_TOKENS_MAX] is counted, without its
#     fraction, so that however the requests are grouped the sums add up to one total;
#   - anything else -- not a number, negative, or past bigint -- counts as nothing;
#   - the period's sum stops at TOTAL_TOKENS_MAX instead of overflowing.
# Without the last two, one absurd provider value made the ::bigint cast fail, and every
# usage read of the period with it (a 500). The inner CASE is nested, not an AND: PostgreSQL
# does not promise to evaluate an AND left to right, and a string is no ::numeric.
_REQUEST_TOKENS_SQL = f"""case when jsonb_typeof(provider_usage->'total_tokens') = 'number' then
        case when (provider_usage->>'total_tokens')::numeric between 0 and {TOTAL_TOKENS_MAX}
             then trunc((provider_usage->>'total_tokens')::numeric) end
    end"""


def _sum_tokens_sql(value: str) -> str:
    return f"least(coalesce(sum({value}), 0), {TOTAL_TOKENS_MAX})::bigint"


_TOTAL_TOKENS_SQL = _sum_tokens_sql(_REQUEST_TOKENS_SQL)

# The tokens a request is priced by. Chat completions and responses name them differently; a
# name that is there counts even when its value is no count.
_INPUT_SQL = "coalesce(provider_usage->'prompt_tokens', provider_usage->'input_tokens')"
_OUTPUT_SQL = "coalesce(provider_usage->'completion_tokens', provider_usage->'output_tokens')"
_DETAILS_SQL = (
    "coalesce(provider_usage->'prompt_tokens_details', provider_usage->'input_tokens_details')"
)
# The provider answered, or ran out of time: a request that took the provider's work.
_ANSWERED_SQL = "(provider_status_code < 400 or result = %(timeout)s)"


def _token_count_sql(value: str) -> str:
    """The jsonb `value` as a count, or NULL when it is none: only an integer from 0 up to 12
    digits is, so no sum of them comes near the end of a bigint."""
    return f"case when ({value})::text ~ '^[0-9]{{1,12}}$' then ({value})::text::bigint end"


# The search filters: (SQL column, parameter name). Values are always bound parameters.
_FILTER_COLUMNS = (
    ("event_kind", "event_kind"),
    ("action", "action"),
    ("kid", "kid"),
    ("owner", "owner"),
    ("team", "team"),
    ("actor->>'kind'", "actor_kind"),
    ("actor->>'id'", "actor_id"),
    ("correlation_id", "correlation_id"),
)
FILTER_NAMES = tuple(name for _column, name in _FILTER_COLUMNS)


class BucketLimitError(ValueError):
    """The period holds more than MAX_BUCKETS buckets of the size asked for."""


class PeriodOutOfRangeError(ValueError):
    """A bucket of the period, in the zone asked for, falls outside the years a Python
    datetime holds (1 to 9999): a `since` near year 1 or an `until` near year 9999."""


# The bare zone names -- no Area/ part -- that PostgreSQL reads as time zone ABBREVIATIONS.
# Given a zone as text (date_trunc's third argument), it looks the name up among the
# abbreviations of its timezone_abbreviations set (Default), case-insensitively, before its tz
# database. An abbreviation keeps one offset all year, and CET, EET, MET and WET are also zones
# with DST: a summer day bucket would start an hour off the axis computed here. This is this
# host's bare names that pg_timezone_abbrevs lists, measured on postgres:17 -- a static set,
# which tests/integration/test_admin_app_audit_pg.py fails on when the two drift apart.
# Every other bare name is taken. Some are not in PostgreSQL's tz database at all (the
# postgres:17 image ships none of the legacy names): EST5EDT, PST8PDT and CST6CDT it then reads
# as POSIX zone specs with today's US DST rule -- the IANA zones' rule from 2007 on, and the
# ledger holds no earlier rows -- and a name it cannot read either way, such as Japan, it
# refuses (app.py: a 400).
PG_ABBREVIATION_ZONES = frozenset(
    {"CET", "EET", "EST", "GMT", "HST", "MET", "MST", "UCT", "UTC", "WET", "Zulu"}
)
# Of those, the ones taken all the same: UTC reads alike either way, and it is the name the
# UI sends for a UTC host.
ABBREVIATION_ZONES_TAKEN = frozenset({"UTC"})


@functools.cache
def _known_time_zones() -> frozenset[str]:
    return frozenset(available_timezones())


def resolve_time_zone(name: str) -> ZoneInfo:
    """An IANA zone of this host's tz database, by its exact name: Area/Location (Etc/GMT-9
    among them), UTC, or a bare one PostgreSQL does not read as an abbreviation (EST5EDT).
    Anything else -- a path, `localtime`, a typo, a name PostgreSQL reads as an abbreviation
    such as CET -- is refused, so the zone the SQL is given is a real one, read alike there. A
    zone this host has that PostgreSQL reads neither from its tz database nor as a POSIX zone
    spec is refused by PostgreSQL (app.py: still a 400)."""
    if name not in _known_time_zones() or (
        name in PG_ABBREVIATION_ZONES and name not in ABBREVIATION_ZONES_TAKEN
    ):
        raise ValueError("unknown time zone")
    return ZoneInfo(name)


def _day_start(day: date, zone: ZoneInfo) -> datetime:
    """`day`'s 00:00 in `zone`, read as date_trunc reads it when a DST change makes it
    ambiguous: a midnight a fall-back repeats is its later reading, after the change
    (fold=1); one a spring-forward skips keeps the offset from before it (fold=0, as built)."""
    midnight = datetime.combine(day, time(0), tzinfo=zone)
    later = midnight.replace(fold=1)
    # Only a repeated time has a second reading that is a later instant.
    return later if later.astimezone(UTC) > midnight.astimezone(UTC) else midnight


def local_midnight(instant: datetime, zone: ZoneInfo) -> datetime:
    """The start of `instant`'s day in `zone`: the origin of the 6-hour buckets."""
    return _day_start(instant.astimezone(zone).date(), zone)


def bucket_floor(bucket: str, instant: datetime, zone: ZoneInfo, origin: datetime) -> datetime:
    """The start of the bucket `instant` falls in -- what BUCKET_SQL computes for it."""
    if bucket == "day":
        return local_midnight(instant, zone)
    if bucket == "hour":
        return instant.astimezone(zone).replace(minute=0, second=0, microsecond=0)
    # In UTC: two datetimes sharing a zone subtract as wall-clock times.
    origin_utc = origin.astimezone(UTC)
    steps = (instant.astimezone(UTC) - origin_utc) // _STEP["6h"]
    return (origin_utc + steps * _STEP["6h"]).astimezone(zone)


def _next_start(bucket: str, start: datetime, zone: ZoneInfo) -> datetime:
    if bucket == "day":
        return _day_start(start.date() + timedelta(days=1), zone)
    # Fixed steps are counted in absolute time, as date_trunc and date_bin do; adding a
    # timedelta to a zoned datetime would count wall-clock time instead.
    return (start.astimezone(UTC) + _STEP[bucket]).astimezone(zone)


def bucket_starts(
    bucket: str, since: datetime, until: datetime, zone: ZoneInfo, origin: datetime
) -> list[datetime]:
    """Every bucket that overlaps [since, until), first to last, in `zone`."""
    starts: list[datetime] = []
    current = bucket_floor(bucket, since, zone, origin)
    while current < until:
        if len(starts) == MAX_BUCKETS:
            raise BucketLimitError(bucket)
        starts.append(current)
        current = _next_start(bucket, current, zone)
    return starts


def fill_buckets(
    starts: list[datetime],
    found: Mapping[datetime, Mapping[str, int]],
    zero: Mapping[str, int],
    zone: ZoneInfo,
) -> list[dict[str, Any]]:
    """One point per bucket, in time order: the counts the query found, zeros elsewhere.

    Keyed by the UTC instant, so the query's timestamps and the computed starts meet
    whatever offset each carries. A bucket the query found that the axis did not predict
    (a DST edge the two round differently) is kept rather than dropped.
    """
    points: dict[datetime, dict[str, int]] = {
        start.astimezone(UTC): dict(zero) for start in starts
    }
    for start, counts in found.items():
        points[start.astimezone(UTC)] = {**zero, **counts}
    return [
        {"start": instant.astimezone(zone).isoformat(), **counts}
        for instant, counts in sorted(points.items())
    ]


def fold_series(
    starts: list[datetime],
    rows: Iterable[tuple[str, int, datetime, Mapping[str, int]]],
    top: int,
    zero: Mapping[str, int],
    zone: ZoneInfo,
) -> list[dict[str, Any]]:
    """Per-key series from (key, rank, bucket start, counts) rows. The rank is the query's
    (`_bucket_rows`): 1 for the key with the most outcomes over the whole period, ties by key in
    the database's collation -- the order summary() lists the same keys in, so the leading keys
    and their order are the summary's. The `top` keys ranked first each get a series, in rank
    order, then one "other" series sums every remaining key -- with how many keys it folded --
    when there is any. Every series is zero-filled like the rest, over one axis, so all have the
    same starts."""
    rows = list(rows)
    ranks = {key: rank for key, rank, _start, _counts in rows}
    ranked = sorted(ranks, key=ranks.__getitem__)
    leaders, folded = ranked[:top], ranked[top:]
    found: dict[str | None, dict[datetime, dict[str, int]]] = {key: {} for key in leaders}
    found[None] = {}
    for key, _rank, start, counts in rows:
        series = found[key] if key in found else found[None]
        merged = series.setdefault(start.astimezone(UTC), dict(zero))
        for name in zero:
            merged[name] += counts[name]
    # The predicted starts and every start any series found: a bucket the axis did not
    # predict, which fill_buckets keeps, is then a zero in every series that lacks it.
    axis = [*starts, *(start for series in found.values() for start in series)]
    result: list[dict[str, Any]] = [
        {"key": key, "other": False, "points": fill_buckets(axis, found[key], zero, zone)}
        for key in leaders
    ]
    if folded:
        result.append(
            {
                "key": None,
                "other": True,
                "folded": len(folded),
                "points": fill_buckets(axis, found[None], zero, zone),
            }
        )
    return result


def _filter_sql(filters: Mapping[str, str | None]) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for column_sql, name in _FILTER_COLUMNS:
        value = filters.get(name)
        if value is not None:
            clauses.append(f"{column_sql} = %({name})s")
            params[name] = value
    return clauses, params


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
    correlation_id: str | None = None
    cursor: AuditCursor | None = None


# Each model's prices by its name, in the order of their dates, as the model table holds them.
Prices = Mapping[str, Sequence[Price]]


@dataclass
class UsageGroup:
    """What a summary counts of the requests that share a `key`."""

    key: str | None = None
    folded: int = 0
    requests: int = 0
    successes: int = 0
    total_tokens: int = 0
    cost: Cost = field(default_factory=Cost)

    def add(self, row: Mapping[str, Any], price: Price | None) -> None:
        self.requests += row["requests"]
        self.successes += row["successes"]
        self.total_tokens = min(self.total_tokens + row["total_tokens"], TOTAL_TOKENS_MAX)
        self.cost.unmeasured_requests += row["unmeasured_requests"]
        self.cost.add(
            price,
            requests=row["measured_requests"],
            input=row["input"],
            cached_input=row["cached_input"],
            cache_write=row["cache_write"],
            output=row["output"],
        )

    def counts(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "successes": self.successes,
            "total_tokens": self.total_tokens,
            **self.cost.as_json(),
        }


class AuditReader:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    @asynccontextmanager
    async def read_only_connection(self) -> AsyncIterator[psycopg.AsyncConnection[Any]]:
        """The one way this app talks to PostgreSQL: a fresh, read-only, non-autocommit
        connection, rolled back and closed when the block ends.

        Its transaction opens with a statement timeout set by set_config(..., true): a plain
        query, so it reaches the server through pgbouncer, and local to the transaction, so
        it ends with it -- committed or not -- and never stays on the pooled server backend
        that other wm_user clients reuse."""
        connection = await psycopg.AsyncConnection.connect(
            self._dsn,
            autocommit=False,
            row_factory=dict_row,
            connect_timeout=PG_CONNECT_TIMEOUT_SECONDS,
        )
        try:
            await connection.set_read_only(True)
            await connection.execute(
                "select set_config('statement_timeout', %s, true)",
                (f"{PG_STATEMENT_TIMEOUT_SECONDS}s",),
            )
            yield connection
            await connection.rollback()
        finally:
            await connection.close()

    async def _page(
        self, search: AuditSearch
    ) -> tuple[list[dict[str, Any]], AuditCursor | None]:
        """At most `search.limit` rows of the search after its cursor, newest first, and the
        cursor of the next page when there is one."""
        filter_clauses, filter_params = _filter_sql(
            {name: getattr(search, name) for name in FILTER_NAMES}
        )
        clauses = ["occurred_at >= %(since)s", "occurred_at < %(until)s", *filter_clauses]
        params: dict[str, Any] = {
            "since": search.since,
            "until": search.until,
            "limit": search.limit + 1,
            **filter_params,
        }
        if search.cursor is not None:
            clauses.append("(occurred_at, stream_entry_id) < (%(cursor_at)s, %(cursor_id)s)")
            params["cursor_at"] = search.cursor.occurred_at
            params["cursor_id"] = search.cursor.entry_id
        query = (
            f"select {_EVENT_SELECT_SQL} from lag_audit.usage_events "
            f"where {' and '.join(clauses)} "
            "order by occurred_at desc, stream_entry_id desc limit %(limit)s"
        )
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, params)).fetchall()
        page = rows[: search.limit]
        if len(rows) <= search.limit:
            return page, None
        last = page[-1]
        return page, AuditCursor(last["occurred_at"], last["stream_entry_id"])

    async def search(self, search: AuditSearch) -> dict[str, Any]:
        page, next_page = await self._page(search)
        return {
            "events": [_event(row) for row in page],
            "next_cursor": None if next_page is None else next_page.encode(),
        }

    async def export_chunks(self, search: AuditSearch) -> AsyncIterator[list[dict[str, Any]]]:
        """Every event of the search, as search() pages it -- the same filters, the same order,
        the same keyset -- EXPORT_CHUNK_ROWS at a time, each event as search() returns it.

        Each chunk is one statement on its own connection, closed before the chunk is handed
        on, so nothing stays open while the caller writes it out. There is always a first
        chunk, empty when the period holds nothing. The search's own limit and cursor are not
        used. Like paging, this is not one snapshot: a row the sink adds behind the keyset
        while the export runs is not in it."""
        chunk = replace(search, limit=EXPORT_CHUNK_ROWS, cursor=None)
        while True:
            rows, next_page = await self._page(chunk)
            yield [_event(row) for row in rows]
            if next_page is None:
                return
            chunk = replace(chunk, cursor=next_page)

    async def summary(
        self, *, by: str, since: datetime, until: datetime, prices: Prices
    ) -> dict[str, Any]:
        """summary_rows() with SUMMARY_MAX_ROWS named groups, the rest of them as `other` --
        with how many it folds -- and the `total` of all of it: the period's every outcome."""
        groups, total = await self.summary_rows(
            by=by, since=since, until=until, limit=SUMMARY_MAX_ROWS, prices=prices
        )
        # Only the fold has any, and it comes last.
        other = groups.pop() if groups and groups[-1].folded else None
        return {
            "by": by,
            "rows": [{"key": group.key, **group.counts()} for group in groups],
            "other": None if other is None else {**other.counts(), "folded": other.folded},
            "total": total.counts(),
        }

    async def summary_rows(
        self, *, by: str, since: datetime, until: datetime, limit: int | None, prices: Prices
    ) -> tuple[list[UsageGroup], UsageGroup]:
        """Proxy outcomes per value of SUMMARY_GROUPS[by] over the period, most requests first,
        ties by key, and the total of all of them. The outcomes that have no value there are a
        group of their own, its key None, ranked apart and so never folded.

        Named groups past the `limit` first ones are folded into one last group, which says how
        many it holds (`folded`, 0 in every other one). A `limit` of None folds none -- a rank
        compared with NULL is no fold -- which is what an export asks for.

        What it cost is worked out in cost.py, not here: the query adds up the tokens of each
        group by model and by the period between two dates on which any model's price changes,
        within which every price is one price. Models without a price are taken together:
        callers may send any name, and each would be a row. `read` is materialized because
        PostgreSQL would otherwise read each token count again wherever it is used, which took
        twice as long."""
        column = SUMMARY_GROUPS[by]
        starts = sorted({row.effective_from for rows in prices.values() for row in rows})
        query = f"""
with read as materialized (
    select {column} as key, result, provider_status_code, {_REQUEST_TOKENS_SQL} as total,
           case when model = any(%(priced)s::text[]) then model end as priced_model,
           width_bucket(occurred_at, %(price_starts)s::timestamptz[]) as price_period,
           {_token_count_sql(_INPUT_SQL)} as input,
           {_token_count_sql(_OUTPUT_SQL)} as output,
           coalesce({_token_count_sql(f"{_DETAILS_SQL}->'cached_tokens'")}, 0) as cached,
           coalesce({_token_count_sql(f"{_DETAILS_SQL}->'cache_write_tokens'")}, 0) as written
    from lag_audit.usage_events
    where event_kind = 'proxy_usage' and phase = 'outcome'
      and occurred_at >= %(since)s and occurred_at < %(until)s
), counted as (
    select *, coalesce(input >= 1 and output is not null, false) as measured,
           least(cached, input) as cached_input,
           least(written, input - least(cached, input)) as cache_write
    from read
), grouped as (
    select key, priced_model, price_period, measured and cache_write > 0 as wrote,
           count(*) as requests,
           count(*) filter (where result = 'success') as successes,
           {_sum_tokens_sql('total')} as total_tokens,
           count(*) filter (where measured) as measured_requests,
           count(*) filter (where not measured and {_ANSWERED_SQL}) as unmeasured_requests,
           coalesce(sum(input) filter (where measured), 0) as input,
           coalesce(sum(cached_input) filter (where measured), 0) as cached_input,
           coalesce(sum(cache_write) filter (where measured), 0) as cache_write,
           coalesce(sum(output) filter (where measured), 0) as output
    from counted
    group by 1, 2, 3, 4
), ranked as (
    select *, dense_rank() over (
        partition by key is null order by key_requests desc, key) as rank
    from (select *, sum(requests) over (partition by key) as key_requests from grouped) as by_key
), listed as (
    select *, coalesce(rank > %(limit)s, false) as past_limit
    from ranked
)
select past_limit, case when not past_limit then key end as key, priced_model, price_period,
       max(rank) - %(limit)s as folded,
       sum(requests)::bigint as requests,
       sum(successes)::bigint as successes,
       least(sum(total_tokens), {TOTAL_TOKENS_MAX})::bigint as total_tokens,
       sum(measured_requests)::bigint as measured_requests,
       sum(unmeasured_requests)::bigint as unmeasured_requests,
       sum(input)::bigint as input,
       sum(cached_input)::bigint as cached_input,
       sum(cache_write)::bigint as cache_write,
       sum(output)::bigint as output
from listed
group by 1, 2, 3, 4, wrote
order by past_limit, max(key_requests) desc, key
"""
        params = {
            "since": since,
            "until": until,
            "limit": limit,
            "timeout": UPSTREAM_TIMEOUT,
            "priced": list(prices),
            "price_starts": [datetime.combine(day, time(0), UTC) for day in starts],
        }
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, params)).fetchall()
        groups: dict[tuple[bool, str | None], UsageGroup] = {}
        total = UsageGroup()
        for row in rows:
            model, period = row["priced_model"], row["price_period"]
            # Period 0 is the one before the first price of any model.
            price = price_on(prices[model], starts[period - 1]) if model and period else None
            group = groups.setdefault((row["past_limit"], row["key"]), UsageGroup(row["key"]))
            if row["past_limit"]:
                group.folded = max(group.folded, row["folded"])
            for counted in (group, total):
                counted.add(row, price)
        return list(groups.values()), total

    async def latency(self, *, since: datetime, until: datetime) -> dict[str, Any]:
        """How long each model took over the period's requests, in milliseconds: the median and
        the 95th percentile of the time from a request's attempt to its outcome, for the first
        SUMMARY_MAX_ROWS models, most answers first.

        Counted are the requests the provider answered below 400 and the ones it let time out.
        A refusal is quick whatever the model, and would make it look fast. An attempt is looked
        for from an hour before the period: far longer than any request takes. A time below
        zero, from a clock set back in between, says nothing and is left out.

        A GROUP BY brings the two events together, not a join of the table with itself: on a
        table with no statistics yet, one just restored, PostgreSQL ran that join as a nested
        loop, past the statement timeout for a single day."""
        query = f"""
select model,
       count(*) as answers,
       round(percentile_cont(0.5) within group (order by took_ms))::bigint as p50_ms,
       round(percentile_cont(0.95) within group (order by took_ms))::bigint as p95_ms
from (
    select model,
           extract(epoch from
               max(occurred_at) filter (
                   where phase = 'outcome' and occurred_at >= %(since)s and {_ANSWERED_SQL})
               - max(occurred_at) filter (where phase = 'attempt')
           ) * 1000 as took_ms
    from lag_audit.usage_events
    where event_kind = 'proxy_usage' and correlation_id is not null
      and occurred_at >= %(since)s - interval '1 hour' and occurred_at < %(until)s
    group by correlation_id, model
) as requests
where took_ms >= 0
group by model
order by answers desc, model
limit %(limit)s
"""
        params = {
            "since": since,
            "until": until,
            "timeout": UPSTREAM_TIMEOUT,
            "limit": SUMMARY_MAX_ROWS,
        }
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, params)).fetchall()
        return {"rows": rows}

    async def last_used(self, kids: Sequence[str]) -> dict[str, datetime]:
        """When each of `kids` last served a proxy call: the occurred_at of its latest proxy
        outcome, for the kids that have one.

        An outcome whose result is auth_failure does not count. Its kid is only the one the
        refused request CLAIMED (routers/openai.py records it under that kid), so anyone who
        knew a kid could otherwise make the key look used. Lifecycle events are not use either.

        One statement: for each kid a LATERAL read of the (kid, occurred_at) index (V003),
        newest first, that stops at the first outcome that counts. No kids, no connection."""
        if not kids:
            return {}
        query = """
select asked.kid, latest.occurred_at
from unnest(%(kids)s::text[]) as asked(kid)
cross join lateral (
    select occurred_at
    from lag_audit.usage_events
    where kid = asked.kid
      and event_kind = 'proxy_usage' and phase = 'outcome'
      and result is distinct from 'auth_failure'
    order by occurred_at desc
    limit 1
) as latest
"""
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, {"kids": list(kids)})).fetchall()
        return {row["kid"]: row["occurred_at"] for row in rows}

    async def _bucket_rows(
        self,
        *,
        bucket: str,
        since: datetime,
        until: datetime,
        zone: ZoneInfo,
        select: str,
        where: list[str],
        params: dict[str, Any],
        group: str | None = None,
    ) -> tuple[list[datetime], list[dict[str, Any]]]:
        """The bucket starts of the period and the query's rows: one per bucket, or per
        bucket and `group` value (as `key`) when a group column is given.

        A grouped row also carries its key's `rank` over the whole period, ranked as
        summary() orders its rows -- most outcomes first, ties by key -- and in the same SQL,
        so a tie is broken by the database's collation on both reads, never by Python's
        code-point order on one of them."""
        # Computed before any connection: a period too long for its bucket, or one whose
        # buckets reach past the years a datetime holds, costs no query. The starts are kept
        # as the UTC instants the buckets are keyed by, so a start that has none (the first
        # local day of year 1 east of UTC begins in year 0 there) is refused here too.
        try:
            origin = local_midnight(since, zone)
            starts = [
                start.astimezone(UTC)
                for start in bucket_starts(bucket, since, until, zone, origin)
            ]
        except OverflowError:
            raise PeriodOutOfRangeError(bucket) from None
        conditions = ["occurred_at >= %(since)s", "occurred_at < %(until)s", *where]
        keyed = "" if group is None else f", {group} as key"
        # The key's outcomes over the period: its count in every bucket, summed per key.
        period_total = (
            "" if group is None else f", sum(count(*)) over (partition by {group}) as period_total"
        )
        query = (
            f"select {BUCKET_SQL[bucket]} as start{keyed}, {select}{period_total} "
            "from lag_audit.usage_events "
            f"where {' and '.join(conditions)} "
            f"group by {'1' if group is None else '1, 2'}"
        )
        if group is not None:
            # dense_rank: every row of one key gets that key's one rank.
            query = (
                "select by_bucket.*, dense_rank() over (order by period_total desc, key) as rank "
                f"from ({query}) as by_bucket"
            )
        bound = {"since": since, "until": until, "tz": zone.key, "origin": origin, **params}
        async with self.read_only_connection() as connection:
            rows = await (await connection.execute(query, bound)).fetchall()
        return starts, rows

    async def _bucketed(
        self,
        *,
        bucket: str,
        since: datetime,
        until: datetime,
        zone: ZoneInfo,
        select: str,
        where: list[str],
        params: dict[str, Any],
        zero: Mapping[str, int],
    ) -> list[dict[str, Any]]:
        starts, rows = await self._bucket_rows(
            bucket=bucket,
            since=since,
            until=until,
            zone=zone,
            select=select,
            where=where,
            params=params,
        )
        found = {row["start"]: {name: row[name] for name in zero} for row in rows}
        return fill_buckets(starts, found, zero, zone)

    async def timeseries(
        self,
        *,
        bucket: str,
        since: datetime,
        until: datetime,
        zone: ZoneInfo,
        kid: str | None = None,
        owner: str | None = None,
        group_by: str | None = None,
        top: int = TIMESERIES_TOP_DEFAULT,
    ) -> dict[str, Any]:
        """Proxy outcomes per bucket: requests, successes and tokens, counted as summary()
        counts them. With `group_by`, one series per leading key instead (fold_series);
        unlike summary(), a grouped read leaves out outcomes that have no such key."""
        filter_where, params = _filter_sql({"kid": kid, "owner": owner})
        where = ["event_kind = 'proxy_usage'", "phase = 'outcome'", *filter_where]
        select = (
            "count(*)::int as requests, "
            "count(*) filter (where result = 'success')::int as successes, "
            f"{_TOTAL_TOKENS_SQL} as total_tokens"
        )
        zero = {"requests": 0, "successes": 0, "total_tokens": 0}
        if group_by is None:
            points = await self._bucketed(
                bucket=bucket,
                since=since,
                until=until,
                zone=zone,
                select=select,
                where=where,
                params=params,
                zero=zero,
            )
            return {"bucket": bucket, "tz": zone.key, "points": points}
        column = TIMESERIES_GROUPS[group_by]
        starts, rows = await self._bucket_rows(
            bucket=bucket,
            since=since,
            until=until,
            zone=zone,
            select=select,
            where=[*where, f"{column} is not null"],
            params=params,
            group=column,
        )
        series = fold_series(
            starts,
            (
                (row["key"], row["rank"], row["start"], {name: row[name] for name in zero})
                for row in rows
            ),
            top,
            zero,
            zone,
        )
        return {
            "bucket": bucket,
            "tz": zone.key,
            "group_by": group_by,
            "top": top,
            "series": series,
        }

    async def histogram(
        self,
        *,
        bucket: str,
        since: datetime,
        until: datetime,
        zone: ZoneInfo,
        filters: Mapping[str, str | None],
    ) -> dict[str, Any]:
        """Events per bucket, under exactly the audit search's filters."""
        where, params = _filter_sql(filters)
        points = await self._bucketed(
            bucket=bucket,
            since=since,
            until=until,
            zone=zone,
            select="count(*)::int as count",
            where=where,
            params=params,
            zero={"count": 0},
        )
        return {"bucket": bucket, "tz": zone.key, "points": points}


def _event(row: dict[str, Any]) -> dict[str, Any]:
    event = dict(row)
    event["occurred_at"] = row["occurred_at"].isoformat()
    return event
