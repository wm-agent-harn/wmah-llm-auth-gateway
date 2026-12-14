"""How the admin app writes a CSV export (#95): the cells, the file's first bytes and its name.

Pure functions only; the routes that stream the files are in app.py.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"
# The file starts with a UTF-8 byte-order mark: Excel reads a CSV as UTF-8 only with one, and
# otherwise shows the Korean of owners and labels in the machine's ANSI code page.
UTF8_BOM = "\ufeff"
# A text cell starting with one of these is a formula to a spreadsheet (OWASP "CSV Injection").
# Labels, projects and owners are typed by people, so such a cell is written with a leading
# apostrophe, which a spreadsheet shows as text and does not run.
FORMULA_LEADING_CHARACTERS = frozenset({"=", "+", "-", "@", "\t", "\r"})
FORMULA_ESCAPE = "'"
# The period in an export's file name: UTC to the second, digits and the letters T and Z only,
# so the name is plain ASCII inside RFC 6266's quoted filename -- no escaping, no filename*.
FILENAME_TIME_FORMAT = "%Y%m%dT%H%M%SZ"


def neutralize_formula(text: str) -> str:
    """`text` as a spreadsheet must show it: with FORMULA_ESCAPE in front when it would
    otherwise start a formula, unchanged when it would not."""
    return FORMULA_ESCAPE + text if text[:1] in FORMULA_LEADING_CHARACTERS else text


def csv_cell(value: Any, *, json_text: bool = False) -> Any:
    """One value as its cell: None is an empty cell; with `json_text` (a jsonb column) the value
    is compact JSON text; a text cell is neutralized. Numbers are left as they are."""
    if value is None:
        return ""
    if json_text:
        value = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if isinstance(value, str):
        return neutralize_formula(value)
    return value


def csv_text(
    columns: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
    *,
    header: bool,
    json_columns: Collection[str] = frozenset(),
) -> str:
    """`rows` as CSV lines (RFC 4180: CRLF, a field quoted only when it holds a comma, a quote
    or a line break), their fields in `columns` order, after a header line of the column names
    when `header` is set."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    if header:
        writer.writerow(columns)
    writer.writerows(
        [csv_cell(row[name], json_text=name in json_columns) for name in columns] for row in rows
    )
    return buffer.getvalue()


def export_filename(kind: str, since: datetime, until: datetime) -> str:
    """lag-<kind>_<since>_<until>.csv, both ends in UTC. OverflowError when an end has no UTC
    instant a datetime can hold (a day of year 1 east of UTC, of year 9999 west of it)."""
    ends = (end.astimezone(UTC).strftime(FILENAME_TIME_FORMAT) for end in (since, until))
    return f"lag-{kind}_{'_'.join(ends)}.csv"


def attachment(filename: str) -> str:
    """The Content-Disposition of a download under `filename` (ASCII, no quote or backslash)."""
    return f'attachment; filename="{filename}"'
