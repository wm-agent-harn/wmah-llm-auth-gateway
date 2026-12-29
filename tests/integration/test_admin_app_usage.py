"""The usage screen's table against a real PostgreSQL (#129): the summary by each of its
groupings, whose rows add up to the whole period, and how long each model takes to answer.
"""

from __future__ import annotations

import asyncio
import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row

from llm_auth_gateway.admin_app.audit_pg import SUMMARY_MAX_ROWS, TOTAL_TOKENS_MAX
from tests.integration.admin_app_harness import sign_in
from tests.integration.audit_pg_harness import seed_events

SUMMARY = "/api/usage/summary"
LATENCY = "/api/usage/latency"
GROUPINGS = ("kid", "owner", "team", "project", "model")
COUNTS = ("requests", "successes", "total_tokens")
START = datetime(2026, 10, 1, tzinfo=UTC)
END = START + timedelta(days=1)
PERIOD = {"since": START.isoformat(), "until": END.isoformat()}
FOLDED = 50


def _event(id_: str, at: datetime, **fields: Any) -> dict[str, Any]:
    return {"stream_entry_id": id_, "event_kind": "proxy_usage", "phase": "outcome",
            "occurred_at": at, "result": "success", **fields}


def _read(client: Any, path: str, **params: Any) -> Any:
    response = client.get(path, params={**PERIOD, **params})
    assert response.status_code == 200, response.text
    return response.json()


# --- the summary ----------------------------------------------------------------------------


def _seed_more_groups_than_rows(dsn: str) -> None:
    """In every grouping, FOLDED names more than the summary has rows for, each with two to
    four outcomes, and one outcome that has no name at all: fewer than any of them."""
    rows = [
        _event(
            f"{i}-{j}",
            START + timedelta(minutes=j),
            result=("upstream_timeout", "success", "provider_error", "success")[j],
            provider_usage={"total_tokens": i} if j else None,
            **{by: f"{by}-{i:03d}" for by in GROUPINGS},
        )
        for i in range(SUMMARY_MAX_ROWS + FOLDED)
        for j in range(2 + i % 3)
    ]
    names = {by: f"{by}-000" for by in GROUPINGS}
    rows += [
        _event("nameless", START, provider_usage={"total_tokens": 7}),
        # Not a proxy outcome, or outside the period: none of these counts.
        _event("attempt", START, phase="attempt", result=None, **names),
        _event("issue", START, event_kind="admin_lifecycle", phase=None, result=None, **names),
        _event("before", START - timedelta(seconds=1), **names),
        _event("after", END, **names),
    ]
    seed_events(dsn, rows)


def _counted(dsn: str) -> dict[str, int]:
    """The period's outcomes as PostgreSQL counts them with no grouping: what a total must be."""
    with psycopg.connect(dsn, row_factory=dict_row) as connection:
        row = connection.execute(
            "select count(*) as requests, count(*) filter (where result = 'success') as successes, "
            "sum((provider_usage->>'total_tokens')::bigint)::bigint as total_tokens "
            "from lag_audit.usage_events where event_kind = 'proxy_usage' and phase = 'outcome' "
            "and occurred_at >= %s and occurred_at < %s",
            (START, END),
        ).fetchone()
    assert row is not None
    return row


def _sum(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {name: sum(int(row[name]) for row in rows) for name in COUNTS}


@pytest.mark.parametrize("by", GROUPINGS)
def test_every_grouping_adds_up_to_the_periods_own_count(
    audit_admin, lag_audit_dsn, by: str
) -> None:
    _seed_more_groups_than_rows(lag_audit_dsn)

    body = _read(audit_admin, SUMMARY, by=by)

    assert list(body) == ["by", "rows", "other", "total"]
    *named, nameless = body["rows"]
    assert len(named) == SUMMARY_MAX_ROWS
    assert all(row["key"].startswith(f"{by}-") for row in named)
    # Behind every named group, the folded ones too, and still a row of its own.
    assert nameless == {"key": None, "requests": 1, "successes": 1, "total_tokens": 7}
    assert body["other"]["folded"] == FOLDED
    assert body["total"] == _sum([*body["rows"], body["other"]]) == _counted(lag_audit_dsn)


@pytest.mark.parametrize("by", GROUPINGS)
def test_a_summary_export_holds_the_folded_groups_and_the_nameless_one(
    audit_admin, lag_audit_dsn, by: str
) -> None:
    _seed_more_groups_than_rows(lag_audit_dsn)

    body = _read(audit_admin, SUMMARY, by=by)
    response = audit_admin.get(f"{SUMMARY}/export", params={**PERIOD, "by": by})

    assert response.status_code == 200, response.text
    assert f'filename="lag-usage-by-{by}_' in response.headers["content-disposition"]
    text = response.content.decode("utf-8-sig")
    *named, nameless = csv.DictReader(io.StringIO(text, newline=""))
    assert nameless == {"key": "", "requests": "1", "successes": "1", "total_tokens": "7"}
    assert len({row["key"] for row in named}) == len(named) == SUMMARY_MAX_ROWS + FOLDED
    listed, folded = named[:SUMMARY_MAX_ROWS], named[SUMMARY_MAX_ROWS:]
    assert [row["key"] for row in listed] == [row["key"] for row in body["rows"][:-1]]
    assert _sum(folded) == {name: body["other"][name] for name in COUNTS}
    assert _sum([*named, nameless]) == body["total"]


def test_requests_with_no_name_keep_their_place_and_nothing_folded_is_no_other(
    audit_admin, lag_audit_dsn
) -> None:
    outcomes = {"few": 1, "tied": 2, None: 2, "most": 3}
    seed_events(
        lag_audit_dsn,
        [
            _event(f"{team}-{n}", START, team=team, provider_usage={"total_tokens": 1})
            for team, count in outcomes.items()
            for n in range(count)
        ],
    )

    body = _read(audit_admin, SUMMARY, by="team")
    empty = _read(audit_admin, SUMMARY, by="team", since=(START - timedelta(days=1)).isoformat(),
                  until=START.isoformat())

    assert [(row["key"], row["requests"]) for row in body["rows"]] == [
        ("most", 3), ("tied", 2), (None, 2), ("few", 1)
    ]
    assert body["other"] is None
    assert body["total"] == {"requests": 8, "successes": 8, "total_tokens": 8}
    assert empty == {"by": "team", "rows": [], "other": None,
                     "total": {"requests": 0, "successes": 0, "total_tokens": 0}}


def test_the_model_a_refused_key_asked_for_is_no_models_row(audit_admin, lag_audit_dsn) -> None:
    refused = {"result": "auth_failure", "kid": "claimed"}
    seed_events(
        lag_audit_dsn,
        [
            _event("real", START, kid="k1", model="demo-small"),
            _event("made-up-1", START, model="made-up", **refused),
            _event("made-up-2", START, model="demo-small", **refused),
        ],
    )

    by_model, by_kid = (_read(audit_admin, SUMMARY, by=by) for by in ("model", "kid"))

    # Still counted, so every grouping has the same total.
    assert [(row["key"], row["requests"], row["successes"]) for row in by_model["rows"]] == [
        (None, 2, 0), ("demo-small", 1, 1)
    ]
    assert [(row["key"], row["requests"]) for row in by_kid["rows"]] == [("claimed", 2), ("k1", 1)]
    assert by_model["total"] == by_kid["total"]


def test_the_other_groups_and_the_total_stop_at_bigint_too(audit_admin, lag_audit_dsn) -> None:
    seed_events(
        lag_audit_dsn,
        [
            _event(f"{n}-0", START, kid=f"k{n:03d}",
                   provider_usage={"total_tokens": TOTAL_TOKENS_MAX})
            for n in range(SUMMARY_MAX_ROWS + 2)
        ],
    )

    body = _read(audit_admin, SUMMARY)

    assert body["other"]["folded"] == 2
    assert body["other"]["total_tokens"] == body["total"]["total_tokens"] == TOTAL_TOKENS_MAX


# --- response times -------------------------------------------------------------------------


def _call(
    id_: str, model: str, at: datetime, seconds: float, status: int | None = 200, **outcome: Any
) -> list[dict[str, Any]]:
    """A request's two events: its outcome at `at`, `seconds` after its attempt."""
    common = {"correlation_id": id_, "model": model}
    return [
        _event(f"{id_}-a", at - timedelta(seconds=seconds), phase="attempt", result=None, **common),
        _event(f"{id_}-o", at, provider_status_code=status, **common, **outcome),
    ]


def test_latency_is_the_time_between_attempt_and_outcome(audit_admin, lag_audit_dsn) -> None:
    at = START + timedelta(hours=1)
    seed_events(
        lag_audit_dsn,
        [
            *_call("two", "demo-small", at, 2),
            *_call("four", "demo-small", at, 4),
            # Refused or never reached: quick, and no answer of the model's.
            *_call("refused", "demo-small", at, 0.01, 401, result="provider_error"),
            *_call("bad-request", "demo-small", at, 0.01, 400, result="provider_error"),
            *_call("no-answer", "demo-small", at, 0.01, None, result="upstream_network_error"),
            _event("alone", at, correlation_id="alone", model="demo-small",
                   provider_status_code=200),
            # The clock was set back while it ran.
            *_call("clock", "demo-small", at, -1),
            # Waited for in full, so it counts.
            *_call("timeout", "demo-large", at, 60, None, result="upstream_timeout"),
            # A request is of the period it ends in: here the second of the three.
            *_call("before", "demo-early", START - timedelta(seconds=1), 9),
            *_call("early", "demo-early", START + timedelta(seconds=1), 600),
            *_call("late", "demo-early", END, 9),
        ],
    )

    assert _read(audit_admin, LATENCY) == {
        "rows": [
            {"model": "demo-small", "answers": 2, "p50_ms": 3000, "p95_ms": 3900},
            {"model": "demo-early", "answers": 1, "p50_ms": 600000, "p95_ms": 600000},
            {"model": "demo-large", "answers": 1, "p50_ms": 60000, "p95_ms": 60000},
        ]
    }


def test_latency_lists_as_many_models_as_the_summary_has_rows(audit_admin, lag_audit_dsn) -> None:
    calls = [
        _call(f"c{n}", f"demo-{n:03d}", START + timedelta(hours=1), 1)
        for n in range(SUMMARY_MAX_ROWS + 1)
    ]
    seed_events(lag_audit_dsn, [event for call in calls for event in call])

    rows = _read(audit_admin, LATENCY)["rows"]

    assert [row["model"] for row in rows] == [f"demo-{n:03d}" for n in range(SUMMARY_MAX_ROWS)]


def test_latency_takes_a_chart_reads_slot_and_the_summary_answers_without_one(
    audit_admin, lag_audit_dsn
) -> None:
    seed_events(lag_audit_dsn, _call("one", "demo-small", START, 1))
    audit_admin.app.state.chart_read_slots = asyncio.Semaphore(0)

    latency = audit_admin.get(LATENCY, params=PERIOD)

    assert (latency.status_code, latency.json()) == (503, {"error": "audit_reads_busy"})
    assert _read(audit_admin, SUMMARY, by="model")["total"]["requests"] == 1


def test_latency_refuses_a_bad_period_and_an_outage_as_the_other_reads_do(
    make_admin_client,
) -> None:
    client, _settings = make_admin_client(
        database_url="postgresql://wm_user:unused@127.0.0.1:1/wm_db"
    )
    sign_in(client)

    empty = client.get(LATENCY, params={"since": PERIOD["since"], "until": PERIOD["since"]})
    outage = client.get(LATENCY, params=PERIOD)

    assert (empty.status_code, empty.json()) == (400, {"error": "period_empty"})
    assert (outage.status_code, outage.json()) == (503, {"error": "audit_database_unavailable"})
