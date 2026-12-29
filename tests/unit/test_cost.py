"""What requests cost at a model's price (#129). Every amount here is worked out by hand."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

import pytest

from llm_auth_gateway.cost import Cost, counted_tokens, price_on, total_tokens
from llm_auth_gateway.model_table import Price
from llm_auth_gateway.wire_json import read_json
from tests import usage_tokens

USD = {
    "effective_from": "2030-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "cache_write_per_1m": "1.25",
    "output_per_1m": "4.00",
}
NO_WRITE_PRICE = {name: value for name, value in USD.items() if name != "cache_write_per_1m"}
FREE = USD | {"input_per_1m": "0", "cached_input_per_1m": "0", "output_per_1m": "0"}


def _price(row: dict[str, Any]) -> Price:
    return Price.model_validate_json(json.dumps(row))


def _cost(*requests: tuple[dict[str, Any] | None, dict[str, int]]) -> dict[str, Any]:
    """What each (price, tokens) request adds up to."""
    cost = Cost()
    for row, tokens in requests:
        counted = {"input": 0, "cached_input": 0, "cache_write": 0, "output": 0} | tokens
        cost.add(None if row is None else _price(row), requests=1, **counted)
    return cost.as_json()


def _amount(currency: str, amount: str) -> dict[str, Any]:
    return {"cost": [{"currency": currency, "amount": amount}],
            "unpriced_requests": 0, "unmeasured_requests": 0}


@pytest.mark.parametrize(
    ("row", "tokens", "amount"),
    [
        # 500 * 1.00 + 300 * 0.10 + 200 * 1.25 + 50 * 4.00 = 980
        (USD, {"input": 1000, "cached_input": 300, "cache_write": 200, "output": 50}, "0.00098"),
        # 700 * 1.00 + 300 * 0.10 + 50 * 4.00 = 930: nothing written, so no price for it needed.
        (NO_WRITE_PRICE, {"input": 1000, "cached_input": 300, "output": 50}, "0.00093"),
        # 1 * 0.000001 = a millionth of a millionth, in full and with no exponent.
        (USD | {"input_per_1m": "0.000001"}, {"input": 1}, "0.000000000001"),
        # 2,000,000 * 50 = 100,000,000: no exponent, and no zeros behind the point.
        (USD | {"input_per_1m": "50.00"}, {"input": 2_000_000}, "100"),
        # A model that is free costs 0, which is an amount.
        (FREE, {"input": 1000, "cached_input": 300, "output": 50}, "0"),
    ],
)
def test_a_requests_amount_is_each_kind_of_token_at_its_own_price(
    row: dict[str, Any], tokens: dict[str, int], amount: str
) -> None:
    assert _cost((row, tokens)) == _amount("USD", amount)


def test_a_request_nothing_prices_is_counted_and_adds_no_amount() -> None:
    written = {"input": 1000, "cache_write": 1, "output": 50}
    missing = {"cost": [], "unpriced_requests": 1, "unmeasured_requests": 0}

    assert _cost((None, {"input": 1000, "output": 50})) == missing
    # Written to a cache that has no price: an amount without that part would be too low.
    assert _cost((NO_WRITE_PRICE, written)) == missing
    # A price of 0 is one. 999 * 1.00 + 1 * 0 + 50 * 4.00 = 1199
    assert _cost((USD | {"cache_write_per_1m": "0"}, written)) == _amount("USD", "0.001199")


def test_amounts_are_summed_exactly_and_by_currency() -> None:
    won = USD | {"currency": "KRW", "input_per_1m": "1500"}
    # 3 * 0.1 / 1,000,000, which binary fractions would not add up to.
    tenth = (USD | {"input_per_1m": "0.1"}, {"input": 1})

    assert _cost(tenth, (won, {"input": 2000}), tenth, (None, {"input": 1}), tenth) == {
        # 2000 * 1500 = 3,000,000
        "cost": [{"currency": "KRW", "amount": "3"}, {"currency": "USD", "amount": "0.0000003"}],
        "unpriced_requests": 1,
        "unmeasured_requests": 0,
    }


def test_a_cost_with_nothing_measured_has_no_amount_not_even_zero() -> None:
    cost = Cost()
    cost.add(_price(USD), requests=0, input=0, cached_input=0, cache_write=0, output=0)
    cost.unmeasured_requests += 2

    assert cost.as_json() == {"cost": [], "unpriced_requests": 0, "unmeasured_requests": 2}


@pytest.mark.parametrize(
    ("day", "amount"),
    [
        (date(2029, 12, 31), None),
        (date(2030, 1, 1), "1.00"),
        (date(2030, 6, 14), "1.00"),
        (date(2030, 6, 15), "2.00"),
        (date(2031, 1, 1), "2.00"),
    ],
)
def test_the_price_of_a_day_is_the_last_one_that_has_started(day: date, amount: str | None) -> None:
    raised = USD | {"effective_from": "2030-06-15", "input_per_1m": "2.00"}
    prices = [_price(USD), _price(raised)]

    price = price_on(prices, day)

    assert (None if price is None else str(price.input_per_1m)) == amount
    assert price_on([], day) is None


@pytest.mark.parametrize(("raw", "amount"), usage_tokens.USAGES.values(), ids=usage_tokens.USAGES)
def test_only_a_token_count_that_can_be_trusted_is_counted(raw: str, amount: str | None) -> None:
    # The same table the admin app's SQL is held to, so the two screens count alike.
    tokens = counted_tokens(read_json(raw) or {})

    if amount is None:
        assert tokens is None
    else:
        assert _cost((usage_tokens.PRICE, tokens)) == _amount("USD", amount)


@pytest.mark.parametrize(("raw", "counted"), usage_tokens.TOTALS.items())
def test_the_providers_total_is_a_whole_number_that_fits_or_nothing(raw: str, counted: int) -> None:
    assert total_tokens(read_json(f'{{"total_tokens": {raw}}}')) == counted
    assert total_tokens({}) == 0
