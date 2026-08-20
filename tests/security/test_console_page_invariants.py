from __future__ import annotations

import re
from pathlib import Path

from llm_auth_gateway.page import CONSOLE_PAGE_HTML


REPO_ROOT = Path(__file__).resolve().parents[2]

# Anything that would make the browser fetch from — or post to — another origin. `action` is
# here for a form the page does not have yet: this pattern exists to catch the edit that adds
# one, not only the code as it stands.
EXTERNAL_URL_PATTERN = re.compile(
    r"""(?:src|href|action)\s*=\s*["'](?:https?:)?//""", re.IGNORECASE
)
# Bound to the fetch option, not the bare string: "same-origin" appearing anywhere in the
# page would otherwise satisfy the assertion. The page assigns it (`options.credentials =`),
# so `=` has to be accepted alongside the object-literal `:`.
CREDENTIALS_PATTERN = re.compile(r"""credentials\s*[:=]\s*["']same-origin["']""")

DOM_INJECTION_SINKS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function(",
)


def page_code() -> str:
    """The page with comments stripped.

    Scanning the raw source would match the very comments that explain why a construct is
    avoided — the page documents the storage prohibition in prose, so a naive substring ban
    fails on its own rationale.
    """
    lines = []
    for line in CONSOLE_PAGE_HTML.splitlines():
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        lines.append(line.split("//", 1)[0] if "//" in line and "://" not in line else line)
    return "\n".join(lines)


def test_page_loads_nothing_from_another_origin() -> None:
    # AC-22. A compromised CDN would be able to read the one-shot secret while it is on
    # screen, so the page has no external dependency at all.
    assert EXTERNAL_URL_PATTERN.search(CONSOLE_PAGE_HTML) is None


def test_page_never_uses_a_dom_injection_sink() -> None:
    # The CSP has to allow inline script, so textContent-only rendering is what actually
    # stops a crafted label or project name from executing.
    code = page_code()
    for sink in DOM_INJECTION_SINKS:
        assert sink not in code, f"page uses {sink}"
    assert "textContent" in code


def test_page_declares_a_restrictive_csp() -> None:
    assert "Content-Security-Policy" in CONSOLE_PAGE_HTML
    assert "default-src 'none'" in CONSOLE_PAGE_HTML
    assert "connect-src 'self'" in CONSOLE_PAGE_HTML
    # unsafe-eval would defeat the point of banning the injection sinks above.
    assert "unsafe-eval" not in CONSOLE_PAGE_HTML


def test_page_never_persists_the_secret_in_browser_storage() -> None:
    # AC-21. The page is reachable from the public internet; browser storage outlives the
    # tab and would turn a one-shot value into a durable one.
    code = page_code()
    for store in ("localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert store not in code, f"page touches {store}"


def test_page_sends_credentials_same_origin_only() -> None:
    assert CREDENTIALS_PATTERN.search(page_code()) is not None


def test_readme_separates_the_admin_ui_from_the_developer_console() -> None:
    # AC-23. Without this, a reader hits "admin web UI/dashboard" in the out-of-scope list
    # and concludes the console contradicts it.
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "MVP 비범위" in readme
    scope_line = next(line for line in readme.splitlines() if "MVP 비범위" in line)
    assert "admin web UI" in scope_line
    # The distinction has to be stated somewhere a reader of that line will find it.
    assert "개발자 셀프서비스 콘솔" in readme


# --- WCAG 2.2 A+AA conformance (#36) --------------------------------------------------
# These pin the three failures the audit found. Each was measured in a real browser
# before and after the fix; what a static test can hold is the markup that produced the
# measurement, so that is what it holds.

def test_every_element_the_page_writes_into_can_be_announced() -> None:
    """SC 4.1.3 Status Messages (AA).

    A status message has to carry its role in the source: assistive technology needs the
    live region to exist *before* text lands in it. The one-time secret is the case that
    matters most -- it is shown once and cannot be retrieved, so an unannounced reveal is
    unrecoverable rather than merely inconvenient.
    """
    for element_id, role in [
        ("login-error", "alert"),
        ("issue-error", "alert"),
        ("password-error", "alert"),
        ("page-status", "status"),
        ("keys-empty", "status"),
        ("secret-box", "status"),
    ]:
        assert f'id="{element_id}"' in CONSOLE_PAGE_HTML
        anchor = CONSOLE_PAGE_HTML.split(f'id="{element_id}"', 1)[1][:60]
        assert f'role="{role}"' in anchor, f"{element_id} must declare role={role} in source"


def test_each_row_button_names_the_key_it_acts_on() -> None:
    """SC 4.1.2 Name, Role, Value (A).

    Every row renders a button reading "Revoke". Without a per-row accessible name the
    only thing announced is that there are N identical buttons.
    """
    assert 'setAttribute("aria-label", "Revoke key " + key.kid)' in CONSOLE_PAGE_HTML


def test_the_key_table_scrolls_inside_itself_not_the_page() -> None:
    """SC 1.4.10 Reflow (AA).

    A six-column table is exempt as content needing two-dimensional layout -- the table.
    The page is not exempt, so the scroll has to be contained. `overflow-x` alone does not
    contain it: a fieldset defaults to min-inline-size:min-content and grows to the table's
    intrinsic width, leaving the scroll container never narrower than its content. Measured
    at a 320px viewport, page scrollWidth was 690 before min-width:0 and 320 after.
    """
    assert '<div class="table-scroll">' in CONSOLE_PAGE_HTML
    assert ".table-scroll { overflow-x: auto; max-width: 100%; }" in CONSOLE_PAGE_HTML
    fieldset_rule = [line for line in CONSOLE_PAGE_HTML.splitlines()
                     if line.strip().startswith("fieldset {")]
    assert fieldset_rule, "fieldset rule not found"
    assert "min-width: 0" in fieldset_rule[0], "fieldset must be allowed to shrink"


def test_the_key_table_exposes_its_structure() -> None:
    """SC 1.3.1 Info and Relationships (A) -- header cells and a caption."""
    assert "<caption" in CONSOLE_PAGE_HTML
    assert CONSOLE_PAGE_HTML.count('<th scope="col">') == 6


def test_revoking_a_key_is_confirmed_before_it_happens() -> None:
    """SC 3.3.4 Error Prevention (AA).

    Revoking deletes user-controllable data and is not reversible: the key is dead and
    every consumer has to be re-keyed. The SC offers reversible / checked / confirmed;
    only the third is available here, so the page must ask before it acts.
    """
    revoke_body = CONSOLE_PAGE_HTML.split("function revoke(kid)", 1)[1].split("\n  }", 1)[0]
    # The exact guard shape, not merely the presence of the call: `if (false && !confirm(...))`
    # keeps the string and loses the guard, and a substring check would pass on it. A static
    # test cannot execute the branch, so what it can hold is the shape that makes the branch
    # unconditional -- anything that weakens it has to change these characters.
    assert "if (!window.confirm(" in revoke_body, "revoke must be guarded by a bare negated confirm"
    assert revoke_body.index("if (!window.confirm(") < revoke_body.index("/revoke"), \
        "the confirm must run before the request is issued"
    assert "return;" in revoke_body, "declining the confirm must stop the request"


def test_the_page_script_survives_the_template_round_trip() -> None:
    """The served page has to be valid JavaScript, which the string checks above cannot see.

    This module is a Python string holding JS, so a `\\n` written into a JS string literal
    becomes a real newline when Python loads it -- and a real newline inside a JS string is
    a SyntaxError that kills the whole script. Every check in this file passed while the
    page was dead. Node is not a dependency here, so the guard is narrower than a parse:
    no string literal on a `window.confirm`/`window.alert` line may contain a raw newline.
    """
    for line in CONSOLE_PAGE_HTML.splitlines():
        if "window.confirm(" in line or "window.alert(" in line:
            assert line.count('"') % 2 == 0, f"unterminated string literal: {line[:80]}"


def test_revoke_only_announces_success_the_server_granted() -> None:
    """`fetch()` fulfills on 4xx and 5xx, so a bare `.then` reports failures as success.

    The announcement goes into a live region and describes an irreversible action, so a
    false one is read aloud and cannot be walked back. Every other handler on this page
    already checks `response.ok`; this pins revoke to the same rule.
    """
    revoke_body = CONSOLE_PAGE_HTML.split("function revoke(kid)", 1)[1].split("\n  }", 1)[0]
    assert "if (!response.ok)" in revoke_body, "revoke must check response.ok"
    assert revoke_body.index("if (!response.ok)") < revoke_body.index('" revoked."'), \
        "the ok check must precede the success announcement"
    assert "Could not revoke key" in revoke_body, "a refused revoke must say so"
