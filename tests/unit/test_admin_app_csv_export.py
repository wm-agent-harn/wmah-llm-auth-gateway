"""The admin app's CSV exports (#95): how a cell is written, the file's name, and the routes'
parameters. What the routes send is proven against PostgreSQL in
tests/integration/test_admin_app_audit_pg.py."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from llm_auth_gateway.admin_app.app import (
    API_PREFIX,
    LAST_USED_WAIT_SECONDS,
    create_app,
)
from llm_auth_gateway.admin_app.audit_pg import PG_STATEMENT_TIMEOUT_SECONDS
from llm_auth_gateway.admin_app.csv_export import (
    attachment,
    csv_cell,
    csv_text,
    export_filename,
    neutralize_formula,
)
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from tests.conftest import ADMIN_PORT, SENTINEL_PEPPER, UNUSED_DSN, UNUSED_REDIS_URL

# OWASP "CSV Injection": the characters a spreadsheet starts a formula with. Listed here by
# hand, not imported, so the list in csv_export.py is checked rather than restated.
FORMULA_STARTS = ["=", "+", "-", "@", "\t", "\r"]


# --- the formula rule -----------------------------------------------------------------------


@pytest.mark.parametrize("start", FORMULA_STARTS)
def test_a_cell_that_would_start_a_formula_gets_a_leading_apostrophe(start: str) -> None:
    assert neutralize_formula(f"{start}HYPERLINK(1)") == f"'{start}HYPERLINK(1)"
    assert neutralize_formula(start) == f"'{start}"


@pytest.mark.parametrize(
    "safe",
    ["", "plain", "김민지", "'quoted already", " =after a space", "1=2", "a-b", "\n=x", "k-1"],
)
def test_a_cell_that_starts_no_formula_is_left_as_it_is(safe: str) -> None:
    assert neutralize_formula(safe) == safe


def test_a_cell_is_empty_for_none_untouched_for_a_number_and_neutralized_for_text() -> None:
    assert csv_cell(None) == ""
    assert csv_cell(None, json_text=True) == ""
    assert csv_cell(0) == 0
    assert csv_cell(429) == 429
    assert csv_cell("=1+1") == "'=1+1"


def test_a_jsonb_cell_is_compact_json_text_neutralized_after_it_is_serialised() -> None:
    assert csv_cell({"kind": "admin_ui", "id": "김"}, json_text=True) == (
        '{"kind":"admin_ui","id":"김"}'
    )
    # A JSON number that starts with a minus sign is text by then, and text starting with "-".
    assert csv_cell(-5, json_text=True) == "'-5"
    # A JSON string keeps its quotes, so it starts with one and is no formula.
    assert csv_cell("=1", json_text=True) == '"=1"'


def test_csv_text_writes_the_header_then_the_rows_in_column_order_with_crlf() -> None:
    rows = [
        {"b": 1, "a": "x", "c": None},
        {"a": 'comma, "quote"\nnew line', "b": 2, "c": {"k": [1, 2]}},
    ]

    text = csv_text(["a", "b", "c"], rows, header=True, json_columns={"c"})

    assert text.split("\r\n")[:2] == ["a,b,c", "x,1,"]
    assert text.endswith("\r\n")
    parsed = list(csv.reader(io.StringIO(text, newline="")))
    assert parsed == [
        ["a", "b", "c"],
        ["x", "1", ""],
        ['comma, "quote"\nnew line', "2", '{"k":[1,2]}'],
    ]
    assert csv_text(["a"], [{"a": "y"}], header=False) == "y\r\n"


# --- the file name --------------------------------------------------------------------------


def test_the_file_name_carries_the_period_in_utc_as_plain_ascii() -> None:
    seoul = timezone(timedelta(hours=9))
    name = export_filename(
        "audit", datetime(2026, 12, 14, 9, 0, tzinfo=seoul), datetime(2026, 12, 15, tzinfo=UTC)
    )

    assert name == "lag-audit_20261214T000000Z_20261215T000000Z.csv"
    assert name.isascii()
    assert attachment(name) == f'attachment; filename="{name}"'


def test_an_end_with_no_utc_instant_a_datetime_holds_is_an_overflow() -> None:
    first_day_east = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=9)))

    with pytest.raises(OverflowError):
        export_filename("audit", first_day_east, datetime(1, 1, 2, tzinfo=UTC))


# --- the routes' parameters -----------------------------------------------------------------

OPERATOR = format_operator("alice", "alice-password-for-unit-tests")


def _routes(ui_dist: Path) -> dict[str, APIRoute]:
    (ui_dist / "index.html").write_text("<!doctype html>")
    app = create_app(
        AdminAppSettings(
            operators=OPERATOR,
            secret_pepper=SENTINEL_PEPPER,
            redis_url=UNUSED_REDIS_URL,
            database_url=UNUSED_DSN,
            ui_dist=ui_dist,
            port=ADMIN_PORT,
        )
    )
    return {route.path: route for route in app.routes if isinstance(route, APIRoute)}


def _query(route: APIRoute) -> dict[str, tuple[bool, object, list[str]]]:
    """Each query parameter: whether it is required, its type, and its constraints."""
    return {
        field.name: (
            field.field_info.is_required(),
            field.field_info.annotation,
            sorted(repr(item) for item in field.field_info.metadata),
        )
        for field in route.dependant.query_params
    }


def test_the_audit_export_takes_the_searchs_parameters_but_its_page(tmp_path: Path) -> None:
    # Validated alike, so the file holds what the search would page through -- a filter the
    # search gained and the export lacked would be ignored, and every row exported.
    routes = _routes(tmp_path)
    search = _query(routes[f"{API_PREFIX}/audit"])
    export = _query(routes[f"{API_PREFIX}/audit/export"])

    page = {"limit", "cursor"}
    assert page <= set(search)
    assert export == {name: spec for name, spec in search.items() if name not in page}


def test_the_summary_export_takes_exactly_the_summarys_parameters(tmp_path: Path) -> None:
    routes = _routes(tmp_path)

    assert _query(routes[f"{API_PREFIX}/usage/summary/export"]) == _query(
        routes[f"{API_PREFIX}/usage/summary"]
    )


def test_the_key_list_gives_up_on_last_use_well_before_postgresql_would() -> None:
    # Past the statement timeout PostgreSQL cancels the read itself; the list's own bound must
    # end the wait first, or it bounds nothing.
    assert 0 < LAST_USED_WAIT_SECONDS < PG_STATEMENT_TIMEOUT_SECONDS
