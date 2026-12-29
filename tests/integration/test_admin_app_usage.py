"""The usage screen's table against a real PostgreSQL (#129): the summary by each of its
groupings, whose rows add up to the whole period, what it cost at the prices of the model table,
and how long each model takes to answer.

Every amount expected here is worked out by hand, in the comment beside it.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row
from redis import Redis

from llm_auth_gateway.admin_app.audit_pg import SUMMARY_MAX_ROWS, TOTAL_TOKENS_MAX
from llm_auth_gateway.wire_json import read_json
from tests import usage_tokens
from tests.integration.admin_app_harness import csrf, sign_in
from tests.integration.audit_pg_harness import seed_events

SUMMARY = "/api/usage/summary"
LATENCY = "/api/usage/latency"
GROUPINGS = ("kid", "owner", "team", "project", "model")
COUNTS = ("requests", "successes", "total_tokens")
START = datetime(2026, 10, 1, tzinfo=UTC)
END = START + timedelta(days=1)
PERIOD = {"since": START.isoformat(), "until": END.isoformat()}
FOLDED = 50
# A group none of whose requests was answered with tokens, or should have been.
NOTHING_TO_PRICE = {"cost": [], "unpriced_requests": 0, "unmeasured_requests": 0}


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


def _export(client: Any, by: str) -> list[dict[str, str]]:
    response = client.get(f"{SUMMARY}/export", params={**PERIOD, "by": by})
    assert response.status_code == 200, response.text
    assert f'filename="lag-usage-by-{by}_' in response.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))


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
    assert nameless == {"key": None, "requests": 1, "successes": 1, "total_tokens": 7,
                        **NOTHING_TO_PRICE}
    assert body["other"]["folded"] == FOLDED
    assert _sum([body["total"]]) == _sum([*body["rows"], body["other"]]) == _counted(lag_audit_dsn)


@pytest.mark.parametrize("by", GROUPINGS)
def test_a_summary_export_holds_the_folded_groups_and_the_nameless_one(
    audit_admin, lag_audit_dsn, by: str
) -> None:
    _seed_more_groups_than_rows(lag_audit_dsn)

    body = _read(audit_admin, SUMMARY, by=by)
    *named, nameless = _export(audit_admin, by)

    assert nameless == {"key": "", "requests": "1", "successes": "1", "total_tokens": "7",
                        "unpriced_requests": "0", "unmeasured_requests": "0"}
    assert len({row["key"] for row in named}) == len(named) == SUMMARY_MAX_ROWS + FOLDED
    listed, folded = named[:SUMMARY_MAX_ROWS], named[SUMMARY_MAX_ROWS:]
    assert [row["key"] for row in listed] == [row["key"] for row in body["rows"][:-1]]
    assert _sum(folded) == {name: body["other"][name] for name in COUNTS}
    assert _sum([*named, nameless]) == _sum([body["total"]])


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
    assert _sum([body["total"]]) == {"requests": 8, "successes": 8, "total_tokens": 8}
    assert empty == {"by": "team", "rows": [], "other": None,
                     "total": {"requests": 0, "successes": 0, "total_tokens": 0,
                               **NOTHING_TO_PRICE}}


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


def test_a_fraction_of_a_token_is_dropped_so_every_grouping_adds_up(
    audit_admin, lag_audit_dsn
) -> None:
    seed_events(
        lag_audit_dsn,
        [
            _event(str(n), START, kid="k1", team=f"team-{n}",
                   provider_usage={"total_tokens": 1.75})
            for n in range(4)
        ],
    )

    by_kid, by_team = (_read(audit_admin, SUMMARY, by=by) for by in ("kid", "team"))
    trend = _read(audit_admin, "/api/usage/timeseries", bucket="day", tz="UTC")

    # Four of 1: as one sum they would be 7, and rounded one by one 8.
    assert [row["total_tokens"] for row in by_kid["rows"]] == [4]
    assert [row["total_tokens"] for row in by_team["rows"]] == [1, 1, 1, 1]
    assert by_kid["total"]["total_tokens"] == by_team["total"]["total_tokens"] == 4
    assert [point["total_tokens"] for point in trend["points"]] == [4]


# --- what it cost ---------------------------------------------------------------------------

USD = {
    "effective_from": "2026-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "cache_write_per_1m": "1.25",
    "output_per_1m": "4.00",
}
KRW = {
    "effective_from": "2026-01-01",
    "currency": "KRW",
    "input_per_1m": "1000",
    "cached_input_per_1m": "100",
    "cache_write_per_1m": "1250",
    "output_per_1m": "4000",
}
NO_WRITE_PRICE = {name: value for name, value in USD.items() if name != "cache_write_per_1m"}
FREE = USD | {"input_per_1m": "0", "cached_input_per_1m": "0", "output_per_1m": "0"}
# USD: 500 * 1.00 + 300 * 0.10 + 200 * 1.25 + 50 * 4.00 = 980, so 0.00098
# KRW: 500 * 1000 + 300 * 100 + 200 * 1250 + 50 * 4000 = 980,000, so 0.98
WROTE = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
         "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 200}}
# USD: 700 * 1.00 + 300 * 0.10 + 50 * 4.00 = 930, so 0.00093
READ = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050,
        "prompt_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 0}}


@pytest.fixture
def store_models(raw_redis: Redis, redis_key_prefix: str):
    """Put models into the table as Redis holds them: each a list of prices, or raw text."""

    def store(
        models: dict[str, list[dict[str, str]] | str], stopped: tuple[str, ...] = ()
    ) -> None:
        entries = {
            name: prices if isinstance(prices, str) else json.dumps(
                {"name": name, "provider": "azure", "provider_model": f"{name}-eu",
                 "prices": prices, "offered": name not in stopped, "features": None,
                 "revision": 1}
            )
            for name, prices in models.items()
        }
        raw_redis.hset(f"{redis_key_prefix}:models", mapping=entries)

    return store


def _answered(
    id_: str, usage: Any, at: datetime = START, status: int | None = 200, **fields: Any
) -> dict[str, Any]:
    return _event(id_, at, provider_usage=usage, provider_status_code=status, **fields)


def _priced(**amounts: str) -> dict[str, Any]:
    return NOTHING_TO_PRICE | {
        "cost": [{"currency": currency, "amount": amount} for currency, amount in amounts.items()]
    }


def _money(group: dict[str, Any]) -> dict[str, Any]:
    return {name: group[name] for name in NOTHING_TO_PRICE}


def _seed_priced_groups(dsn: str, store_models: Any) -> None:
    """Again more names than rows in every grouping, two requests each, so that the first
    SUMMARY_MAX_ROWS are listed. Those at the start of the list and of the fold are special:
    a won price, no price, no price for the cache write one of the two needs, and a timeout."""
    models: dict[str, Any] = {}
    rows = []
    for i in range(SUMMARY_MAX_ROWS + FOLDED):
        special = i % SUMMARY_MAX_ROWS
        prices = {0: [KRW], 1: None, 2: [NO_WRITE_PRICE]}.get(special, [USD])
        if prices is not None:
            models[f"model-{i:03d}"] = prices
        names = {by: f"{by}-{i:03d}" for by in GROUPINGS}
        rows += [
            _answered(f"{i}-first", WROTE, **names),
            _answered(f"{i}-second", None, status=None, **names | {"result": "upstream_timeout"})
            if special == 3
            else _answered(f"{i}-second", READ if special == 2 else WROTE, **names),
        ]
    rows.append(_answered("nameless", WROTE))
    store_models(models)
    seed_events(dsn, rows)


@pytest.mark.parametrize("by", GROUPINGS)
def test_the_total_cost_is_the_amount_worked_out_by_hand(
    audit_admin, lag_audit_dsn, store_models, by: str
) -> None:
    _seed_priced_groups(lag_audit_dsn, store_models)

    body = _read(audit_admin, SUMMARY, by=by)

    *named, nameless = [_money(row) for row in body["rows"]]
    assert [row["key"] for row in body["rows"][:5]] == [f"{by}-{i:03d}" for i in range(5)]
    assert named[:5] == [
        _priced(KRW="1.96"),  # 2 * 0.98
        NOTHING_TO_PRICE | {"unpriced_requests": 2},
        _priced(USD="0.00093") | {"unpriced_requests": 1},
        _priced(USD="0.00098") | {"unmeasured_requests": 1},
        _priced(USD="0.00196"),  # 2 * 0.00098
    ]
    assert named[5:] == [_priced(USD="0.00196")] * 195
    assert nameless == NOTHING_TO_PRICE | {"unpriced_requests": 1}
    assert body["other"]["folded"] == FOLDED
    # Folded are 46 * 0.00196 = 0.09016, 0.00093 and 0.00098.
    assert _money(body["other"]) == {
        "cost": [{"currency": "KRW", "amount": "1.96"}, {"currency": "USD", "amount": "0.09207"}],
        "unpriced_requests": 3,
        "unmeasured_requests": 1,
    }
    # 242 * 0.00196 = 0.47432, 2 * 0.00093 and 2 * 0.00098.
    assert _money(body["total"]) == {
        "cost": [{"currency": "KRW", "amount": "3.92"}, {"currency": "USD", "amount": "0.47814"}],
        "unpriced_requests": 7,
        "unmeasured_requests": 2,
    }


def test_a_summary_export_adds_up_to_the_cost_and_leaves_an_unknown_amount_empty(
    audit_admin, lag_audit_dsn, store_models
) -> None:
    _seed_priced_groups(lag_audit_dsn, store_models)

    rows = _export(audit_admin, "project")

    assert list(rows[0]) == [
        "key", *COUNTS, "unpriced_requests", "unmeasured_requests", "cost_KRW", "cost_USD"
    ]
    assert [list(row.values())[4:] for row in (*rows[:5], rows[-1])] == [
        ["0", "0", "1.96", ""],
        ["2", "0", "", ""],
        ["1", "0", "", "0.00093"],
        ["0", "1", "", "0.00098"],
        ["0", "0", "", "0.00196"],
        ["1", "0", "", ""],
    ]
    assert len(rows) == SUMMARY_MAX_ROWS + FOLDED + 1
    sums = {name: sum(Decimal(row[name] or 0) for row in rows) for name in list(rows[0])[4:]}
    # As in the total above.
    assert sums == {"unpriced_requests": 7, "unmeasured_requests": 2,
                    "cost_KRW": Decimal("3.92"), "cost_USD": Decimal("0.47814")}


def test_what_has_no_price_is_counted_as_missing_never_as_zero(
    audit_admin, lag_audit_dsn, store_models
) -> None:
    store_models({
        "demo-small": [USD], "demo-free": [FREE], "demo-no-write": [NO_WRITE_PRICE],
        "demo-later": [USD | {"effective_from": "2026-10-02"}], "demo-no-price": [],
        "demo-broken": "{",
    })
    unpriced = NOTHING_TO_PRICE | {"unpriced_requests": 1}
    unmeasured = NOTHING_TO_PRICE | {"unmeasured_requests": 1}
    expected = {
        "free": _priced(USD="0"),
        "not in the table": unpriced,
        "in it without a price": unpriced,
        "not readable there": unpriced,
        "before the first price": unpriced,
        "no price for the cache write": unpriced,
        "answered without tokens": unmeasured,
        "timed out": unmeasured,
        # Billed to nobody, or not known to be.
        "refused by the provider": NOTHING_TO_PRICE,
        "never reached it": NOTHING_TO_PRICE,
        "refused here": NOTHING_TO_PRICE,
    }
    seed_events(
        lag_audit_dsn,
        [
            _answered(kid, usage, status=status, kid=kid, model=model, result=result)
            for kid, model, usage, status, result in [
                ("free", "demo-free", READ, 200, "success"),
                ("not in the table", "demo-unknown", READ, 200, "success"),
                ("in it without a price", "demo-no-price", READ, 200, "success"),
                ("not readable there", "demo-broken", READ, 200, "success"),
                ("before the first price", "demo-later", READ, 200, "success"),
                ("no price for the cache write", "demo-no-write", WROTE, 200, "success"),
                ("answered without tokens", "demo-small", None, 200, "success"),
                ("timed out", "demo-small", None, None, "upstream_timeout"),
                ("refused by the provider", "demo-small", None, 400, "provider_error"),
                ("never reached it", "demo-small", None, None, "upstream_network_error"),
                ("refused here", "demo-small", None, None, "auth_failure"),
            ]
        ],
    )

    body = _read(audit_admin, SUMMARY)

    assert {row["key"]: _money(row) for row in body["rows"]} == expected
    assert _money(body["total"]) == {
        "cost": [{"currency": "USD", "amount": "0"}],
        "unpriced_requests": 5,
        "unmeasured_requests": 2,
    }


def test_tokens_are_priced_when_the_answer_was_a_refusal_or_the_model_is_stopped_since(
    audit_admin, lag_audit_dsn, store_models
) -> None:
    store_models({"demo-small": [USD], "demo-stopped": [USD]}, stopped=("demo-stopped",))
    seed_events(
        lag_audit_dsn,
        [
            _answered("1-0", READ, model="demo-small", status=400, result="provider_error"),
            _answered("2-0", READ, model="demo-stopped"),
        ],
    )

    body = _read(audit_admin, SUMMARY, by="model")

    # (700 * 1.00 + 300 * 0.10 + 50 * 4.00) / 1,000,000
    assert {row["key"]: _money(row) for row in body["rows"]} == {
        "demo-small": _priced(USD="0.00093"), "demo-stopped": _priced(USD="0.00093")
    }


def test_a_table_with_no_price_at_all_leaves_every_request_unpriced(
    audit_admin, lag_audit_dsn, store_models
) -> None:
    seed_events(lag_audit_dsn, [_answered("1-0", READ, model="demo-small")])
    unpriced = NOTHING_TO_PRICE | {"unpriced_requests": 1}

    assert _money(_read(audit_admin, SUMMARY)["total"]) == unpriced
    store_models({"demo-small": "{"})
    assert _money(_read(audit_admin, SUMMARY)["total"]) == unpriced


def test_use_on_either_side_of_a_price_change_is_priced_as_of_its_day(
    audit_admin, lag_audit_dsn, store_models
) -> None:
    first = NO_WRITE_PRICE | {"effective_from": "2026-10-01"}
    store_models({
        "demo-small": [first, first | {"effective_from": "2026-10-02", "input_per_1m": "2.00"}],
        # Its change of price is no change of the other model's.
        "demo-large": [first, KRW | {"effective_from": "2026-10-03"}],
    })
    usage = {"input_tokens": 1000, "output_tokens": 0}
    midnight = datetime(2026, 10, 2, tzinfo=UTC)
    moment = timedelta(microseconds=1)
    seed_events(
        lag_audit_dsn,
        [
            _answered(kid, usage, at, kid=kid, team=model, model=model)
            for kid, at, model in [
                ("too early", START - moment, "demo-small"),
                ("first", START, "demo-small"),
                ("before", midnight - moment, "demo-small"),
                ("after", midnight, "demo-small"),
                ("other before", midnight + timedelta(days=1) - moment, "demo-large"),
                ("other after", midnight + timedelta(days=1), "demo-large"),
            ]
        ],
    )

    def money(by: str, since: str, until: str) -> dict[str, Any]:
        body = _read(audit_admin, SUMMARY, by=by, since=since, until=until)
        return {row["key"]: _money(row) for row in body["rows"]}

    whole = ("2026-09-30T00:00:00Z", "2026-10-04T00:00:00Z")
    assert money("kid", *whole) == {
        "too early": NOTHING_TO_PRICE | {"unpriced_requests": 1},
        "first": _priced(USD="0.001"),  # 1000 * 1.00
        "before": _priced(USD="0.001"),
        "after": _priced(USD="0.002"),  # 1000 * 2.00
        "other before": _priced(USD="0.001"),
        "other after": _priced(KRW="1"),  # 1000 * 1000
    }
    assert money("team", *whole)["demo-large"] == _priced(KRW="1", USD="0.001")
    # A day of the operator's holds two of the UTC days a price is stated for.
    assert money("model", "2026-10-02T00:00:00+09:00", "2026-10-03T00:00:00+09:00") == {
        "demo-small": _priced(USD="0.003")
    }

    # A corrected price is the price of what was used before the correction too.
    corrected = {"name": "demo-small", "provider": "azure", "provider_model": "demo-small-eu",
                 "revision": 1, "price": first | {"input_per_1m": "1.50"}, "correct_price": True}
    token = audit_admin.get("/auth/session").json()["csrf_token"]
    response = audit_admin.post("/api/models/edit", json=corrected, headers=csrf(token))
    assert response.status_code == 200, response.text
    after = money("kid", *whole)
    # 1000 * 1.50
    assert (after["before"], after["after"]) == (_priced(USD="0.0015"), _priced(USD="0.002"))


@pytest.mark.parametrize(
    ("write_price", "together"),
    [
        # In millionths, 999,999,999,999 + 45,270 for the ones that wrote nothing, and
        # 2 * 5,324 + 5,306 + 5,270 = 21,224 for the four that did.
        (True, _priced(USD="1000000.066493") | {"unmeasured_requests": 14}),
        (False, _priced(USD="1000000.045269") | {"unpriced_requests": 4,
                                                 "unmeasured_requests": 14}),
    ],
)
def test_only_a_token_count_that_can_be_trusted_is_priced(
    audit_admin, lag_audit_dsn, store_models, write_price: bool, together: dict[str, Any]
) -> None:
    price = dict(usage_tokens.PRICE)
    if not write_price:
        del price["cache_write_per_1m"]
    store_models({"demo-small": [price]})
    seed_events(
        lag_audit_dsn,
        [
            # As the gateway reads an answer; the insert writes it out as the gateway does.
            _answered(f"{n}-0", read_json(raw), kid=what, model="demo-small")
            for n, (what, (raw, _amount)) in enumerate(usage_tokens.USAGES.items())
        ],
    )
    expected = {
        what: NOTHING_TO_PRICE | {"unmeasured_requests": 1} if amount is None
        else _priced(USD=amount)
        for what, (_raw, amount) in usage_tokens.USAGES.items()
    }
    if not write_price:
        unpriced = NOTHING_TO_PRICE | {"unpriced_requests": 1}
        expected |= dict.fromkeys(usage_tokens.WROTE_TO_THE_CACHE, unpriced)

    rows = _read(audit_admin, SUMMARY)["rows"]
    (model,) = _read(audit_admin, SUMMARY, by="model")["rows"]

    assert {row["key"]: _money(row) for row in rows} == expected
    # In one group, one that wrote to the cache takes no other's price away.
    assert _money(model) == together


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
