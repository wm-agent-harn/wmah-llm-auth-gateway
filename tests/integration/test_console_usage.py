"""GET /console/usage: what a person's own keys used and what it cost (#129), over a real Redis.

How the days are counted is in test_daily_usage.py. Every amount expected here is worked out by
hand, in the comment beside it.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis import Redis
from redis.exceptions import ReadOnlyError

from llm_auth_gateway.cost import TOTAL_TOKENS_MAX
from llm_auth_gateway.failover import FAILOVER_ERROR_CODE
from llm_auth_gateway.wire_json import read_json
from tests import usage_tokens
from tests.conftest import chat_payload, gateway_headers, issue_gateway_secret
from tests.integration.audit_pg_harness import as_the_sink_copies, seed_events
from tests.integration.test_console_keys import issue, sign_in
from tests.integration.test_redis_failover_error_contract import RaisingStore
from tests.integration.usage_stream_harness import READ, WROTE, add_events, day, noon, outcome

USD = {
    "effective_from": "2026-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "cache_write_per_1m": "1.25",
    "output_per_1m": "4.00",
}
NO_WRITE_PRICE = {name: value for name, value in USD.items() if name != "cache_write_per_1m"}
KRW = USD | {"currency": "KRW", "input_per_1m": "1000", "cached_input_per_1m": "100",
             "cache_write_per_1m": "1250", "output_per_1m": "4000"}
NO_COST = {"cost": [], "unpriced_requests": 0, "unmeasured_requests": 0}


@pytest.fixture
def client(app_client) -> TestClient:
    return app_client[0]


@pytest.fixture
def add(raw_redis: Redis, redis_key_prefix: str):
    """Append events of the past: before signing in, which appends one of now."""
    return lambda *events, **options: add_events(
        raw_redis, redis_key_prefix, list(events), **options
    )


@pytest.fixture
def store_prices(raw_redis: Redis, redis_key_prefix: str):
    def store(**prices: list[dict[str, str]]) -> None:
        for name, rows in prices.items():
            name = name.replace("_", "-")
            entry = {"name": name, "provider": "alpha", "provider_model": f"{name}-eu",
                     "prices": rows, "offered": True, "features": None, "revision": 1}
            raw_redis.hset(f"{redis_key_prefix}:models", name, json.dumps(entry))

    return store


def usage(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/console/usage", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def money(counted: dict[str, Any]) -> dict[str, Any]:
    return {name: counted[name] for name in NO_COST}


def cost(**amounts: str) -> dict[str, Any]:
    return NO_COST | {
        "cost": [{"currency": currency, "amount": amount} for currency, amount in amounts.items()]
    }


def test_each_person_sees_only_their_own_keys(client: TestClient) -> None:
    kids: dict[str, str] = {}
    secrets: dict[str, str] = {}
    # Alice has a namesake in another team: the name alone is not the person.
    for owner, team in (("alice", "wm-team"), ("bob", "wm-team"), ("alice", "other-team")):
        who = f"{owner} of {team}"
        issued = issue_gateway_secret(client, owner=owner, team=team, project=team, label=who)
        kids[who], secrets[who] = issued["kid"], issued["secret"]
    calls = {"alice of wm-team": 1, "bob of wm-team": 2, "alice of other-team": 3}
    for who, count in calls.items():
        for _ in range(count):
            answer = client.post(
                "/v1/chat/completions", headers=gateway_headers(secrets[who]), json=chat_payload()
            )
            assert answer.status_code == 200, answer.text
    # Anybody can write a kid they saw into a key of their own making.
    forged = secrets["alice of wm-team"][:-43] + "x" * 43
    refused = client.post(
        "/v1/chat/completions", headers=gateway_headers(forged), json=chat_payload()
    )
    assert refused.status_code == 401

    assert client.get("/console/usage").status_code == 401
    sign_in(client, "alice", "wm-team")
    own = usage(client)
    asked = [
        usage(client, kid=kids["bob of wm-team"]),
        usage(client, owner="bob"),
        usage(client, owner="alice", team="other-team"),
    ]

    # The upstream answers 1 token in and 1 out; the model has no price.
    unpriced = NO_COST | {"unpriced_requests": 1}
    assert own["rows"] == [
        {"kid": kids["alice of wm-team"], "project": "wm-team", "label": "alice of wm-team",
         "model": "local-model", "requests": 1, "total_tokens": 2, **unpriced}
    ]
    assert own["total"] == {"requests": 1, "total_tokens": 2, **unpriced}
    assert asked == [own] * 3

    client.post("/console/logout")
    sign_in(client, "bob", "wm-team")
    assert [(row["kid"], row["requests"]) for row in usage(client)["rows"]] == [
        (kids["bob of wm-team"], 2)
    ]


def test_the_period_is_the_last_30_or_7_utc_days_with_today(client: TestClient, add) -> None:
    add(*(outcome(noon(ago)) for ago in (30, 29, 7, 6, 0)))
    sign_in(client)

    month, week = usage(client), usage(client, days=7)

    assert (month["first_day"], month["last_day"]) == (str(day(29)), str(day(0)))
    assert (week["first_day"], week["last_day"]) == (str(day(6)), str(day(0)))
    assert month["counted_from"] is week["counted_from"] is None
    assert (month["total"]["requests"], week["total"]["requests"]) == (4, 2)
    assert usage(client, days=30) == month
    for other in ("1", "31", "0", "", "month"):
        assert client.get("/console/usage", params={"days": other}).status_code == 422, other


def test_nobody_used_anything_is_an_empty_answer(client: TestClient) -> None:
    sign_in(client)
    assert issue(client, project="p").status_code == 201

    assert usage(client) == {
        # The key just issued is the first this gateway's stream ever had.
        "first_day": str(day(29)), "last_day": str(day(0)), "counted_from": str(day(0)),
        "rows": [], "total": {"requests": 0, "total_tokens": 0, **NO_COST},
    }


def test_the_console_says_what_its_amounts_leave_out(
    client: TestClient, add, store_prices
) -> None:
    store_prices(demo_small=[USD], demo_large=[KRW], demo_no_write=[NO_WRITE_PRICE])
    no_answer = {"provider_status_code": None, "usage": None}
    add(
        *(outcome(noon(3), **event) for event in [
            {"usage": WROTE},
            {"usage": READ},
            no_answer | {"result": "upstream_timeout"},
            {"usage": None},
            # Never reached it, or refused by it: billed to nobody, as far as anybody knows.
            no_answer | {"result": "upstream_network_error"},
            {"usage": None, "provider_status_code": 400, "result": "provider_error"},
            {"usage": WROTE, "model": "demo-large"},
            {"usage": READ, "model": "demo-no-write"},
            {"usage": WROTE, "model": "demo-no-write"},
            {"usage": READ, "model": "demo-unknown"},
            # Refused here: no provider was asked for the name, so it is not one of a model.
            no_answer | {"result": "model_not_found", "provider": None, "model": "made-up"},
        ])
    )
    sign_in(client)

    body = usage(client)

    assert {row["model"]: (row["requests"], row["total_tokens"], money(row))
            for row in body["rows"]} == {
        # 500 * 1.00 + 300 * 0.10 + 200 * 1.25 + 50 * 4.00 = 980, and
        # 700 * 1.00 + 300 * 0.10 + 50 * 4.00 = 930
        "demo-small": (6, 2100, cost(USD="0.00191") | {"unmeasured_requests": 2}),
        # 500 * 1000 + 300 * 100 + 200 * 1250 + 50 * 4000 = 980,000
        "demo-large": (1, 1050, cost(KRW="0.98")),
        "demo-no-write": (2, 2100, cost(USD="0.00093") | {"unpriced_requests": 1}),
        "demo-unknown": (1, 1050, NO_COST | {"unpriced_requests": 1}),
        None: (1, 0, NO_COST),
    }
    # 0.00191 + 0.00093
    assert body["total"] == {
        "requests": 11, "total_tokens": 6300,
        "cost": [{"currency": "KRW", "amount": "0.98"}, {"currency": "USD", "amount": "0.00284"}],
        "unpriced_requests": 2, "unmeasured_requests": 2,
    }
    # Most requests first.
    assert body["rows"][0]["model"] == "demo-small"


def test_the_console_prices_each_use_as_of_its_utc_day(
    client: TestClient, add, store_prices
) -> None:
    midnight = datetime.combine(day(3), time(0), UTC)
    first = NO_WRITE_PRICE | {"effective_from": str(day(5))}
    store_prices(
        demo_small=[first, first | {"effective_from": str(day(3)), "input_per_1m": "2.00"}]
    )
    tokens = {"input_tokens": 1000, "output_tokens": 0}
    second = timedelta(seconds=1)
    add(outcome(noon(9), owner="bob"))
    # All of hers were added after midnight. What decides is when they occurred.
    add(
        outcome(datetime.combine(day(5), time(0), UTC) - second, tokens, kid="too-early"),
        outcome(midnight - second, tokens, kid="before"),
        outcome(midnight, tokens, kid="after"),
        added=midnight + timedelta(minutes=1),
    )
    sign_in(client)

    body = usage(client)

    assert {row["kid"]: money(row) for row in body["rows"]} == {
        "too-early": NO_COST | {"unpriced_requests": 1},
        "before": cost(USD="0.001"),  # 1000 * 1.00
        "after": cost(USD="0.002"),  # 1000 * 2.00
    }
    assert money(body["total"]) == cost(USD="0.003") | {"unpriced_requests": 1}


def test_the_admin_app_says_the_same_of_the_same_events(
    client: TestClient, audit_admin: TestClient, lag_audit_dsn: str, add, store_prices
) -> None:
    store_prices(
        demo_small=[usage_tokens.PRICE, USD | {"effective_from": str(day(3))}],
        demo_no_write=[NO_WRITE_PRICE],
    )
    events = [
        *(outcome(noon(9), read_json(raw), model=model)
          for raw, _amount in usage_tokens.USAGES.values()
          for model in ("demo-small", "demo-no-write", "demo-unknown")),
        *(outcome(noon(8), read_json(f'{{"total_tokens": {raw}}}'))
          for raw, count in usage_tokens.TOTALS.items() if count < TOTAL_TOKENS_MAX),
        *(outcome(datetime.combine(day(3), time(0), UTC) + offset, WROTE, kid="kid-2")
          for offset in (timedelta(seconds=-1), timedelta(0))),
        outcome(noon(2), None, provider_status_code=None, result="upstream_timeout"),
        outcome(noon(1), None, provider_status_code=None, provider=None, result="auth_failure"),
    ]
    add(*events)
    seed_events(
        lag_audit_dsn, [as_the_sink_copies(f"{n}-0", event) for n, event in enumerate(events)]
    )
    sign_in(client)

    own = usage(client)["total"]
    period = {"since": f"{day(29)}T00:00:00Z", "until": f"{day(-1)}T00:00:00Z", "by": "owner"}
    (row,) = audit_admin.get("/api/usage/summary", params=period).json()["rows"]

    assert row["key"] == "alice"
    assert money(own) == money(row)
    assert own["cost"] and own["unpriced_requests"] and own["unmeasured_requests"]
    assert own["total_tokens"] == row["total_tokens"] > 0
    # The admin app also counts the request whose key was refused.
    assert own["requests"] == row["requests"] - 1 == len(events) - 1


def test_totals_of_days_that_no_integer_holds_stop_at_the_largest(client: TestClient, add) -> None:
    huge = READ | {"total_tokens": TOTAL_TOKENS_MAX}
    add(outcome(noon(2), huge), outcome(noon(1), huge))
    sign_in(client)

    body = usage(client)

    assert [row["total_tokens"] for row in body["rows"]] == [TOTAL_TOKENS_MAX]
    assert body["total"]["total_tokens"] == TOTAL_TOKENS_MAX


def test_a_usage_read_that_meets_a_failover_is_a_503(client: TestClient) -> None:
    sign_in(client)
    client.app.state.daily_usage = RaisingStore(ReadOnlyError)

    response = client.get("/console/usage")

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["error"] == FAILOVER_ERROR_CODE
    assert response.headers["cache-control"] == "no-store"
