"""The chart reads' buckets: the zone they are aligned in, their starts, and the zero fill.

Pure functions of audit_pg.py; the SQL side is proven against PostgreSQL in
tests/integration/test_admin_app_audit_pg.py.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import get_args
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute

from llm_auth_gateway.admin_app.app import API_PREFIX, create_app
from llm_auth_gateway.admin_app.audit_pg import (
    BUCKET_SQL,
    HISTOGRAM_BUCKETS,
    MAX_BUCKETS,
    USAGE_BUCKETS,
    AuditReader,
    BucketLimitError,
    PeriodOutOfRangeError,
    bucket_starts,
    fill_buckets,
    fold_series,
    local_midnight,
    resolve_time_zone,
)
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings

SEOUL = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")


def _starts(bucket: str, since: datetime, until: datetime, zone: ZoneInfo) -> list[str]:
    origin = local_midnight(since, zone)
    return [start.isoformat() for start in bucket_starts(bucket, since, until, zone, origin)]


@pytest.mark.parametrize("name", ["Asia/Seoul", "UTC", "America/New_York"])
def test_a_zone_of_the_tz_database_is_taken_by_its_name(name: str) -> None:
    assert resolve_time_zone(name).key == name


@pytest.mark.parametrize(
    "name",
    ["", "Seoul", "Asia", "localtime", "../../etc/passwd", "/usr/share/zoneinfo/UTC", "asia/seoul"],
)
def test_anything_else_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="unknown time zone"):
        resolve_time_zone(name)


def test_hours_are_aligned_on_the_operators_clock() -> None:
    since = datetime(2026, 12, 3, 0, 30, tzinfo=UTC)  # 09:30 in Seoul
    until = datetime(2026, 12, 3, 3, 10, tzinfo=UTC)

    assert _starts("hour", since, until, SEOUL) == [
        "2026-12-03T09:00:00+09:00",
        "2026-12-03T10:00:00+09:00",
        "2026-12-03T11:00:00+09:00",
        "2026-12-03T12:00:00+09:00",
    ]


def test_days_start_at_local_midnight_not_utc_midnight() -> None:
    since = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)  # 1 Dec 05:00 in Seoul
    until = datetime(2026, 12, 3, 16, 0, tzinfo=UTC)  # 4 Dec 01:00 in Seoul

    assert _starts("day", since, until, SEOUL) == [
        "2026-12-01T00:00:00+09:00",
        "2026-12-02T00:00:00+09:00",
        "2026-12-03T00:00:00+09:00",
        "2026-12-04T00:00:00+09:00",
    ]


def test_six_hours_count_from_the_local_midnight_of_since() -> None:
    since = datetime(2026, 12, 3, 5, 0, tzinfo=SEOUL)
    until = datetime(2026, 12, 3, 19, 0, tzinfo=SEOUL)

    assert _starts("6h", since, until, SEOUL) == [
        "2026-12-03T00:00:00+09:00",
        "2026-12-03T06:00:00+09:00",
        "2026-12-03T12:00:00+09:00",
        "2026-12-03T18:00:00+09:00",
    ]


def test_a_dst_change_keeps_every_hour_and_gives_the_long_day_one_bucket() -> None:
    # 1 Nov 2026, New York falls back at 02:00 EDT: 01:00 happens twice.
    since = datetime(2026, 11, 1, 4, 30, tzinfo=UTC)  # 00:30 EDT
    until = datetime(2026, 11, 1, 7, 30, tzinfo=UTC)
    assert _starts("hour", since, until, NEW_YORK) == [
        "2026-11-01T00:00:00-04:00",
        "2026-11-01T01:00:00-04:00",
        "2026-11-01T01:00:00-05:00",
        "2026-11-01T02:00:00-05:00",
    ]

    days = _starts(
        "day",
        datetime(2026, 10, 31, 12, tzinfo=NEW_YORK),
        datetime(2026, 11, 2, 12, tzinfo=NEW_YORK),
        NEW_YORK,
    )
    assert days == [
        "2026-10-31T00:00:00-04:00",
        "2026-11-01T00:00:00-04:00",
        "2026-11-02T00:00:00-05:00",
    ]


def test_more_buckets_than_the_cap_are_refused_and_the_cap_itself_is_served() -> None:
    since = datetime(2026, 11, 1, tzinfo=SEOUL)

    assert len(_starts("hour", since, since + timedelta(hours=MAX_BUCKETS), SEOUL)) == MAX_BUCKETS
    with pytest.raises(BucketLimitError):
        _starts("hour", since, since + timedelta(hours=MAX_BUCKETS + 1), SEOUL)


# Year 1 in UTC is year 0 in New York; the last day of 9999 in UTC reaches 10000 in Seoul.
FIRST_DAY = (datetime(1, 1, 1, tzinfo=UTC), datetime(1, 1, 2, tzinfo=UTC), NEW_YORK)
LAST_DAY = (datetime(9999, 12, 31, tzinfo=UTC), datetime(9999, 12, 31, 23, 59, tzinfo=UTC), SEOUL)
# Never connected to: the refusal comes before any connection is opened.
UNREACHABLE_DSN = "postgresql://nobody@127.0.0.1:1/none"


def _chart_reads(bucket: str, since: datetime, until: datetime, zone: ZoneInfo):
    """Every chart read that takes `bucket`, each as a call that starts it."""
    reader = AuditReader(UNREACHABLE_DSN)
    period = {"bucket": bucket, "since": since, "until": until, "zone": zone}
    reads = [lambda: reader.histogram(**period, filters={})]
    if bucket in USAGE_BUCKETS:
        reads += [
            lambda: reader.timeseries(**period),
            lambda: reader.timeseries(**period, group_by="kid"),
        ]
    return reads


@pytest.mark.parametrize("period", [FIRST_DAY, LAST_DAY], ids=["year-1", "year-9999"])
@pytest.mark.parametrize("bucket", HISTOGRAM_BUCKETS)
def test_a_bucket_past_the_years_a_datetime_holds_is_refused_before_any_query(
    bucket: str, period: tuple[datetime, datetime, ZoneInfo]
) -> None:
    since, until, zone = period
    for read in _chart_reads(bucket, since, until, zone):
        with pytest.raises(PeriodOutOfRangeError):
            asyncio.run(read())


def test_empty_buckets_are_zeros_and_found_ones_meet_their_start_across_offsets() -> None:
    since = datetime(2026, 12, 3, 9, 0, tzinfo=SEOUL)
    starts = bucket_starts("hour", since, since + timedelta(hours=3), SEOUL, since)
    # What PostgreSQL returns: the same instants, in the session's zone (here UTC).
    found = {datetime(2026, 12, 3, 1, 0, tzinfo=UTC): {"count": 4}}

    assert fill_buckets(starts, found, {"count": 0}, SEOUL) == [
        {"start": "2026-12-03T09:00:00+09:00", "count": 0},
        {"start": "2026-12-03T10:00:00+09:00", "count": 4},
        {"start": "2026-12-03T11:00:00+09:00", "count": 0},
    ]


def test_a_bucket_the_query_found_but_the_axis_did_not_predict_is_kept() -> None:
    since = datetime(2026, 12, 3, 9, 0, tzinfo=SEOUL)
    starts = bucket_starts("hour", since, since + timedelta(hours=1), SEOUL, since)
    stray = datetime(2026, 12, 3, 0, 30, tzinfo=UTC)

    points = fill_buckets(
        starts, {stray: {"requests": 2}}, {"requests": 0, "successes": 0}, SEOUL
    )

    assert points == [
        {"start": "2026-12-03T09:00:00+09:00", "requests": 0, "successes": 0},
        {"start": "2026-12-03T09:30:00+09:00", "requests": 2, "successes": 0},
    ]


# --- per-key series: the leading keys, then the rest folded into one ------------------------

ZERO = {"requests": 0, "successes": 0}


def _hours(count: int) -> list[datetime]:
    since = datetime(2026, 12, 3, 9, 0, tzinfo=SEOUL)
    return bucket_starts("hour", since, since + timedelta(hours=count), SEOUL, since)


def _row(key: str, hour: int, requests: int, successes: int = 0):
    # As PostgreSQL returns it: the bucket start in UTC.
    start = datetime(2026, 12, 3, hour, 0, tzinfo=SEOUL).astimezone(UTC)
    return key, start, {"requests": requests, "successes": successes}


def test_the_keys_with_most_requests_lead_in_order_and_the_rest_fold_into_other() -> None:
    rows = [
        _row("a", 9, 1), _row("a", 10, 1),  # 2
        _row("b", 9, 5, 5),  # 5
        _row("c", 10, 3),  # 3
        _row("d", 9, 1), _row("e", 10, 1, 1),  # 1 each, folded
    ]

    series = fold_series(_hours(2), rows, 3, ZERO, SEOUL)

    assert [(item["key"], item["other"]) for item in series] == [
        ("b", False), ("c", False), ("a", False), (None, True),
    ]
    assert series[-1]["folded"] == 2
    assert [point["requests"] for point in series[0]["points"]] == [5, 0]
    assert series[-1]["points"] == [
        {"start": "2026-12-03T09:00:00+09:00", "requests": 1, "successes": 0},
        {"start": "2026-12-03T10:00:00+09:00", "requests": 1, "successes": 1},
    ]


def test_a_tie_in_requests_is_ordered_by_key_as_the_summary_orders_it() -> None:
    rows = [_row("zeta", 9, 2), _row("alpha", 9, 2), _row("mid", 9, 1)]

    series = fold_series(_hours(1), rows, 2, ZERO, SEOUL)

    assert [item["key"] for item in series] == ["alpha", "zeta", None]
    assert series[-1]["folded"] == 1


def test_no_other_series_when_every_key_leads_and_none_at_all_without_rows() -> None:
    rows = [_row("a", 9, 1), _row("b", 10, 2)]

    series = fold_series(_hours(2), rows, 3, ZERO, SEOUL)

    assert [item["key"] for item in series] == ["b", "a"]
    assert all(item["other"] is False for item in series)
    assert fold_series(_hours(2), [], 3, ZERO, SEOUL) == []


def test_every_series_has_every_bucket_and_they_add_up_to_the_rows() -> None:
    rows = [_row(key, 9 + index % 3, index + 1) for index, key in enumerate("abcdefg")]

    series = fold_series(_hours(3), rows, 3, ZERO, SEOUL)

    assert all(len(item["points"]) == 3 for item in series)
    total = sum(point["requests"] for item in series for point in item["points"])
    assert total == sum(counts["requests"] for _key, _start, counts in rows)


# --- the bucket sets: one source each -------------------------------------------------------


def _bucket_values(ui_dist: Path, path: str) -> set[str]:
    """The values the route's `bucket` query parameter is typed to take."""
    app = create_app(
        AdminAppSettings(
            operators=format_operator("alice", "alice-password-long"),
            secret_pepper="pepper-sentinel-value-for-hmac",
            redis_url="redis://127.0.0.1:6379/0",
            database_url="postgresql://wm_user:x@127.0.0.1:5432/wm_db",
            ui_dist=ui_dist,
            port=18006,
        )
    )
    (route,) = [r for r in app.routes if isinstance(r, APIRoute) and r.path == path]
    (field,) = [f for f in route.dependant.query_params if f.name == "bucket"]
    return set(get_args(field.field_info.annotation))


@pytest.mark.parametrize(
    ("path", "buckets"),
    [
        (f"{API_PREFIX}/audit/histogram", HISTOGRAM_BUCKETS),
        (f"{API_PREFIX}/usage/timeseries", USAGE_BUCKETS),
    ],
)
def test_each_chart_route_takes_exactly_its_bucket_set(
    tmp_path: Path, path: str, buckets: tuple[str, ...]
) -> None:
    (tmp_path / "index.html").write_text("<!doctype html>")

    assert buckets
    assert _bucket_values(tmp_path, path) == set(buckets)


def test_every_bucket_has_its_sql_and_no_sql_lacks_a_bucket() -> None:
    assert set(BUCKET_SQL) == set(HISTOGRAM_BUCKETS) | set(USAGE_BUCKETS)
