"""What the console page holds about 「내 사용량」 (#129): where it sits, what it says while it is
read, whose answer it draws, and how it writes an amount.

Like the other console-page tests these read the delivered page; admin-ui/console-e2e/usage.spec.ts
drives it in a browser.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.security.test_console_page_invariants import STATIC_MARKUP, _branch_body, _open_tag
from tests.security.test_console_page_presentation import _function_body, _rules_for
from tests.unit.test_console_page_behaviour import (
    CODE,
    GUARD,
    HEAD,
    _assert_in_order,
    _listener,
    _logout,
    _normalised,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
# Read, never written: the admin app writes the same amounts, and the two have to agree.
ADMIN_LIB = REPO_ROOT / "admin-ui" / "src" / "lib"

READING = "사용량을 불러오는 중입니다."
NOTHING = "이 기간에 사용한 기록이 없습니다."
FAILED = "사용량을 불러오지 못했습니다. 잠시 후 다시 시도하세요."
SINCE = " 도중부터 모은 사용량입니다. 그 전에 쓴 것은 들어 있지 않습니다."
ESTIMATE = (
    "금액은 단가로 계산한 추정치이며 실제 청구액과 다를 수 있습니다. "
    "날짜는 UTC 기준이라 한국 시각 오전 9시에 바뀝니다."
)
LATEST = "if (read !== usageRead) { return; }"
REQUEST = 'api("/console/usage" + "?days=" + days)'


def _section() -> str:
    parts = STATIC_MARKUP.split("<legend>내 사용량</legend>", 1)
    assert len(parts) == 2, "the usage section is gone from the markup"
    return parts[1].split("</fieldset>", 1)[0]


def _load() -> str:
    return _function_body("function loadUsage(days) {")


def test_the_table_is_named_and_scrolls_inside_itself() -> None:
    """The key table's rules (1.3.1, 1.4.10, 2.1.1) for the second table: header cells and a
    caption, and a scroll area of its own that the keyboard reaches by name. It is not a
    .table-scroll, whose rows become cards below 700px. The amount's hidden comma is absolute, so
    the area has to be what it is placed against."""
    section = _section()
    headers = re.findall(r'<th scope="col">([^<]*)</th>', section)
    assert headers == ["key", "모델", "요청", "토큰", "금액(추정)"]
    assert len(re.findall(r"<th\b", section)) == len(headers)
    assert '<caption class="visually-hidden">' in section

    region = _open_tag("my-usage-table")
    assert region in section
    for attribute in ('tabindex="0"', 'role="region"', 'aria-label="내 사용량 표, 가로로 스크롤할 수 있음"'):
        assert attribute in region, f"the usage table's scroll area lacks {attribute}"
    assert 'class="scroll-x hidden"' in region, "an empty table is on screen from the start"
    rule = _rules_for(".scroll-x")[0]
    assert ("overflow-x", "auto") in rule and ("position", "relative") in rule


def test_the_section_says_the_amounts_are_estimates_and_the_days_are_utc() -> None:
    assert f'<p class="note">{ESTIMATE}</p>' in _section()


def test_a_sign_in_reads_thirty_days_and_each_button_reads_its_own() -> None:
    shown = _function_body("function showApp(session) {")
    _assert_in_order(shown, ("clearSignedInView();", "loadKeys();", "loadUsage(30);"), "showApp")
    for days in (7, 30):
        assert _normalised(_listener(f"my-usage-{days}", "click")) == f"loadUsage({days});"
        assert f'>최근 {days}일</button>' in _section()
        pressed = f'$("my-usage-{days}").setAttribute("aria-pressed", String(days === {days}));'
        assert pressed in _load(), f"the {days}-day button does not say whether it is chosen"


def test_a_read_takes_the_last_rows_down_and_says_it_is_reading_before_it_leaves() -> None:
    """Not yet known and nothing used are different sentences, and a period's rows never stand
    under another period's button."""
    load = _load()
    _assert_in_order(
        load,
        (
            "var generation = signedInGeneration;",
            "usageDays = days;",
            "usageRead += 1;",
            "var read = usageRead;",
            "clearMyUsage();",
            f'text($("my-usage-status"), "{READING}");',
            REQUEST,
        ),
        "loadUsage",
    )
    assert f'text($("my-usage-status"), empty ? "{NOTHING}" : "");' in load
    assert '$("my-usage-table").classList.toggle("hidden", empty);' in load


def test_only_the_last_read_of_the_current_sign_in_is_written() -> None:
    """An answer can outlive the sign-in it was asked under, and the period it was asked for:
    neither its rows nor its failure may be written over what is on screen since."""
    load = _load()
    drawn = _branch_body(load, "return response.json().then(function (body)")
    failed = _branch_body(load, "var failed = function ()")
    for body in (drawn, failed):
        assert _normalised(body).startswith(f"{GUARD} {LATEST}"), _normalised(body)[:160]
    assert _normalised(failed) == f'{GUARD} {LATEST} text($("my-usage-status"), "{FAILED}");'
    assert "var usageRead = 0;" in HEAD
    writes = re.findall(r"\busageRead\s*(?:=(?!=)|\+=)[^;]*;", CODE)
    assert writes == ["usageRead = 0;", "usageRead += 1;"], writes


def test_a_failed_read_is_said_in_the_section_and_nowhere_else() -> None:
    """A session that ended goes where every signed-in path sends it; any other refusal, an
    answer that cannot be read and no answer at all are one sentence beside the table, and the
    key list and its status line are left alone."""
    load = _load()
    assert "if (!handledSessionEnd(response, code, generation)) { failed(); }" in load
    assert load.rstrip().endswith("}).then(null, failed);")
    assert "announce(" not in load and '$("page-status")' not in load
    assert CODE.count(FAILED) == 1


def test_an_answer_never_closes_the_revoke_dialog() -> None:
    """Everything else that writes outside the dialog closes it first. Usage is no news worth
    taking a question away from someone about to answer it."""
    load = _load()
    for step in ("yieldRevokeDialog", "dismissRevokeDialog", ".focus("):
        assert step not in load, f"loadUsage does {step}"


def test_a_refused_logout_reads_the_usage_again() -> None:
    """The click ends the sign-in, so an answer still out is dropped; without another read the
    section would say it is reading for as long as the page is open."""
    _, failed, _, _ = _logout()
    _assert_in_order(failed, (GUARD, "loadKeys();", "loadUsage(usageDays);"), "the failure arm")


def test_the_day_counting_started_is_written_in_utc() -> None:
    """The server's days are UTC days. In the reader's own zone west of it, midnight UTC is the
    day before."""
    assert 'timeZone: "UTC"' in _function_body("function usageDay(day) {")
    said = f'body.counted_from ? usageDay(body.counted_from) + "{SINCE}" : ""'
    assert f'text($("my-usage-since"), {said});' in _load()


def test_the_amounts_are_written_as_the_admin_app_writes_them() -> None:
    """The same request on both screens: the same digits, the same words for what is missing."""
    money = _function_body("function money(item) {")
    cell = _function_body("function costCell(counts, reasons) {")
    admin_format = (ADMIN_LIB / "format.ts").read_text(encoding="utf-8")
    admin_usage = (ADMIN_LIB / "usage.ts").read_text(encoding="utf-8")

    formats = re.findall(
        r"MONEY_FORMAT = new Intl\.NumberFormat\(UI_LOCALE, \{\s*"
        r"minimumFractionDigits: (\d),\s*maximumFractionDigits: (\d),\s*\}\)",
        admin_format,
    )
    assert formats == [("2", "2"), ("2", "4")], formats
    assert "value < 1 ? SMALL_MONEY_FORMAT : MONEY_FORMAT" in admin_format
    assert "minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2" in money
    smallest = re.search(r"const SMALLEST_MONEY = ([\d.]+)$", admin_format, re.M)
    assert smallest
    assert f"if (value < {smallest.group(1)})" in money and f'" {smallest.group(1)} 미만"' in money
    for source in (money, admin_format):
        assert "if (value === 0)" in source

    for word in ("단가 없음", "토큰 기록 없음", "건 제외", "—"):
        assert word in admin_usage, f"the admin app no longer says {word}"
        assert word in cell, f"the console does not say {word}"
