"""Token counts as a provider may answer them, and what they cost (#129): one table for whatever
reads tokens out of a usage event, so that no two readers count them differently.
"""

from __future__ import annotations

# With this price the digits of an amount, times a million, are the tokens it is made of. From the
# last: input past the cache, read from the cache, written to it, and output.
PRICE = {
    "effective_from": "2026-01-01",
    "currency": "USD",
    "input_per_1m": "1",
    "cached_input_per_1m": "10",
    "cache_write_per_1m": "100",
    "output_per_1m": "1000",
}

# {what it is: (`usage` as the provider spelled it, the amount, or None: the tokens are not known)}
USAGES: dict[str, tuple[str, str | None]] = {
    "chat": (
        '{"prompt_tokens": 9, "completion_tokens": 5, "total_tokens": 14,'
        ' "prompt_tokens_details": {"cached_tokens": 2, "cache_write_tokens": 3}}',
        "0.005324",
    ),
    "responses": (
        '{"input_tokens": 9, "output_tokens": 5, "total_tokens": 14,'
        ' "input_tokens_details": {"cached_tokens": 2, "cache_write_tokens": 3}}',
        "0.005324",
    ),
    "both, where the names of chat count": (
        '{"prompt_tokens": 9, "input_tokens": 8, "completion_tokens": 5, "output_tokens": 7,'
        ' "prompt_tokens_details": {"cached_tokens": 2},'
        ' "input_tokens_details": {"cached_tokens": 1, "cache_write_tokens": 1}}',
        "0.005027",
    ),
    "no cache": ('{"prompt_tokens": 9, "completion_tokens": 5}', "0.005009"),
    "written only": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cache_write_tokens": 3}}',
        "0.005306",
    ),
    "no output": ('{"prompt_tokens": 9, "completion_tokens": 0}', "0.000009"),
    "twelve digits": (
        '{"prompt_tokens": 999999999999, "completion_tokens": 0}', "999999.999999"
    ),
    # The parts of the input are never more than the input.
    "more cached than sent": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": 12}}',
        "0.00509",
    ),
    "more written than is left": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": 7, "cache_write_tokens": 5}}',
        "0.00527",
    ),
    "all cached, so none written": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": 9, "cache_write_tokens": 5}}',
        "0.00509",
    ),
    # Details that are no token counts are as good as none.
    "details of null": (
        '{"prompt_tokens": 9, "completion_tokens": 5, "prompt_tokens_details": null,'
        ' "input_tokens_details": {"cached_tokens": 2}}',
        "0.005009",
    ),
    "details in a list": (
        '{"prompt_tokens": 9, "completion_tokens": 5, "prompt_tokens_details": [2]}', "0.005009"
    ),
    "details of text": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": "2", "cache_write_tokens": "3"}}',
        "0.005009",
    ),
    "details below zero": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": -2, "cache_write_tokens": -3}}',
        "0.005009",
    ),
    "details past twelve digits": (
        '{"prompt_tokens": 9, "completion_tokens": 5,'
        ' "prompt_tokens_details": {"cached_tokens": 1000000000000}}',
        "0.005009",
    ),
    "no usage": ("null", None),
    "an empty one": ("{}", None),
    # What the gateway makes of a Claude answer that has no usage.
    "all zero": (
        '{"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0,'
        ' "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0}}',
        None,
    ),
    "no input": ('{"completion_tokens": 5}', None),
    "input alone": ('{"prompt_tokens": 9}', None),
    "input of null beside another name": (
        '{"prompt_tokens": null, "input_tokens": 9, "completion_tokens": 5}', None
    ),
    "output of null": ('{"prompt_tokens": 9, "completion_tokens": null}', None),
    "input of text": ('{"prompt_tokens": "9", "completion_tokens": 5}', None),
    "input with a fraction": ('{"prompt_tokens": 9.0, "completion_tokens": 5}', None),
    "input with an exponent": ('{"prompt_tokens": 9e3, "completion_tokens": 5}', None),
    "input of true": ('{"prompt_tokens": true, "completion_tokens": 5}', None),
    "input below zero": ('{"prompt_tokens": -9, "completion_tokens": 5}', None),
    "output below zero": ('{"prompt_tokens": 9, "completion_tokens": -5}', None),
    "input past twelve digits": (
        '{"prompt_tokens": 1000000000000, "completion_tokens": 5}', None
    ),
}

# {`total_tokens` as the provider spelled it: how many a summary counts}
TOTALS: dict[str, int] = {
    "0": 0,
    "155": 155,
    # Without its fraction.
    "1.75": 1,
    "2e3": 2000,
    "9223372036854775807": 9223372036854775807,
    # Read as the float 1.2345678901234568e+18, which counts as what that spells.
    "1234567890123456789.0": 1234567890123456800,
    # Past the end of a bigint, below zero, or no number.
    "9223372036854775808": 0,
    "1e30": 0,
    "-5": 0,
    "-0.5": 0,
    '"155"': 0,
    "true": 0,
    "null": 0,
    "[155]": 0,
}

# The ones that wrote to the cache, once the counts are kept within the input.
WROTE_TO_THE_CACHE = frozenset({"chat", "responses", "written only", "more written than is left"})
