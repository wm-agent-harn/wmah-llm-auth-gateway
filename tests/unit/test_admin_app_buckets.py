"""The chart reads' buckets: the zone they are aligned in, their starts, and the zero fill.

Pure functions of audit_pg.py; the SQL side is proven against PostgreSQL in
tests/integration/test_admin_app_audit_pg.py.
"""

from __future__ import annotations

import ast
import asyncio
import operator
import re
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, get_args, get_origin
from zoneinfo import ZoneInfo

import pytest
from fastapi.routing import APIRoute

from llm_auth_gateway.admin_app.app import API_PREFIX, create_app
from llm_auth_gateway.admin_app.audit_pg import (
    BUCKET_SQL,
    FILTER_NAMES,
    HISTOGRAM_BUCKETS,
    MAX_BUCKETS,
    PG_ABBREVIATION_ZONES,
    TIMESERIES_GROUPS,
    USAGE_BUCKETS,
    AuditReader,
    BucketLimitError,
    PeriodOutOfRangeError,
    _known_time_zones,
    bucket_starts,
    fill_buckets,
    fold_series,
    local_midnight,
    resolve_time_zone,
)
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from llm_auth_gateway.vault import REISSUE_GRACE
from tests.conftest import ADMIN_PORT, SENTINEL_PEPPER, UNUSED_DSN, UNUSED_REDIS_URL

SEOUL = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")
TOKYO = ZoneInfo("Asia/Tokyo")


def _starts(bucket: str, since: datetime, until: datetime, zone: ZoneInfo) -> list[str]:
    origin = local_midnight(since, zone)
    return [start.isoformat() for start in bucket_starts(bucket, since, until, zone, origin)]


# UTC, an Area/Location name, and the Etc/GMT±H zone the UI sends for a whole-hour offset.
@pytest.mark.parametrize("name", ["Asia/Seoul", "UTC", "America/New_York", "Etc/GMT-9"])
def test_a_zone_of_the_tz_database_is_taken_by_its_name(name: str) -> None:
    assert resolve_time_zone(name).key == name


@pytest.mark.parametrize(
    "name",
    ["", "Seoul", "Asia", "localtime", "../../etc/passwd", "/usr/share/zoneinfo/UTC", "asia/seoul"],
)
def test_anything_else_is_refused(name: str) -> None:
    with pytest.raises(ValueError, match="unknown time zone"):
        resolve_time_zone(name)


# Bare zone names of this host's tz database that PostgreSQL reads as abbreviations first --
# one offset all year, where CET, EET, MET and WET keep DST -- so a summer day bucket would
# start an hour off the axis. UTC reads alike either way and stays taken (above).
@pytest.mark.parametrize("name", sorted(PG_ABBREVIATION_ZONES - {"UTC"}))
def test_a_bare_zone_name_postgresql_reads_as_an_abbreviation_is_refused(name: str) -> None:
    assert name in _known_time_zones()

    with pytest.raises(ValueError, match="unknown time zone"):
        resolve_time_zone(name)


# Bare names PostgreSQL does not read as abbreviations: zones on both sides, DST included.
@pytest.mark.parametrize("name", ["EST5EDT", "PST8PDT", "CST6CDT", "Japan", "Cuba"])
def test_any_other_bare_zone_name_is_taken(name: str) -> None:
    assert name not in PG_ABBREVIATION_ZONES

    assert resolve_time_zone(name).key == name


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


@pytest.mark.parametrize(
    ("zone", "since", "until", "days"),
    [
        # A fall-back at 01:00 repeats the hour after midnight, so midnight happens twice;
        # date_trunc takes the later one, after the change (fold=1).
        (
            ZoneInfo("Atlantic/Azores"),
            datetime(2026, 10, 24, 12, tzinfo=UTC),
            datetime(2026, 10, 26, 12, tzinfo=UTC),
            ["2026-10-24T00:00:00+00:00", "2026-10-25T00:00:00-01:00", "2026-10-26T00:00:00-01:00"],
        ),
        (
            ZoneInfo("America/Havana"),
            datetime(2026, 10, 31, 12, tzinfo=UTC),
            datetime(2026, 11, 2, 12, tzinfo=UTC),
            ["2026-10-31T00:00:00-04:00", "2026-11-01T00:00:00-05:00", "2026-11-02T00:00:00-05:00"],
        ),
        # A spring-forward at midnight skips it; date_trunc keeps the offset from before the
        # change (fold=0), so 00:00-03:00 is 01:00 on the clocks of that day.
        (
            ZoneInfo("America/Sao_Paulo"),
            datetime(2018, 11, 3, 12, tzinfo=UTC),
            datetime(2018, 11, 5, 12, tzinfo=UTC),
            ["2018-11-03T00:00:00-03:00", "2018-11-04T00:00:00-03:00", "2018-11-05T00:00:00-02:00"],
        ),
    ],
    ids=["azores-fall-back", "havana-fall-back", "sao-paulo-spring-forward"],
)
def test_a_midnight_a_dst_change_repeats_or_skips_is_read_as_postgresql_reads_it(
    zone: ZoneInfo, since: datetime, until: datetime, days: list[str]
) -> None:
    # The first is local_midnight's (the floor of `since`), the others _next_start's.
    assert _starts("day", since, until, zone) == days
    # Directly too: the floor of the change's own day, which origins the 6-hour buckets.
    change_day = until - timedelta(days=1)
    assert local_midnight(change_day, zone).isoformat() == days[1]


def test_more_buckets_than_the_cap_are_refused_and_the_cap_itself_is_served() -> None:
    since = datetime(2026, 11, 1, tzinfo=SEOUL)

    assert len(_starts("hour", since, since + timedelta(hours=MAX_BUCKETS), SEOUL)) == MAX_BUCKETS
    with pytest.raises(BucketLimitError):
        _starts("hour", since, since + timedelta(hours=MAX_BUCKETS + 1), SEOUL)


# Year 1 in UTC is year 0 in New York; the last day of 9999 in UTC reaches 10000 in Seoul.
FIRST_DAY = (datetime(1, 1, 1, tzinfo=UTC), datetime(1, 1, 2, tzinfo=UTC), NEW_YORK)
LAST_DAY = (datetime(9999, 12, 31, tzinfo=UTC), datetime(9999, 12, 31, 23, 59, tzinfo=UTC), SEOUL)
# Year 1 in Tokyo, but its first local midnight is still year 0 in UTC.
FIRST_DAY_EAST = (datetime(1, 1, 1, tzinfo=UTC), datetime(1, 1, 2, tzinfo=UTC), TOKYO)


def _chart_reads(bucket: str, since: datetime, until: datetime, zone: ZoneInfo):
    """Every chart read that takes `bucket`, each as a call that starts it. The DSN is never
    connected to: the refusal comes before any connection is opened."""
    reader = AuditReader(UNUSED_DSN)
    period = {"bucket": bucket, "since": since, "until": until, "zone": zone}
    reads = [lambda: reader.histogram(**period, filters={})]
    if bucket in USAGE_BUCKETS:
        reads += [
            lambda: reader.timeseries(**period),
            lambda: reader.timeseries(**period, group_by="kid"),
        ]
    return reads


@pytest.mark.parametrize(
    "period", [FIRST_DAY, FIRST_DAY_EAST, LAST_DAY], ids=["year-1", "year-1-east", "year-9999"]
)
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


def _row(key: str, rank: int, hour: int, requests: int, successes: int = 0):
    # As PostgreSQL returns it: the key's rank over the period, the bucket start in UTC.
    start = datetime(2026, 12, 3, hour, 0, tzinfo=SEOUL).astimezone(UTC)
    return key, rank, start, {"requests": requests, "successes": successes}


def test_the_keys_ranked_first_lead_in_order_and_the_rest_fold_into_other() -> None:
    rows = [
        _row("a", 3, 9, 1), _row("a", 3, 10, 1),  # 2
        _row("b", 1, 9, 5, 5),  # 5
        _row("c", 2, 10, 3),  # 3
        _row("d", 4, 9, 1), _row("e", 5, 10, 1, 1),  # 1 each, folded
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


def test_the_order_is_the_rank_the_query_gave_never_the_keys_own() -> None:
    # A tie in requests is the database's to break (its collation, as the summary's): here it
    # ranked "zeta" before "alpha", and neither code-point nor any other key order overrides it.
    rows = [_row("zeta", 1, 9, 2), _row("alpha", 2, 9, 2), _row("mid", 3, 9, 1)]

    series = fold_series(_hours(1), rows, 2, ZERO, SEOUL)

    assert [item["key"] for item in series] == ["zeta", "alpha", None]
    assert series[-1]["folded"] == 1
    mixed = fold_series(_hours(1), [_row("kB", 2, 9, 2), _row("ka", 1, 9, 2)], 2, ZERO, SEOUL)
    assert [item["key"] for item in mixed] == ["ka", "kB"]


def test_no_other_series_when_every_key_leads_and_none_at_all_without_rows() -> None:
    rows = [_row("a", 2, 9, 1), _row("b", 1, 10, 2)]

    series = fold_series(_hours(2), rows, 3, ZERO, SEOUL)

    assert [item["key"] for item in series] == ["b", "a"]
    assert all(item["other"] is False for item in series)
    assert fold_series(_hours(2), [], 3, ZERO, SEOUL) == []


def test_every_series_has_every_bucket_and_they_add_up_to_the_rows() -> None:
    rows = [_row(key, 7 - index, 9 + index % 3, index + 1) for index, key in enumerate("abcdefg")]

    series = fold_series(_hours(3), rows, 3, ZERO, SEOUL)

    assert all(len(item["points"]) == 3 for item in series)
    total = sum(point["requests"] for item in series for point in item["points"])
    assert total == sum(counts["requests"] for _key, _rank, _start, counts in rows)


def test_a_start_only_one_key_has_is_in_every_series_so_all_share_one_axis() -> None:
    # 09:30 starts no hour: a bucket the query found that the axis did not predict.
    stray = datetime(2026, 12, 3, 9, 30, tzinfo=SEOUL).astimezone(UTC)
    rows = [
        _row("a", 1, 9, 3), ("a", 1, stray, {"requests": 1, "successes": 0}),  # 4
        _row("b", 2, 10, 2),  # 2
        _row("c", 3, 9, 1),  # 1, folded
    ]

    series = fold_series(_hours(2), rows, 2, ZERO, SEOUL)

    assert [item["key"] for item in series] == ["a", "b", None]
    for item in series:
        assert [point["start"] for point in item["points"]] == [
            "2026-12-03T09:00:00+09:00",
            "2026-12-03T09:30:00+09:00",
            "2026-12-03T10:00:00+09:00",
        ], item["key"]
    assert [[point["requests"] for point in item["points"]] for item in series] == [
        [3, 1, 0],
        [0, 0, 2],
        [1, 0, 0],
    ]


# --- the bucket sets: one source each -------------------------------------------------------

# An app built only for its routes needs an operator; formatting one is a scrypt run.
OPERATOR = format_operator("alice", "alice-password-for-unit-tests")


def _route(ui_dist: Path, path: str) -> APIRoute:
    app = create_app(
        AdminAppSettings(
            operators=OPERATOR,
            secret_pepper=SENTINEL_PEPPER,
            redis_url=UNUSED_REDIS_URL,
            database_url=UNUSED_DSN,
            ui_dist=ui_dist,
            port=ADMIN_PORT,
        )
    )
    (route,) = [r for r in app.routes if isinstance(r, APIRoute) and r.path == path]
    return route


def _bucket_values(ui_dist: Path, path: str) -> set[str]:
    """The values the route's `bucket` query parameter is typed to take."""
    (field,) = [f for f in _route(ui_dist, path).dependant.query_params if f.name == "bucket"]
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


# What each of the two audit reads takes besides the search filters.
AUDIT_SEARCH_OWN_PARAMS = {"since", "until", "limit", "cursor"}
AUDIT_HISTOGRAM_OWN_PARAMS = {"since", "until", "bucket", "tz"}


def test_the_histogram_takes_exactly_the_searchs_filters(tmp_path: Path) -> None:
    # A filter the search gains and the histogram lacks would be dropped without an error:
    # the histogram reads its filters with .get().
    (tmp_path / "index.html").write_text("<!doctype html>")

    def query_names(path: str) -> set[str]:
        return {field.name for field in _route(tmp_path, path).dependant.query_params}

    search = query_names(f"{API_PREFIX}/audit") - AUDIT_SEARCH_OWN_PARAMS
    histogram = query_names(f"{API_PREFIX}/audit/histogram") - AUDIT_HISTOGRAM_OWN_PARAMS

    assert search == histogram == set(FILTER_NAMES)


def _literal_values(annotation: Any) -> set[str]:
    """Every value the Literals in `annotation` -- alone or in a union, `| None` among them --
    admit."""
    if get_origin(annotation) is Literal:
        return set(get_args(annotation))
    return {value for arg in get_args(annotation) for value in _literal_values(arg)}


def test_the_timeseries_route_takes_exactly_the_groups_it_can_group_by(tmp_path: Path) -> None:
    # A group the route took and TIMESERIES_GROUPS lacked would be a KeyError, a 500; one
    # TIMESERIES_GROUPS gained and the route did not take would be refused as a 422.
    (tmp_path / "index.html").write_text("<!doctype html>")
    route = _route(tmp_path, f"{API_PREFIX}/usage/timeseries")
    (field,) = [f for f in route.dependant.query_params if f.name == "group_by"]

    assert TIMESERIES_GROUPS
    assert _literal_values(field.field_info.annotation) == set(TIMESERIES_GROUPS)
    assert field.field_info.is_required() is False


def test_every_bucket_has_its_sql_and_no_sql_lacks_a_bucket() -> None:
    assert set(BUCKET_SQL) == set(HISTOGRAM_BUCKETS) | set(USAGE_BUCKETS)


# --- the admin UI's copy of the bucket cap --------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]
# Read, never written: the UI's copy of MAX_BUCKETS, which picks a coarser bucket (or no
# chart) before a read the backend would refuse.
UI_CONSTANTS = REPO_ROOT / "admin-ui" / "src" / "lib" / "constants.ts"
UI_MAX_CHART_BUCKETS = re.compile(r"^export const MAX_CHART_BUCKETS = (.+?);?$", re.MULTILINE)
# Its copy of REISSUE_GRACE, which the reissue dialog promises the operator.
UI_REISSUE_GRACE_HOURS = re.compile(r"^export const REISSUE_GRACE_HOURS = (\d+);?$", re.MULTILINE)
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


def _integer_arithmetic(text: str) -> int:
    """`text` as integer literals joined by +, - and * (`31 * 24`): parsed and folded here,
    never run as code. Anything else -- a name, a call, another operator -- is refused."""

    def fold(node: ast.expr) -> int:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
            return _ARITHMETIC[type(node.op)](fold(node.left), fold(node.right))
        raise ValueError(f"not integer arithmetic: {ast.unparse(node)}")

    return fold(ast.parse(text.strip(), mode="eval").body)


def test_the_uis_chart_bucket_cap_is_the_backends() -> None:
    match = UI_MAX_CHART_BUCKETS.search(UI_CONSTANTS.read_text(encoding="utf-8"))

    assert match, f"{UI_CONSTANTS} no longer exports MAX_CHART_BUCKETS"
    assert _integer_arithmetic(match.group(1)) == MAX_BUCKETS


def test_the_hours_the_ui_says_a_replaced_key_is_kept_are_the_vaults() -> None:
    match = UI_REISSUE_GRACE_HOURS.search(UI_CONSTANTS.read_text(encoding="utf-8"))

    assert match, f"{UI_CONSTANTS} no longer exports REISSUE_GRACE_HOURS"
    assert timedelta(hours=int(match.group(1))) == REISSUE_GRACE


@pytest.mark.parametrize("text", ["MAX_BUCKETS", "31 * days()", "2 ** 10", "31 * 24.0", "'744'"])
def test_the_cap_is_read_only_from_integer_arithmetic(text: str) -> None:
    assert _integer_arithmetic("31 * 24") == 744
    with pytest.raises(ValueError, match="not integer arithmetic"):
        _integer_arithmetic(text)


# --- the tz database the zone check and the axis read ---------------------------------------

REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9._-]+")


def test_the_admin_extra_brings_its_own_tz_database() -> None:
    # zoneinfo reads the host's tz database and falls back to the tzdata package; a host
    # without one (a slim image, Windows) would otherwise refuse every zone as unknown.
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    admin = pyproject["project"]["optional-dependencies"]["admin"]
    names = set()
    for requirement in admin:
        match = REQUIREMENT_NAME.match(requirement)
        assert match, requirement
        names.add(match.group(0).lower())

    assert "tzdata" in names
