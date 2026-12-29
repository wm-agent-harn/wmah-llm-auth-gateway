"""What requests cost (#129): the tokens a provider's answer can be trusted for, the price that
applied on a day, and amounts that say what they leave out. No I/O: a screen reads the tokens from
wherever it has them and has them priced here, so that the rule for an amount is in one place.

Only the rule for the tokens is written twice: the admin app has PostgreSQL apply it
(admin_app/audit_pg.py). tests/usage_tokens.py holds both to the same answers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from llm_auth_gateway.model_table import Price


# The largest total_tokens a summary reports: PostgreSQL's bigint, and Redis's integer.
TOTAL_TOKENS_MAX = 2**63 - 1
_TOKEN_COUNT_END = 10**12


def total_tokens(usage: Mapping[str, Any]) -> int:
    """The total a provider stated, without its fraction; 0 for one that is no number, is below
    zero or is past TOTAL_TOKENS_MAX."""
    total = usage.get("total_tokens")
    if type(total) not in (int, float) or not 0 <= total <= TOTAL_TOKENS_MAX:
        return 0
    # By way of its digits, as PostgreSQL reads it: a large float is not exactly what it says.
    return int(Decimal(str(total)))


def counted_tokens(usage: Mapping[str, Any]) -> dict[str, int] | None:
    """The tokens a request is priced by, as Cost.add() takes them, or None when `usage` does not
    say: it needs an input of 1 or more, and an output.

    A count is an integer from 0 up to 12 digits. Chat completions and responses name them
    differently; a name that is there counts even when its value is no count. The two parts of the
    input never add up to more than it."""
    input_tokens = _token_count(_either(usage, "prompt_tokens", "input_tokens"))
    output = _token_count(_either(usage, "completion_tokens", "output_tokens"))
    if not input_tokens or output is None:
        return None
    details = _either(usage, "prompt_tokens_details", "input_tokens_details")
    if not isinstance(details, dict):
        details = {}
    cached = min(_token_count(details.get("cached_tokens")) or 0, input_tokens)
    written = min(_token_count(details.get("cache_write_tokens")) or 0, input_tokens - cached)
    return {
        "input": input_tokens,
        "cached_input": cached,
        "cache_write": written,
        "output": output,
    }


def _either(usage: Mapping[str, Any], name: str, other: str) -> Any:
    return usage[name] if name in usage else usage.get(other)


def _token_count(value: Any) -> int | None:
    # Not isinstance: true is an int as well.
    return value if type(value) is int and 0 <= value < _TOKEN_COUNT_END else None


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
