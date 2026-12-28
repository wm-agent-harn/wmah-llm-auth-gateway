"""JSON as /v1/* reads it from a caller or a provider, and writes it to the other one."""
from __future__ import annotations

import json
import math
from typing import Any


def _finite(literal: str) -> float:
    number = float(literal)
    if not math.isfinite(number):
        raise ValueError("a number that is not finite")
    return number


def read_json(raw: bytes | str) -> Any:
    """json.loads, with a ValueError for everything it cannot give back: also for a nesting too
    deep, and for 1e999, NaN and Infinity, which it would read and no JSON writer could write."""
    try:
        return json.loads(raw, parse_float=_finite, parse_constant=_finite)
    except RecursionError as exc:
        raise ValueError("nested too deeply") from exc


def write_json(value: Any) -> bytes:
    """What read_json gave, in UTF-8. Half a surrogate pair, which JSON can spell ("\\ud83d") and
    UTF-8 cannot, goes out in that spelling."""
    text = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode("utf-8", "backslashreplace")
