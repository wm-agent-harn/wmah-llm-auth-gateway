"""The rules of the model table (#127), apart from Redis: what an input may say, and what each
change makes of a stored entry. The store is tested against a real Redis in
tests/integration/test_model_store.py.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from typing import Any

import pytest

from llm_auth_gateway import model_table
from llm_auth_gateway.model_table import (
    FEATURES,
    InvalidModelError,
    ModelChangedError,
    ModelDefinition,
    ModelEdit,
    ModelEntry,
    ModelExistsError,
    ModelNotFoundError,
    PriceAlreadyAppliedError,
    added,
    edited,
    parse_input,
    parse_table_file,
    resumed,
    stopped,
)

TODAY = date(2030, 6, 15)
CONNECTED = ["azure", "my_vllm"]
PRICE = {
    "effective_from": "2030-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "output_per_1m": "4.00",
}
DEFINITION = {
    "name": "demo-small",
    "provider": "azure",
    "provider_model": "demo-small-eu",
    "max_output_tokens": 8000,
    "features": ["tools"],
    "price": PRICE,
}


UTC_TODAY = model_table._utc_today


@pytest.fixture(autouse=True)
def _on_a_fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_table, "_utc_today", lambda: TODAY)


def _definition(**changes: Any) -> ModelDefinition:
    return parse_input(ModelDefinition, json.dumps(DEFINITION | changes).encode())


def _edit(revision: int = 1, **changes: Any) -> ModelEdit:
    body = DEFINITION | {"revision": revision} | changes
    return parse_input(ModelEdit, json.dumps(body).encode())


def _price(day: str, **changes: Any) -> dict[str, Any]:
    return PRICE | {"effective_from": day} | changes


def _stored(**changes: Any) -> ModelEntry:
    """An entry as Redis holds it."""
    body = {name: value for name, value in DEFINITION.items() if name != "price"}
    body |= {"prices": [PRICE], "offered": True, "revision": 1}
    return ModelEntry.model_validate_json(json.dumps(body | changes))


def _dumped(entry: ModelEntry) -> dict[str, Any]:
    return json.loads(entry.model_dump_json())


def _rows(entry: ModelEntry) -> list[tuple[str, str]]:
    return [(str(row.effective_from), str(row.input_per_1m)) for row in entry.prices]


# --- what an input may say --------------------------------------------------------------------


def _refused(raw: str | bytes) -> list[dict[str, Any]]:
    with pytest.raises(InvalidModelError) as caught:
        parse_input(ModelDefinition, raw if isinstance(raw, bytes) else raw.encode())
    assert caught.value.code == "invalid_model"
    return caught.value.problems


@pytest.mark.parametrize(
    ("loc", "value"),
    [
        *((field, value) for field in ("name", "provider_model") for value in (
            "", "7731" + "a" * 197, "space 7731", "tab\t7731", "newline-7731\n",
            "d\u00e9mo-7731", 7731, None,
        )),
        ("provider", "with space 7731"),
        *(("max_output_tokens", value) for value in (0, -7731, "7731", 7731.0, 7731.5, True)),
        # Past any real one; without a bound these would be stored and answered as they are.
        ("max_output_tokens", 1_000_000_001),
        pytest.param("max_output_tokens", 7731 * 10**3996, id="max_output_tokens-4000 digits"),
        ("features.0", ["speech-7731"]),
        ("features", "tools"),
        *((f"price.{field}", {field: value})
          for field in ("input_per_1m", "cached_input_per_1m", "output_per_1m")
          for value in ("-0.7731", "NaN", "Infinity", "0.1234567", "free-7731", "", True, None,
                        "1000000000.000001", "7731e999999995",
                        # Small enough and short enough, once rounded to 28 digits.
                        "1E-999999999", "0E+999999999", "0.1234560000000000000000000000000001")),
        *(("price.cache_write_per_1m", {"cache_write_per_1m": value})
          for value in ("-0.7731", "0.1234567", "free-7731", "")),
        *(("price.currency", {"currency": value}) for value in ("usd", "US", "USDX", "\u20a97", 1)),
        *(("price.effective_from", {"effective_from": value})
          for value in ("2030-13-01", "7731", "2030-01-01T00:00:00", 7731, None)),
    ],
)
def test_a_value_that_breaks_a_rule_is_refused_by_its_field_and_not_repeated(
    loc: str, value: Any
) -> None:
    path = [int(part) if part.isdigit() else part for part in loc.split(".")]
    body = DEFINITION | {path[0]: PRICE | value if path[0] == "price" else value}

    problems = _refused(json.dumps(body))

    assert [problem["loc"] for problem in problems] == [path]
    # Every value long enough to be recognised carries this number.
    assert "7731" not in json.dumps(problems)


@pytest.mark.parametrize("missing", ["name", "provider", "provider_model"])
def test_a_definition_needs_its_name_and_where_it_goes(missing: str) -> None:
    body = {name: value for name, value in DEFINITION.items() if name != missing}

    assert [problem["loc"] for problem in _refused(json.dumps(body))] == [[missing]]


@pytest.mark.parametrize("missing", sorted(PRICE))
def test_a_price_is_stated_whole(missing: str) -> None:
    price = {name: value for name, value in PRICE.items() if name != missing}

    problems = _refused(json.dumps(DEFINITION | {"price": price}))

    assert [problem["loc"] for problem in problems] == [["price", missing]]


@pytest.mark.parametrize("field", ["offered", "prices", "served", "revision", "correct_price"])
def test_a_definition_refuses_a_field_it_does_not_have(field: str) -> None:
    # `offered` changes only through stop, bring back and import.
    assert [p["loc"] for p in _refused(json.dumps(DEFINITION | {field: True}))] == [[field]]


def test_an_unknown_field_of_the_price_is_refused_too_and_every_problem_is_listed() -> None:
    price = PRICE | {"batch_per_1m": "0.50"}
    problems = _refused(json.dumps(DEFINITION | {"name": "", "price": price}))

    assert [problem["loc"] for problem in problems] == [["name"], ["price", "batch_per_1m"]]


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", b"\xff\xfe{"])
def test_a_body_that_is_not_a_json_object_is_refused_the_same_way(raw: str | bytes) -> None:
    assert [problem["loc"] for problem in _refused(raw)] == [[]]


def test_the_edges_of_the_rules_are_accepted() -> None:
    definition = _definition(
        name="!" + "a" * 198 + "~",
        provider_model="team/demo:small@2030",
        max_output_tokens=1_000_000_000,
        features=[],
        price=_price("2030-01-01", input_per_1m="0", cached_input_per_1m=0.000001,
                     output_per_1m="1000000000"),
    )
    assert len(definition.name) == 200
    assert definition.price is not None
    assert _definition(max_output_tokens=1).max_output_tokens == 1

    bare = parse_input(
        ModelDefinition,
        b'{"name": "demo", "provider": "azure", "provider_model": "demo"}',
    )
    assert (bare.max_output_tokens, bare.features, bare.price) == (None, None, None)


@pytest.mark.parametrize("amount", ["1.00", "0.000001", "1E3", "0", "1E9", "999999999.999999"])
def test_an_ordinary_amount_is_kept_as_it_was_sent(amount: str) -> None:
    price = _definition(price=PRICE | {"input_per_1m": amount}).price

    assert price is not None
    # A Decimal writes an exponent with its sign.
    assert price.model_dump(mode="json")["input_per_1m"] == amount.replace("E", "E+")


# --- add, edit, stop, bring back --------------------------------------------------------------


def test_an_added_model_is_offered_with_its_definition() -> None:
    entry = added(None, _definition(), connected=CONNECTED)

    assert _dumped(entry) == {
        "name": "demo-small",
        "provider": "azure",
        "provider_model": "demo-small-eu",
        "max_output_tokens": 8000,
        "features": ["tools"],
        "prices": [PRICE],
        "offered": True,
        "revision": 1,
    }
    with pytest.raises(ModelExistsError):
        added(entry, _definition(), connected=CONNECTED)


def _refuses_the_provider(change: Any) -> None:
    with pytest.raises(InvalidModelError) as caught:
        change()
    (problem,) = caught.value.problems
    assert problem["loc"] == ["provider"]
    assert "gone_7731" not in problem["msg"]


def test_a_model_is_added_only_at_a_connected_provider() -> None:
    _refuses_the_provider(
        lambda: added(None, _definition(provider="gone_7731"), connected=CONNECTED)
    )


def test_an_edit_replaces_the_definition_and_clears_what_it_leaves_out() -> None:
    edit = parse_input(
        ModelEdit,
        b'{"name": "demo-small", "provider": "my_vllm", "provider_model": "demo-2",'
        b' "revision": 1}',
    )

    entry = edited(_stored(offered=False), edit, connected=CONNECTED)

    # The prices stay without a `price`, and `offered` is not an edit's to change.
    assert _dumped(entry) == _dumped(_stored(offered=False)) | {
        "provider": "my_vllm",
        "provider_model": "demo-2",
        "max_output_tokens": None,
        "features": None,
    }


def test_an_edit_based_on_another_revision_is_refused() -> None:
    with pytest.raises(ModelChangedError):
        edited(_stored(revision=3), _edit(revision=2), connected=CONNECTED)


def test_an_edit_a_stop_and_a_return_need_a_stored_model() -> None:
    for change in (
        lambda: edited(None, _edit(), connected=CONNECTED),
        lambda: stopped(None),
        lambda: resumed(None, connected=CONNECTED),
    ):
        with pytest.raises(ModelNotFoundError):
            change()


def test_a_stopped_model_whose_provider_is_gone_can_be_corrected_but_not_moved_or_returned() -> None:
    entry = _stored(provider="gone_7731", offered=False)
    price = _price("2030-01-01", input_per_1m="1.50")

    corrected = edited(
        entry, _edit(provider="gone_7731", price=price, correct_price=True), connected=CONNECTED
    )
    assert _rows(corrected) == [("2030-01-01", "1.50")]

    _refuses_the_provider(lambda: resumed(entry, connected=CONNECTED))
    _refuses_the_provider(
        lambda: edited(_stored(), _edit(provider="gone_7731"), connected=CONNECTED)
    )
    # The way back: a connected provider first, then offered again.
    moved = edited(entry, _edit(provider="my_vllm"), connected=CONNECTED)
    assert resumed(moved, connected=CONNECTED).offered is True


def test_a_model_is_served_when_it_is_offered_and_its_provider_is_connected() -> None:
    assert _stored().served(CONNECTED) is True
    assert _stored(offered=False).served(CONNECTED) is False
    assert _stored().served(["my_vllm"]) is False


# --- the price history ------------------------------------------------------------------------

HISTORY = [_price("2030-01-01"), _price("2030-06-15", input_per_1m="2.00"),
           _price("2030-09-01", input_per_1m="3.00")]


def _repriced(price: dict[str, Any], prices: list[dict[str, Any]] = HISTORY, **changes: Any):
    return edited(_stored(prices=prices), _edit(price=price, **changes), connected=CONNECTED)


@pytest.mark.parametrize(
    ("price", "prices", "rows"),
    [
        # Added today, or later, between and after the rows there are.
        (_price("2030-06-15", input_per_1m="9"), HISTORY[:1],
         [("2030-01-01", "1.00"), ("2030-06-15", "9")]),
        (_price("2030-07-01", input_per_1m="9"), HISTORY,
         [("2030-01-01", "1.00"), ("2030-06-15", "2.00"), ("2030-07-01", "9"),
          ("2030-09-01", "3.00")]),
        # A row that has not started yet is replaced.
        (_price("2030-09-01", input_per_1m="9"), HISTORY,
         [("2030-01-01", "1.00"), ("2030-06-15", "2.00"), ("2030-09-01", "9")]),
        # The first price of a model may have any date.
        (_price("2001-01-01", input_per_1m="9"), [], [("2001-01-01", "9")]),
    ],
)
def test_a_new_price_keeps_the_earlier_rows(
    price: dict[str, Any], prices: list[dict[str, Any]], rows: list[tuple[str, str]]
) -> None:
    assert _rows(_repriced(price, prices)) == rows


@pytest.mark.parametrize(
    ("day", "rows"),
    [
        ("2030-01-01", [("2030-01-01", "9"), ("2030-06-15", "2.00"), ("2030-09-01", "3.00")]),
        # Today's row has applied since 00:00 UTC.
        ("2030-06-15", [("2030-01-01", "1.00"), ("2030-06-15", "9"), ("2030-09-01", "3.00")]),
        # A row added in the past takes days away from the one before it.
        ("2030-06-14", [("2030-01-01", "1.00"), ("2030-06-14", "9"), ("2030-06-15", "2.00"),
                        ("2030-09-01", "3.00")]),
        ("2029-12-31", [("2029-12-31", "9"), ("2030-01-01", "1.00"), ("2030-06-15", "2.00"),
                        ("2030-09-01", "3.00")]),
    ],
)
def test_what_already_applied_changes_only_as_a_correction(
    day: str, rows: list[tuple[str, str]]
) -> None:
    price = _price(day, input_per_1m="9")

    with pytest.raises(PriceAlreadyAppliedError):
        _repriced(price)
    with pytest.raises(PriceAlreadyAppliedError):
        _repriced(price, correct_price=False)
    assert _rows(_repriced(price, correct_price=True)) == rows


def test_the_day_that_decides_is_the_utc_one(monkeypatch: pytest.MonkeyPatch) -> None:
    # 23:30 UTC on 2030-06-15, on a host where it is 08:30 on the 16th.
    instant, local = datetime(2030, 6, 15, 23, 30, tzinfo=UTC), timezone(timedelta(hours=9))

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return instant.astimezone(tz or local)

    class Calendar(date):
        @classmethod
        def today(cls) -> date:
            return Clock.now().date()

    monkeypatch.setattr(model_table, "datetime", Clock)
    monkeypatch.setattr(model_table, "date", Calendar)
    monkeypatch.setattr(model_table, "_utc_today", UTC_TODAY)

    # The 15th has not passed, and the 16th has not started.
    assert _rows(_repriced(_price("2030-06-15", input_per_1m="9"), HISTORY[:1]))[-1] == (
        "2030-06-15", "9"
    )
    tomorrow = _price("2030-06-16")
    replaced = _repriced(tomorrow | {"input_per_1m": "9"}, [HISTORY[0], tomorrow])
    assert _rows(replaced)[-1] == ("2030-06-16", "9")


def test_sending_an_applied_price_unchanged_is_no_correction() -> None:
    # The same amounts written another way: the row stays as it was stored.
    assert _rows(_repriced(_price("2030-01-01", input_per_1m="1.0"))) == [
        ("2030-01-01", "1.00"), ("2030-06-15", "2.00"), ("2030-09-01", "3.00")
    ]


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ({"cache_write_per_1m": "1.25"}, {"cache_write_per_1m": "1.25"}),
        # Free is a price; none stated is no field at all, which an older version can import.
        ({"cache_write_per_1m": "0"}, {"cache_write_per_1m": "0"}),
        ({"cache_write_per_1m": None}, {}),
        ({}, {}),
    ],
)
def test_a_cache_write_price_is_stored_only_when_there_is_one(
    sent: dict[str, Any], kept: dict[str, Any]
) -> None:
    entry = added(None, _definition(price=PRICE | sent), connected=CONNECTED)
    (imported,) = parse_table_file(_file(_file_entry(prices=[PRICE | sent])))

    assert _dumped(entry)["prices"] == _dumped(imported)["prices"] == [PRICE | kept]


def test_a_correction_that_leaves_the_cache_write_price_out_clears_it() -> None:
    stored = [PRICE | {"cache_write_per_1m": "1.25"}]

    assert _dumped(_repriced(PRICE, stored, correct_price=True))["prices"] == [PRICE]


# --- an entry a newer version wrote -----------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        stopped,
        lambda entry: edited(entry, _edit(price=None, features=["vision"]), connected=CONNECTED),
        lambda entry: edited(entry, _edit(price=None, features=None), connected=CONNECTED),
        lambda entry: edited(
            entry,
            _edit(price=_price("2030-01-01", input_per_1m="1.50"), correct_price=True),
            connected=CONNECTED,
        ),
    ],
    ids=["stop", "edit", "edit without features", "price correction"],
)
def test_a_change_keeps_what_this_version_does_not_know(change: Any) -> None:
    newer = _stored(
        context_window=128000,
        region=None,
        features=["tools", "speech"],
        prices=[PRICE | {"batch_per_1m": "0.50"}],
    )

    after = _dumped(change(newer))

    assert after != _dumped(newer)
    assert (after["context_window"], after["region"]) == (128000, None)
    assert "speech" in after["features"]
    assert [row["batch_per_1m"] for row in after["prices"]] == ["0.50"]


def test_features_are_kept_once_each_in_the_tables_order() -> None:
    # Ticked in another order, or twice, they are the same features: no change to record.
    entry = edited(_stored(), _edit(features=["vision", "tools", "vision"]), connected=CONNECTED)

    assert entry.features == ["tools", "vision"]
    assert set(entry.features) < set(FEATURES)


# --- the export file --------------------------------------------------------------------------


def _file_entry(**changes: Any) -> dict[str, Any]:
    entry = _dumped(_stored())
    del entry["revision"]
    return entry | changes


def _file(*models: dict[str, Any], **changes: Any) -> bytes:
    return json.dumps({"version": 1, "models": list(models)} | changes).encode()


def test_a_table_file_gives_its_entries_at_their_first_revision() -> None:
    # Rows a person reordered are put back in date order.
    entries = parse_table_file(
        _file(_file_entry(prices=list(reversed(HISTORY))), _file_entry(name="b", offered=False))
    )

    assert [(entry.name, entry.offered, entry.revision) for entry in entries] == [
        ("demo-small", True, 1), ("b", False, 1)
    ]
    assert [row for row, _amount in _rows(entries[0])] == ["2030-01-01", "2030-06-15", "2030-09-01"]
    assert parse_table_file(_file()) == []


def test_a_file_of_another_kind_is_refused_without_a_long_list() -> None:
    def problems(raw: bytes) -> list[dict[str, Any]]:
        with pytest.raises(InvalidModelError) as caught:
            parse_table_file(raw)
        return caught.value.problems

    # Four fields missing in each: 1,000 problems are listed, 1,004 are not.
    assert len(problems(_file(*[{}] * 250))) == 1000
    (told,) = problems(_file(*[{}] * 251))
    assert told["loc"] == []
    assert "more than 1000 problems" in told["msg"].lower()
    assert "right file" in told["msg"]


def test_a_table_file_holds_at_most_10000_models() -> None:
    models = [_file_entry(name=f"demo-{number}") for number in range(10_001)]

    assert len(parse_table_file(_file(*models[:-1]))) == 10_000
    with pytest.raises(InvalidModelError) as caught:
        parse_table_file(_file(*models))
    (told,) = caught.value.problems
    assert told["loc"] == ["models"]
    assert "10000" in told["msg"]


def test_a_table_file_stores_features_as_an_add_does() -> None:
    (entry,) = parse_table_file(_file(_file_entry(features=["vision", "tools", "vision"])))

    assert entry.features == ["tools", "vision"]


@pytest.mark.parametrize(
    ("raw", "locs"),
    [
        (
            _file(
                _file_entry(),
                _file_entry(name="has space 7731"),
                _file_entry(name="c", prices=[PRICE, PRICE]),
                # Its name is taken by the first, and another field is wrong as well.
                _file_entry(max_output_tokens=0),
            ),
            [["models", 1, "name"], ["models", 2, "prices"], ["models", 3, "name"],
             ["models", 3, "max_output_tokens"]],
        ),
        # What a newer version may have written, and what the file never holds.
        (
            _file(_file_entry(context_window=7731, revision=1, features=["speech-7731"])),
            [["models", 0, "features", 0], ["models", 0, "context_window"],
             ["models", 0, "revision"]],
        ),
        (_file(version=2), [["version"]]),
        (b'{"version": 1}', [["models"]]),
        (b"not json 7731", [[]]),
    ],
)
def test_every_problem_of_a_table_file_is_listed_with_its_position(
    raw: bytes, locs: list[list[str | int]]
) -> None:
    with pytest.raises(InvalidModelError) as caught:
        parse_table_file(raw)

    assert sorted(p["loc"] for p in caught.value.problems) == sorted(locs)
    assert "7731" not in json.dumps(caught.value.problems)
