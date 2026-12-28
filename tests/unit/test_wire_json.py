from __future__ import annotations

import json

import pytest

from llm_auth_gateway.wire_json import read_json, write_json


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b"",
        b"[" * 100_000,
        b"[" * 100_000 + b"]" * 100_000,
        b"1" * 4_301,
        b"1e999",
        b"-1e999",
        b"NaN",
        b'{"a": [Infinity]}',
    ],
    ids=lambda raw: raw[:12].decode() + f" ({len(raw)} bytes)",
)
def test_what_cannot_be_read_is_a_value_error(raw: bytes) -> None:
    with pytest.raises(ValueError):
        read_json(raw)


def test_bytes_that_are_no_text_keep_their_own_error() -> None:
    # The router answers these with 400, everything else above with 422.
    with pytest.raises(UnicodeDecodeError):
        read_json(b'{"a": "\xff"}')


@pytest.mark.parametrize(
    "value",
    [
        {"text": "한글 😀 \u2028", "numbers": [0, -1, 1.5, 1e308, 10**400], "rest": [None, True, {}]},
        {"half\ud800": ["\udfff", "a\ud83d b"]},
    ],
    ids=["ordinary", "half a surrogate pair"],
)
def test_what_is_written_reads_back_the_same(value: object) -> None:
    assert read_json(write_json(value)) == value


def test_ordinary_text_is_written_as_utf_8_and_half_a_pair_as_its_escape() -> None:
    assert write_json({"a": "한 \\ud83d \ud83d"}) == '{"a":"한 \\\\ud83d \\ud83d"}'.encode()
    assert json.loads(write_json("\\ud83d")) == "\\ud83d"
