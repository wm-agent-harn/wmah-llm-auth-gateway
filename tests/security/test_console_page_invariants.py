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
    # The CSP admits only the page's own inline script and stylesheet, by their hashes, so
    # injected markup could not run script of its own -- but it could still become markup.
    # textContent-only rendering is what keeps a crafted label or project name from that.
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
    # AC-23, revised by #62: the admin web UI left the out-of-scope list and became the
    # separate admin app. A reader of that list has to find, on the very next line, where
    # the admin screen went and that the developer console is a different screen again.
    docs = REPO_ROOT / "docs"
    lines = (docs / "security-boundary.md").read_text(encoding="utf-8").splitlines()

    at = next(index for index, line in enumerate(lines) if "MVP 비범위" in line)
    assert "admin web UI" not in lines[at]
    assert "[관리 앱](admin-app.md#관리-앱)" in lines[at + 1]
    assert "개발자 셀프서비스 콘솔" in lines[at + 1]
    # The link has somewhere to land.
    assert "## 관리 앱" in (docs / "admin-app.md").read_text(encoding="utf-8").splitlines()


# --- WCAG 2.2 A+AA conformance (#36) --------------------------------------------------
# Each of these pins a criterion that was measured failing in Chromium and measured passing
# after the fix. What a static test can hold is the markup that produced the measurement,
# so these assert on the delivered markup rather than on the rendered result -- and they use
# the helpers above, because a check against the raw page passes on a commented-out guard.

STATIC_MARKUP = CONSOLE_PAGE_HTML.split("<script>", 1)[0]
"""Everything the browser has before a line of JS runs. A role attached later by script is
not the same guarantee: the audit covers the page as delivered."""


def _open_tag(element_id: str) -> str:
    """The opening tag carrying this id, so an attribute is asserted *on that element*."""
    match = re.search(rf'<[a-z]+\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', STATIC_MARKUP)
    assert match, f"no element with id={element_id} in the delivered markup"
    return match.group(0)


def _revoke_body() -> str:
    """The revoke function with comments stripped, so a commented-out guard cannot pass."""
    return page_code().split("function revoke(kid)", 1)[1].split("\n  }", 1)[0]


def _branch_body(code: str, header: str) -> str:
    """The braces belonging to one `if`, so an assertion cannot be met from elsewhere.

    Searching the whole function lets an unrelated occurrence satisfy the check: revoke now
    has two `return;` statements and two references to the failure message, so `"return;" in
    body` stayed true after the guard's own return was deleted. A branch check has to read
    that branch.
    """
    start = code.index("{", code.index(header) + len(header)) + 1
    depth, index = 1, start
    while depth:
        if code[index] == "{":
            depth += 1
        elif code[index] == "}":
            depth -= 1
        index += 1
    return code[start:index - 1]


def test_every_element_the_page_writes_into_can_be_announced() -> None:
    """SC 4.1.3 Status Messages (AA).

    A status message carries its role in the source: assistive technology needs the live
    region to exist before text lands in it. The one-time secret is the case that matters
    most -- shown once, never retrievable, so an unannounced reveal is unrecoverable.
    """
    for element_id, role in [
        ("login-error", "alert"),
        ("issue-error", "alert"),
        ("password-error", "alert"),
        ("page-status", "status"),
        ("keys-empty", "status"),
        ("my-usage-since", "status"),
        ("my-usage-status", "status"),
        ("secret-box", "status"),
    ]:
        assert f'role="{role}"' in _open_tag(element_id), \
            f"{element_id} must declare role={role} on its own opening tag, in the markup"


def test_the_secret_region_is_rendered_before_the_secret_is_written_into_it() -> None:
    """SC 4.1.3, the half a role attribute does not buy.

    A live region inside display:none is not in the accessibility tree. Writing the secret
    while the box is hidden and revealing it afterwards is a style change on an ancestor,
    not a text change inside a rendered region, and is not reliably announced. Order is the
    load-bearing part, so order is what this holds.
    """
    code = page_code()
    reveal = code.index('$("secret-box").classList.remove("hidden")')
    write = code.index('text($("secret-value"), body.secret)')
    assert reveal < write, "the secret box must be rendered before the secret is written"


def test_each_row_button_names_the_key_it_acts_on() -> None:
    """SC 4.1.2 Name, Role, Value (A) -- every row's button reads "Revoke" on its own."""
    assert 'setAttribute("aria-label", "key 폐기: " + key.kid)' in page_code()


def test_the_key_table_scrolls_inside_itself_not_the_page() -> None:
    """SC 1.4.10 Reflow (AA).

    A six-column table is exempt as content needing two-dimensional layout; the page is not.
    `overflow-x` alone does not contain it -- a fieldset defaults to min-inline-size:
    min-content and grows to the table's intrinsic width, so the scroll container is never
    narrower than its content. Measured at 320px: page scrollWidth 690 before min-width:0,
    320 after.
    """
    assert 'class="table-scroll"' in STATIC_MARKUP
    assert re.search(r"\.table-scroll\s*\{[^}]*overflow-x:\s*auto", CONSOLE_PAGE_HTML), \
        "the table wrapper must establish a horizontal scroll container"
    assert re.search(r"\bfieldset\s*\{[^}]*min-width:\s*0", CONSOLE_PAGE_HTML), \
        "the fieldset must be allowed to shrink, or the wrapper never scrolls"


def test_the_scrollable_region_is_reachable_by_keyboard() -> None:
    """SC 2.1.1 Keyboard (A).

    Once every key is revoked no row renders a button, so the scroll container holds nothing
    focusable and its off-screen columns have no keyboard path. A scrollable region needs to
    be focusable in its own right, and a focusable region needs a name.
    """
    tag = _open_tag_by_class("table-scroll")
    assert 'tabindex="0"' in tag, "the scroll container must be focusable"
    assert 'role="region"' in tag and "aria-label=" in tag, \
        "a focusable region needs a role and an accessible name"


def _open_tag_by_class(class_name: str) -> str:
    match = re.search(rf'<[a-z]+\b[^>]*\bclass="[^"]*\b{re.escape(class_name)}\b[^"]*"[^>]*>',
                      STATIC_MARKUP)
    assert match, f"no element with class={class_name}"
    return match.group(0)


def test_the_key_table_exposes_its_structure() -> None:
    """SC 1.3.1 Info and Relationships (A) -- header cells and a caption."""
    assert "<caption" in STATIC_MARKUP
    headers = re.findall(r"<th\b[^>]*>", STATIC_MARKUP)
    assert headers, "the key table has no header cells"
    assert all('scope="col"' in h for h in headers), \
        "every header cell must say what it heads"


def test_revoking_a_key_is_confirmed_before_it_happens() -> None:
    """SC 3.3.4 Error Prevention (AA).

    Revoking deletes user-controllable data and is not reversible: the key is dead and every
    consumer has to be re-keyed. Of reversible / checked / confirmed only the third is
    available, so the page must ask before it acts. Asserted against comment-stripped code:
    commenting the guard out leaves every substring in place.
    """
    body = _revoke_body()
    assert "if (kid !== confirmed)" in body, "revoke must be guarded by the confirmed-kid check"
    assert body.index("if (kid !== confirmed)") < body.index("/revoke"), \
        "the confirm must run before the request is issued"
    declined = _branch_body(body, "if (kid !== confirmed)")
    assert "return;" in declined, "declining the confirm must stop the request in that branch"


def test_only_a_person_pressing_confirm_can_satisfy_the_revoke_guard() -> None:
    """SC 3.3.4, the half the guard above does not hold on its own.

    `if (kid !== confirmed)` means "the person confirmed" only while two facts hold:
    confirmedRevokeKid gets a value in exactly one place (the dialog's key 폐기 listener), and
    no script presses a button. A second setter, or a scripted click on key 폐기, would pass
    the guard for a revoke nobody confirmed -- so the security tier holds both, against
    comment-stripped code like its neighbours.
    """
    code = page_code()
    assignments = re.findall(r"\bconfirmedRevokeKid\s*=(?!=)\s*([^;]+);", code)
    assert assignments, "confirmedRevokeKid is never assigned"
    setters = [value for value in assignments if value.strip() != "null"]
    assert setters == ["kid"], f"confirmedRevokeKid is given a value {len(setters)} times"
    # One setter is not enough on its own: moved into openRevokeDialog, it would confirm on
    # opening. It has to be the key 폐기 button's own click listener that sets it.
    confirm = _branch_body(code, '$("revoke-confirm").addEventListener("click", function ()')
    assert "confirmedRevokeKid = kid;" in confirm, \
        "the one setter is not in the key 폐기 button's click listener"
    assert ".click(" not in code, "a script presses a button for the person"
    assert "dispatchEvent(" not in code, "a script dispatches an event for the person"


def test_revoke_only_announces_success_the_server_granted() -> None:
    """`fetch()` fulfills on 4xx and 5xx, so a bare `.then` reports failures as success.

    The announcement goes into a live region and describes an irreversible action, so a
    false one is read aloud and cannot be walked back.
    """
    body = _revoke_body()
    assert "if (!response.ok)" in body, "revoke must check response.ok"
    assert body.index("if (!response.ok)") < body.index('"key를 폐기했습니다: "'), \
        "the ok check must precede the success announcement"
    refused = _branch_body(body, "if (!response.ok)")
    assert "key 폐기에 실패했습니다: " in refused, "the refused branch must say the revoke failed"
    assert "return;" in refused, "the refused branch must stop before the success announcement"


def test_no_js_string_literal_is_broken_by_the_template_round_trip() -> None:
    """The served page has to be valid JavaScript, which substring checks cannot see.

    This module is a Python string holding JS, so a `\\n` written into a JS string literal
    becomes a real newline when Python loads it -- and a real newline inside a JS string is
    a SyntaxError that kills the whole script. Every other check in this file passed while
    the page was dead. Node is not a dependency here, so the guard is a quote-balance check
    over the whole script block rather than a parse: escaped quotes are discounted first so
    a legitimate `\\"` does not trip it.
    """
    script = CONSOLE_PAGE_HTML.split("<script>", 1)[1].split("</script>", 1)[0]
    for number, line in enumerate(script.splitlines(), start=1):
        bare = line.replace('\\"', "").replace("\\'", "")
        if bare.strip().startswith("//"):
            continue
        assert bare.count('"') % 2 == 0, f"unbalanced double quote on script line {number}: {line[:80]}"
        assert bare.count("'") % 2 == 0, f"unbalanced single quote on script line {number}: {line[:80]}"


def test_a_logout_reloads_only_once_the_server_has_signed_the_session_out() -> None:
    """#83. A reload puts the sign-in form up, which tells the person they are signed out.

    A refused or unanswered logout may leave the session live on the server, and a sign-in
    form over a live session invites someone to walk away from a browser that is still signed
    in. So the one reload on the page sits in the 2xx branch of the logout request, the other
    outcomes reach an arm that says the session may still be live, and the button that sent
    the request is given back. Asserted against comment-stripped code.
    """
    code = page_code()
    assert code.count("window.location.reload") == 1, "the page reloads from more than one place"
    handler = _branch_body(code, '$("logout-button").addEventListener("click", function ()')
    request = 'api("/console/logout", { method: "POST" })'
    assert request in handler, "the logout handler no longer sends the logout request"
    answered = handler.split(request, 1)[1]
    assert "if (response.ok)" in answered, "the logout answer is not checked before reloading"
    assert "window.location.reload();" in _branch_body(answered, "if (response.ok)"), (
        "the reload is reachable from an answer that is not a 2xx"
    )
    failed = _branch_body(handler, "var failed = function ()")
    assert "session이 아직 유효할 수 있" in failed, "a failed logout does not say the session may be live"
    assert '$("logout-button").disabled = false;' in failed, "a failed logout keeps its button disabled"
    assert "window.location.reload" not in failed
