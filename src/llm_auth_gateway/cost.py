"""What requests cost (#129): the price that applied on a day, and amounts that say what they
leave out. No I/O: a screen reads the tokens from wherever it has them and has them priced here,
so that the rule for an amount is in one place.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from llm_auth_gateway.model_table import Price


def price_on(prices: Sequence[Price], day: date) -> Price | None:
    """The price that applies on `day`, a UTC date: the last row of a model's prices that has
    started by then."""
    started = [price for price in prices if price.effective_from <= day]
    return started[-1] if started else None


class Cost:
    """The amounts of some requests by currency, and how many requests are not in them:
    `unpriced_requests`, whose tokens are known and nothing says what they cost, and
    `unmeasured_requests`, whose tokens are not known and which may have been billed."""

    def __init__(self) -> None:
        self._amounts: dict[str, Decimal] = {}
        self.unpriced_requests = 0
        self.unmeasured_requests = 0

    def add(
        self,
        price: Price | None,
        *,
        requests: int,
        input: int,
        cached_input: int,
        cache_write: int,
        output: int,
    ) -> None:
        """Count `requests` measured ones and the tokens of all of them, `cached_input` and
        `cache_write` being parts of `input`.

        Every one of them wrote to the cache, or none did. Where they did and the price does not
        say what that costs, all of them are left out: an amount without it would be too low."""
        if not requests:
            return
        if price is None or (cache_write and price.cache_write_per_1m is None):
            self.unpriced_requests += requests
            return
        per_million = (
            (input - cached_input - cache_write) * price.input_per_1m
            + cached_input * price.cached_input_per_1m
            + cache_write * (price.cache_write_per_1m or 0)
            + output * price.output_per_1m
        )
        amount = self._amounts.get(price.currency, Decimal())
        self._amounts[price.currency] = amount + per_million / 1_000_000

    def amounts(self) -> dict[str, str]:
        """{currency: amount}, each amount as a person writes it: no exponent, and no zeros at
        the end of its decimals."""
        return {
            currency: format(amount.normalize(), "f")
            for currency, amount in sorted(self._amounts.items())
        }

    def as_json(self) -> dict[str, Any]:
        return {
            "cost": [
                {"currency": currency, "amount": amount}
                for currency, amount in self.amounts().items()
            ],
            "unpriced_requests": self.unpriced_requests,
            "unmeasured_requests": self.unmeasured_requests,
        }
