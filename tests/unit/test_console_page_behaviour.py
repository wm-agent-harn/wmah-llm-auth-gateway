"""What the console page holds about its revoke dialog, secret panel, password switches and
key badges.

Like the other console-page tests these read the delivered page, because there is no browser
in this suite: what they can hold is the markup and the script shapes that produced the
behaviour measured in a browser, so a later edit cannot quietly undo it. Every order check
first asserts that each thing it orders is there at all -- an `.index()` on something missing
is an error, not a finding, and a check that compares two absent things proves nothing.
"""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

from llm_auth_gateway.page import CONSOLE_EXPIRING_SOON_DAYS, CONSOLE_PAGE_HTML

# One set of helpers for the whole suite, as test_console_session_recovery does: a second
# comment stripper, brace matcher or CSS reader here would drift from the ones the other
# console pins rely on.
from tests.security.test_console_page_invariants import (
    STATIC_MARKUP,
    _branch_body,
    _open_tag,
    _revoke_body,
    page_code,
)
from tests.security.test_console_page_presentation import (
    _css_rules,
    _function_body,
    _rules_for,
)
from tests.unit.test_console_session_recovery import KEY_LIST, _handler, _teardown_body


REPO_ROOT = Path(__file__).resolve().parents[2]
# Read, never written: the admin app's copy of the threshold this page has to agree with.
ADMIN_CONSTANTS = REPO_ROOT / "admin-ui" / "src" / "lib" / "constants.ts"
ADMIN_THRESHOLD = re.compile(r"export const EXPIRING_SOON_DAYS = (\d+)")

CODE = page_code()
FIRST_REQUEST = CODE.index('api("')
# Everything above the first api( call: where the page's shared helpers and state live.
HEAD = CODE[:FIRST_REQUEST]

DIALOG_TITLE = "key를 폐기할까요?"
SECRET_HEADING = "지금 한 번만 보입니다. 이 패널을 닫으면 다시 볼 수 없습니다."
COPIED_LABEL = "복사됨"
COPIED = "secret을 클립보드에 복사했습니다."
COPY_FAILED = "클립보드에 복사하지 못했습니다. secret을 직접 선택해 복사하세요."
SHOW_PASSWORD = "비밀번호 표시"
# The one fixed surface on the page, and the focus ring drawn on it.
SECRET_PANEL_COLOUR = "#1D262C"
SECRET_PANEL_RING = "#3C86EF"


class _TypedInputs(HTMLParser):
    """Every <input> of one type, as the browser reads the markup (#83): tag and attribute
    names in any case, whitespace around `=`, a type value in any case. Each one is kept as the
    list of its `id` attributes -- data-id is an attribute of its own, not an id."""

    def __init__(self, kind: str) -> None:
        super().__init__(convert_charrefs=True)
        self.kind = kind
        self.ids: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        types = [(value or "").strip().lower() for name, value in attrs if name == "type"]
        if tag == "input" and self.kind in types:
            self.ids.append([value or "" for name, value in attrs if name == "id"])

    handle_startendtag = handle_starttag


def _typed_inputs(markup: str, kind: str) -> list[list[str]]:
    parser = _TypedInputs(kind)
    parser.feed(markup)
    parser.close()
    return parser.ids


class _ErrorLines(HTMLParser):
    """Every role="alert" element, as the list of its `id` attributes and whether it sits
    inside <div id="app">, the signed-in view."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.app_depth = 0
        self.found: list[tuple[list[str], bool]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ids = [value or "" for name, value in attrs if name == "id"]
        if tag == "div" and (self.app_depth or "app" in ids):
            self.app_depth += 1
        if "alert" in [(value or "").strip().lower() for name, value in attrs if name == "role"]:
            self.found.append((ids, self.app_depth > 0))

    def handle_endtag(self, tag: str) -> None:
        if tag == "div" and self.app_depth:
            self.app_depth -= 1


def _error_lines(markup: str) -> list[tuple[list[str], bool]]:
    parser = _ErrorLines()
    parser.feed(markup)
    parser.close()
    return parser.found


# Every password input the page delivers, by id, in document order. Read from the markup, not
# listed here: leaving and the teardown have to mask every one, so a field added to the page
# has to join each check below that covers them all.
PASSWORD_INPUT_TAGS = _typed_inputs(STATIC_MARKUP, "password")
PASSWORD_INPUTS = tuple(found for ids in PASSWORD_INPUT_TAGS for found in ids)
# Every checkbox the page delivers is a show-password switch, so the switches are read from
# the markup the same way (#86, PR #88 review): a switch added to the page has to join the
# page's SHOW_PASSWORD_SWITCHES, or leaving and the teardown would leave it on.
PASSWORD_SWITCH_TAGS = _typed_inputs(STATIC_MARKUP, "checkbox")
PASSWORD_SWITCHES = tuple(found for ids in PASSWORD_SWITCH_TAGS for found in ids)
# Every error line on the page, and the ones in the signed-in view: what a sign-in leaves there
# includes each of these, so a line added to the view has to join what clears it.
ERROR_LINES = _error_lines(STATIC_MARKUP)
SIGNED_IN_ERROR_LINES = tuple(found for ids, in_app in ERROR_LINES if in_app for found in ids)
STATUS_LABELS = {
    "active": "활성",
    "expiring": "만료 임박",
    "superseded": "교체됨",
    "revoked": "폐기됨",
    "expired": "만료됨",
}
NEW_HELPERS = (
    "dismissRevokeDialog",
    "yieldRevokeDialog",
    "openRevokeDialog",
    "hideSecretPanel",
    "hideSecrets",
    "clearSignedInView",
    "maskPasswordFields",
    "statusBadge",
    "expiryDate",
    "expiryCell",
    "clearMyUsage",
    "usageDay",
    "countText",
    "money",
    "addLine",
    "costCell",
    "usageRow",
)
NEW_LISTENERS = (
    ("revoke-confirm", "click"),
    ("revoke-cancel", "click"),
    ("revoke-dialog", "close"),
    ("copy-button", "click"),
    ("secret-close", "click"),
    ("login-show-password", "change"),
    ("change-show-passwords", "change"),
    ("my-usage-7", "click"),
    ("my-usage-30", "click"),
)

GUARD = "if (generation !== signedInGeneration) { return; }"
# A copy outcome's second guard (#81): the secret it copied is still the one on screen.
SAME_SECRET = 'if ($("secret-value").textContent !== copied) { return; }'
REVOKE_PREFIX = (
    "{ var confirmed = confirmedRevokeKid; confirmedRevokeKid = null; "
    "if (kid !== confirmed) { return; }"
)
DIALOG_OPEN = 'if ($("revoke-dialog").open)'
YIELD_BODY = "if (dismissRevokeDialog()) { target.focus(); }"
YIELD_STATEMENT = re.compile(r'yieldRevokeDialog\(\$\("([\w-]+)"\)\);')
# What a callback writes that a modal dialog would leave unreachable, and the control focus
# moves to when it yields -- the one that started the request and survives its outcome.
WRITERS = {
    'text($("issue-error")': "issue-button",
    'text($("secret-value"), body.secret)': "issue-button",
    'text($("password-error")': "password-button",
    'text($("copy-status")': "copy-button",
}
# Every live region on the page, and the two writers that only ever write into one.
LIVE_REGION_IDS = (
    "login-error", "issue-error", "password-error", "page-status", "keys-empty", "copy-status",
    "my-usage-since", "my-usage-status",
)
# A form's submit listener takes the event, to stop the submission (#107); the others take none.
TOP_LEVEL_LISTENER = re.compile(
    r'\n  \$\("(?P<target>[\w-]+)"\)\.addEventListener\("(?P<event>\w+)", '
    r"function \((?:event)?\) \{(?P<body>.*?)\n  \}\);",
    re.S,
)
FUNCTION_LITERAL = re.compile(r"\bfunction\b\s*[\w$]*\s*\([^)]*\)\s*\{")
# `<list>.forEach(function (id) { ... });`: how the script walks a list of field ids -- one it
# writes out in place, or one of its named lists below.
FIELD_LOOP = re.compile(
    r"(?:\[([^\[\]]*)\]|\b([A-Z][A-Z_]*))\.forEach\(function \(id\) \{(.*?)\}\);", re.S
)
# A list of ids the script names once (#86): `var NAME = ["a", "b"];`, or one made of a list
# written out and another named list, `var NAME = ["a"].concat(OTHER);`.
NAMED_LIST = re.compile(r"\bvar ([A-Z][A-Z_]*) = \[([^\[\]]*)\](?:\.concat\(([A-Z][A-Z_]*)\))?;")
MASKED_TYPE = '"password";'
SWITCHED_OFF = ".checked = false;"
# Where the secret panel is hidden and its secret dropped (hideSecretPanel, the one place).
PANEL_HIDDEN = '$("secret-box").classList.add("hidden")'
SECRET_DROPPED = 'text($("secret-value"), "")'
# The one loop a helper on the secret path may hold: emptying the key rows.
ROWS_EMPTIED = "while (rows.firstChild) { rows.removeChild(rows.firstChild); }"
# What a sign-in leaves in the signed-in view (#83, #86): the teardown takes each down, and the
# next sign-in clears each again before its view is shown. The page writes them in one place.
SIGNED_IN_LEFTOVERS = (
    PANEL_HIDDEN,
    SECRET_DROPPED,
    ROWS_EMPTIED,
    '$("keys-empty").classList.remove("hidden");',
    '$("my-usage-table").classList.add("hidden");',
    '$("my-usage-rows").replaceChildren();',
    'text($("my-usage-since"), "");',
    'text($("my-usage-status"), "");',
    *(f'text($("{line}"), "");' for line in SIGNED_IN_ERROR_LINES),
)
# The helpers that hide the secret, clear the view and mask the fields (#86, PR #88 review):
# each runs straight through, so whatever reaches one does all of it, every time.
SECRET_PATH_HELPERS = ("hideSecretPanel", "clearSignedInView", "maskPasswordFields", "hideSecrets")
# What a helper on the secret path may not hold once its walks and ROWS_EMPTIED are cut out: a
# branch, a loop, a way out early, or a block -- a deferred callback opens one too.
BRANCHING = re.compile(
    r"\b(?:if|else|while|for|do|switch|try|return|break|continue|throw)\b|\?|&&|\|\||[{}]"
)
# Masking, as a walk does it to each id and as one statement does it to one field.
MASK_EACH = ('$(id).type = "password";', "$(id).checked = false;")
MASK_ONE = re.compile(r'\$\("[\w-]+"\)(?:\.type = "password"|\.checked = false);')
# Every write to a type, page-wide: the name written to (empty when the receiver is a call,
# such as $("id")) and the value written. And every write to a checked state, by its value.
TYPE_WRITE = re.compile(r"(?:(?<![\w$.])([A-Za-z_$][\w$]*))?\.type\s*=(?!=)\s*([^;]*);")
CHECKED_WRITE = re.compile(r"\.checked\s*=(?!=)\s*([^;]*);")
# An element the script creates, by the name it is bound to.
CREATED_ELEMENT = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*=\s*document\.createElement\(")
# What the sign-in form's switch sets its field's type to: what the switch says.
LOGIN_SWITCH_TYPE = '$("login-show-password").checked ? "text" : "password"'
# The two switch listeners, whole: each sets its own form's fields to what its switch says.
LOGIN_SWITCH_BODY = f'$("password").type = {LOGIN_SWITCH_TYPE};'
CHANGE_SWITCH_BODY = (
    'var type = $("change-show-passwords").checked ? "text" : "password"; '
    "CHANGE_PASSWORD_FIELDS.forEach(function (id) { $(id).type = type; });"
)
STRING_LITERAL = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')


def _normalised(text: str) -> str:
    return " ".join(text.split())


def _statements(code: str) -> list[str]:
    """`code`, normalised, cut after every `;`: a block left in comes out as pieces that no
    plain statement matches. No statement this reads holds a `;` inside a string."""
    pieces = _normalised(code).split(";")
    found = [f"{piece.strip()};" for piece in pieces[:-1]]
    return found + [pieces[-1].strip()] if pieces[-1].strip() else found


def _without_strings(code: str) -> str:
    """`code` with every string literal emptied, so a brace, a `?` or a keyword inside a
    message is not read as code."""
    return STRING_LITERAL.sub(lambda match: match.group(0)[0] * 2, code)


def _branching(body: str) -> list[str]:
    """What branches, loops, leaves early or opens a block in `body`, once its walks over a
    list of ids -- each callback one statement -- and ROWS_EMPTIED are cut out."""
    rest = body
    for match in FIELD_LOOP.finditer(body):
        if len(_statements(match.group(3))) == 1:
            rest = rest.replace(match.group(0), "", 1)
    return BRANCHING.findall(_without_strings(_normalised(rest).replace(ROWS_EMPTIED, "")))


def _unconditional(body: str, at: int) -> bool:
    """Whether the statement starting at `at` runs every time `body` does: one of `body`'s own
    statements, outside every block in it and not the tail of a brace-free `if` or loop, with
    no `return` or `throw` before it. A function literal that closes before `at` is cut out
    first: what it returns or throws leaves only itself, not `body`."""
    parts, cursor = [], 0
    for match in FUNCTION_LITERAL.finditer(body, 0, at):
        end = _closing_brace(body, match.end() - 1)
        if match.start() >= cursor and end < at:
            parts.append(body[cursor:match.start()])
            cursor = end + 1
    before = _without_strings("".join(parts) + body[cursor:at])
    last = before.rstrip()[-1:]
    return (
        before.count("{") == before.count("}")
        and not re.search(r"\b(?:return|throw)\b", before)
        and last in ("", ";", "}")
    )


def _listeners() -> dict[tuple[str, str], str]:
    """Every top-level `$("id").addEventListener("event", function () { ... });`, by target --
    `function (event)` for a form's submit listener."""
    found: dict[tuple[str, str], str] = {}
    for match in TOP_LEVEL_LISTENER.finditer(CODE):
        key = (match["target"], match["event"])
        assert key not in found, f"two top-level {key[1]} listeners on #{key[0]}"
        found[key] = match["body"]
    return found


def _listener(target: str, event: str) -> str:
    listeners = _listeners()
    assert (target, event) in listeners, f"no top-level {event} listener on #{target}"
    return listeners[(target, event)]


def _end_of_string(code: str, index: int) -> int:
    quote = code[index]
    index += 1
    while code[index] != quote:
        index += 2 if code[index] == "\\" else 1
    return index + 1


def _closing_brace(code: str, opening: int) -> int:
    """The index of the brace closing the one at `opening`, string literals skipped."""
    depth, index = 0, opening
    while True:
        char = code[index]
        if char in "\"'":
            index = _end_of_string(code, index)
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index
        index += 1


def _function_literals() -> list[tuple[int, int, int]]:
    """(start, body start, body end) of every function in the page script, in order."""
    found = []
    for match in FUNCTION_LITERAL.finditer(CODE):
        opening = match.end() - 1
        found.append((match.start(), opening + 1, _closing_brace(CODE, opening)))
    return found


def _own_body(start: int, end: int, functions: list[tuple[int, int, int]]) -> str:
    """A function's body with every function literal nested in it cut out."""
    parts, cursor = [], start
    for nested_start, _, nested_end in functions:
        if nested_start >= cursor and nested_end < end and nested_start > start:
            parts.append(CODE[cursor:nested_start])
            cursor = nested_end + 1
    parts.append(CODE[cursor:end])
    return "".join(parts)


def _without_guard_arm(teardown: str) -> str:
    """The teardown with its second-arrival arm cut out: that arm returns early, so anything
    found only inside it never runs on the teardown that actually signs the person out."""
    header = 'if (!$("login-panel").classList.contains("hidden"))'
    assert header in teardown, "the teardown lost its second-arrival guard"
    return teardown.replace(_branch_body(teardown, header), "", 1)


def _assert_in_order(body: str, steps: tuple[str, ...], where: str) -> None:
    """Each step is in `body`, and they come in this order (first occurrence of each)."""
    for step in steps:
        assert step in body, f"{step} is gone from {where}"
    at = [body.index(step) for step in steps]
    assert at == sorted(at), f"{where} no longer runs {steps} in this order"


def _named_lists() -> dict[str, list[str]]:
    """Every list of ids the script declares by name above its first request, resolved."""
    found: dict[str, list[str]] = {}
    for match in NAMED_LIST.finditer(HEAD):
        name, written, joined = match.groups()
        assert name not in found, f"{name} is declared twice"
        found[name] = re.findall(r'"([\w-]+)"', written)
        if joined is not None:
            assert joined in found, f"{name} joins {joined}, which is not declared before it"
            found[name] += found[joined]
    return found


def _walks(body: str) -> list[tuple[int, list[str], str]]:
    """(where it starts, the ids, what it does to each id) for every walk over a list of ids
    in `body`, a named list resolved to the ids it holds."""
    lists = _named_lists()
    found = []
    for match in FIELD_LOOP.finditer(body):
        written, name, each = match.groups()
        if name is None:
            ids = re.findall(r'"([\w-]+)"', written)
        else:
            assert name in lists, f"{name} is walked but is not a list the page declares"
            ids = lists[name]
        found.append((match.start(), ids, each))
    return found


def _assigned(body: str, assignment: str) -> list[str]:
    """Every field id `body` makes `assignment` to (`.checked = false;`, or a prefix such as
    `.type = `): in a walk over a list of ids whose callback is that one statement, or one
    `$("<id>")<assignment>` at a time. A walk that guards the write, or writes again after it,
    counts for none of its ids (#86, PR #88 review): it no longer does that to every one."""
    fields = []
    for _, ids, each in _walks(body):
        statements = _statements(each)
        if len(statements) == 1 and statements[0].startswith(f"$(id){assignment}"):
            fields += ids
    fields += re.findall(rf'\$\("([\w-]+)"\){re.escape(assignment)}', body)
    return fields


def _typed_fields(body: str, value: str) -> list[str]:
    """Every field id whose type `body` sets to something starting with `value`."""
    return _assigned(body, f".type = {value}")


def _helpers() -> dict[str, str]:
    """The page's no-argument helpers, by name: each declared above the first request and
    closed there, so none of them is a handler."""
    found = {}
    for match in re.finditer(r"\bfunction ([A-Za-z_$][\w$]*)\(\) \{", HEAD):
        end = _closing_brace(CODE, match.end() - 1)
        if end < FIRST_REQUEST:
            found[match.group(1)] = CODE[match.end():end]
    return found


def _inlined(body: str) -> str:
    """`body` with every `name();` statement calling one of those helpers replaced by the
    helper's own body, until none is left: what runs, read in the order it runs, whichever
    helper a step was moved into. A cleanup that moves steps between helpers changes nothing
    here; a step that stops running, or runs in another order, does."""
    helpers = _helpers()
    call = re.compile(rf"(?<![\w.$])({'|'.join(map(re.escape, helpers))})\(\);")
    for _ in range(len(helpers) + 1):
        expanded = call.sub(lambda match: helpers[match.group(1)], body)
        if expanded == body:
            return body
        body = expanded
    raise AssertionError("the page's helpers call each other in a cycle")


def _calls(body: str) -> set[str]:
    """The helpers `body` calls as a statement, and the ones they call, transitively."""
    helpers = _helpers()
    reached: set[str] = set()
    pending = [body]
    while pending:
        current = pending.pop()
        for name in re.findall(r"(?<![\w.$])([A-Za-z_$][\w$]*)\(\);", current):
            if name in helpers and name not in reached:
                reached.add(name)
                pending.append(helpers[name])
    return reached


def _secret_panel_markup() -> str:
    match = re.search(r'<div class="secret-panel">(.*?)\n        </div>\n', STATIC_MARKUP, re.S)
    assert match, "the secret panel wrapper is gone from the markup"
    return match.group(1)


# --- AC-37: the dialog and where it sits ---------------------------------------------------


def test_the_revoke_dialog_sits_outside_the_view_it_can_outlive() -> None:
    """A direct child of <body>, after <main>: hiding #app must never hide an open dialog.

    returnToSignIn hides #app before it does anything a person can see, so a dialog inside
    it would vanish while still modal -- the page inert and nothing on screen to close.
    """
    opening = '<dialog id="revoke-dialog"'
    for marker in ("</main>", opening, "</dialog>", "<script>"):
        assert marker in CONSOLE_PAGE_HTML, f"{marker} is gone from the page"
    main_end = CONSOLE_PAGE_HTML.index("</main>")
    dialog_start = CONSOLE_PAGE_HTML.index(opening)
    dialog_end = CONSOLE_PAGE_HTML.index("</dialog>")
    script = CONSOLE_PAGE_HTML.index("<script>")
    assert main_end < dialog_start < dialog_end < script, (
        "the dialog is not between </main> and <script>, so it is not a child of <body>"
    )
    between = CONSOLE_PAGE_HTML[main_end + len("</main>"):dialog_start]
    assert re.sub(r"<!--.*?-->", "", between, flags=re.S).strip() == "", (
        "something other than whitespace or a comment opens between </main> and the dialog"
    )
    assert CONSOLE_PAGE_HTML.count("<dialog") == 1


def test_the_dialog_names_the_key_and_what_revoking_it_does() -> None:
    tag = _open_tag("revoke-dialog")
    labelled = re.search(r'aria-labelledby="([\w-]+)"', tag)
    described = re.search(r'aria-describedby="([\w-]+)"', tag)
    assert labelled and described, "the dialog has no accessible name or description"
    title = re.search(rf'<h2 id="{labelled.group(1)}">([^<]*)</h2>', STATIC_MARKUP)
    assert title and title.group(1) == DIALOG_TITLE
    description = re.search(rf'<p id="{described.group(1)}">(.*?)</p>', STATIC_MARKUP, re.S)
    assert description, "the description the dialog points at is gone"
    assert '<code id="revoke-kid"></code>' in description.group(1), (
        "the kid is not part of what the dialog is described by"
    )
    assert "되돌릴 수 없" in description.group(1)
    assert "즉시 인증에 실패" in description.group(1)


def test_the_dialog_offers_keeping_first_and_names_both_outcomes() -> None:
    dialog = STATIC_MARKUP.split('<dialog id="revoke-dialog"', 1)[1].split("</dialog>", 1)[0]
    buttons = re.findall(r"<button\b([^>]*)>([^<]*)</button>", dialog)
    assert [label for _, label in buttons] == ["유지", "key 폐기"], buttons
    (keep, _), (confirm, _) = buttons
    assert 'id="revoke-cancel"' in keep and "autofocus" in keep, (
        "유지 is not the button focus lands on when the dialog opens"
    )
    assert 'id="revoke-confirm"' in confirm
    assert re.search(r'class="[^"]*\bdanger\b', confirm), "key 폐기 is not marked destructive"
    for attributes, label in buttons:
        assert 'type="button"' in attributes, f"{label} is not type=button"
    # #107 put the page's three input groups in forms, each stopping its own submission
    # (tests/unit/test_console_page_forms.py); the dialog is still no form of any kind -- its
    # two buttons are listeners, not a form using method=dialog.
    assert "<form" not in dialog, "the revoke dialog has a form"
    assert 'method="dialog"' not in STATIC_MARKUP, "a form closes the dialog by method=dialog"
    assert "window.confirm" not in CODE


# --- AC-38: guard G1, the sole setter and nothing pressing buttons --------------------------


def test_the_dialog_state_lives_beside_the_sign_in_generation() -> None:
    anchor = "var signedInGeneration = 0;"
    assert anchor in HEAD
    state = HEAD.split(anchor, 1)[1].split("function ", 1)[0]
    assert "var pendingRevoke = null;" in state
    assert "var confirmedRevokeKid = null;" in state


def test_only_the_confirm_button_can_confirm_a_revoke() -> None:
    """One assignment in the page gives confirmedRevokeKid a value, and it is that button's.

    Opening the dialog asks; it must never also confirm, or the guard in revoke() would pass
    for a kid nobody pressed key 폐기 for.
    """
    assignments = re.findall(r"\bconfirmedRevokeKid\s*=(?!=)\s*([^;]+);", CODE)
    assert assignments, "confirmedRevokeKid is never assigned"
    setters = [value for value in assignments if value.strip() != "null"]
    assert setters == ["kid"], f"confirmedRevokeKid is given a value {len(setters)} times"

    # What the button does, in order: read the kid the dialog asks about before closing it
    # (closing clears it), stop when there is none, and confirm that kid just before revoking
    # it -- nothing runs between the two, so nothing can spend or replace the confirmation.
    confirm = _normalised(_listener("revoke-confirm", "click"))
    missing = "if (kid === null)"
    steps = ("var kid = pendingRevoke;", "dismissRevokeDialog();", missing, "confirmedRevokeKid = kid;")
    _assert_in_order(confirm, steps, "the confirm button's listener")
    assert confirm.startswith("var kid = pendingRevoke;"), "something runs before the kid is read"
    assert "return;" in _branch_body(confirm, missing), "a dialog with no kid still confirms"
    assert "confirmedRevokeKid = kid; revoke(kid);" in confirm, (
        "the confirmation is not spent on the kid it was given, at once"
    )
    # #86, PR #88 review: the kid is bound once, before the dialog closes -- read again after,
    # it is always null and no key can ever be revoked -- and the listener ends with the guard,
    # the confirmation and the revoke, nothing between them and nothing after.
    assert re.findall(r"\bkid\s*=(?!=)", confirm) == ["kid ="], "the kid is read more than once"
    assert confirm.endswith("if (kid === null) { return; } confirmedRevokeKid = kid; revoke(kid);"), (
        "something runs between the guard and the revoke, or after it"
    )
    assert len(re.findall(r"\brevoke\(", confirm)) == 1, "the confirm button revokes twice"
    assert "api(" not in confirm, "the confirm button calls the API around revoke()"


def test_revoke_takes_and_spends_the_confirmation_before_anything_else() -> None:
    """The exact three statements, first: `var confirmed = kid;` would empty the guard."""
    body = _normalised(_revoke_body())
    assert body.startswith(REVOKE_PREFIX), body[:160]


def test_no_script_presses_a_button_for_the_person() -> None:
    # A programmatic click on key 폐기 is a confirmation nobody gave.
    assert ".click(" not in CODE
    assert "dispatchEvent(" not in CODE


def test_a_row_button_only_opens_the_dialog() -> None:
    load_keys = _function_body("function loadKeys() {")
    header = 'button.addEventListener("click", function () {'
    assert header in load_keys, "the row button no longer has a click handler"
    handler = load_keys.split(header, 1)[1].split("});", 1)[0]
    assert "openRevokeDialog(key.kid)" in handler, "the row button does not open the dialog"
    assert not re.search(r"\brevoke\(", handler), "the row button revokes without asking"

    opening = _function_body("function openRevokeDialog(kid) {")
    for step in ("pendingRevoke = kid;", 'text($("revoke-kid"), kid);', '$("revoke-dialog").showModal();'):
        assert step in opening, f"opening the dialog no longer does {step}"
    assert "api(" not in opening
    assert not re.search(r"\brevoke\(", opening)


# --- AC-39: the two other ways out --------------------------------------------------------


def test_the_dialog_closes_two_other_ways_and_neither_acts_or_moves_focus() -> None:
    """유지 and the close event (which Esc fires too), and only these besides confirm.

    Closing a dialog restores focus synchronously; the close event is a queued task that can
    land after a teardown has deliberately focused #page-status, so it must not move focus.
    And all it may do is drop the pending kid: then a late close in any order fails closed.
    """
    keep = _listener("revoke-cancel", "click")
    closed = _listener("revoke-dialog", "close")
    assert _normalised(keep) == "dismissRevokeDialog();", keep
    assert _normalised(closed) == "pendingRevoke = null;", closed
    for body in (keep, closed):
        for forbidden in ("revoke(", "api(", ".focus("):
            assert forbidden not in body

    on_dialog = sorted(
        key for key in _listeners() if key[0].startswith("revoke-") and key != ("revoke-confirm", "click")
    )
    assert on_dialog == [("revoke-cancel", "click"), ("revoke-dialog", "close")], on_dialog
    assert 'addEventListener("cancel"' not in CODE, "a cancel listener runs before close does"
    assert CODE.count('addEventListener("close"') == 1


# --- AC-40: the dialog yields -------------------------------------------------------------


def test_the_dialog_helpers_do_exactly_what_the_policy_says() -> None:
    """Dismissing drops both pieces of dialog state whether or not the dialog is open, closes
    it only when it is, and says which; yielding moves focus only when a dialog was closed."""
    dismiss = _normalised(_function_body("function dismissRevokeDialog() {"))
    steps = ("pendingRevoke = null;", "confirmedRevokeKid = null;", DIALOG_OPEN)
    _assert_in_order(dismiss, steps, "dismissRevokeDialog")
    # Both resets first, then the question (#86, PR #88 review): nothing before them can skip
    # them for a dialog that is already closed.
    assert dismiss.startswith(" ".join(steps)), "the dialog state is not dropped before anything else"
    closed = _branch_body(dismiss, DIALOG_OPEN)
    _assert_in_order(closed, ('$("revoke-dialog").close();', "return true;"), "the open arm")
    # Its two statements are all it does, like the other short bodies (#86, PR #88 delta
    # review): a focus moved here would move through every caller -- 유지 and announce() alike.
    assert _normalised(closed) == '$("revoke-dialog").close(); return true;', closed
    after = dismiss.split(closed, 1)[1]
    assert after.startswith("}"), "the open arm does not end where it was cut"
    assert after[1:].strip() == "return false;", "a dialog that was not open is reported open"
    assert dismiss.count(".close()") == 1 and dismiss.count("return true;") == 1

    give_way = _function_body("function yieldRevokeDialog(target) {")
    assert _normalised(give_way) == YIELD_BODY, give_way


def test_the_teardown_closes_the_dialog_before_hiding_the_view() -> None:
    teardown = _teardown_body()
    header = 'if (!$("login-panel").classList.contains("hidden"))'
    assert header in teardown
    after = teardown.split(_branch_body(teardown, header), 1)[1]
    assert after.startswith("}"), "the guard arm does not end where it was cut"
    after = after[1:].lstrip()
    hide = '$("app").classList.add("hidden")'
    assert "dismissRevokeDialog();" in after, "a dialog from the old sign-in survives the teardown"
    assert hide in after
    assert after.startswith("dismissRevokeDialog();"), (
        "something runs before the dialog is closed -- with it open the sign-in form is inert"
    )
    assert after.index("dismissRevokeDialog();") < after.index(hide)


def test_an_announcement_closes_the_dialog_first() -> None:
    announce = _function_body("function announce(message) {")
    assert "dismissRevokeDialog();" in announce
    assert announce.lstrip().startswith("dismissRevokeDialog();"), (
        "announce writes before the dialog is closed, into a page the dialog makes inert"
    )


def test_a_list_refresh_yields_before_its_rows_go() -> None:
    """The dialog hands focus back to its row button; removing the rows first drops it to body."""
    handler = _handler(KEY_LIST)
    give_way = 'yieldRevokeDialog($("page-status"));'
    removal = "while (rows.firstChild)"
    for marker in (GUARD, give_way, removal):
        assert marker in handler, f"{marker} is gone from the key-list handler"
    assert handler.index(GUARD) < handler.index(give_way) < handler.index(removal)


def test_every_callback_writing_outside_the_dialog_yields_to_it_first() -> None:
    """The writer-set rule: a mechanical check, so a writer added later has to join it.

    Every function literal after the first request that is not itself a listener, and whose
    own body writes an error line, the copy result or the secret, opens with the yield --
    preceded at most by the sign-in guard, and for a copy outcome by exactly the sign-in guard
    and then the same-secret guard (#81). That reaches the arms that write after a second
    await, which no list of call sites written by hand would keep up with.
    """
    functions = _function_literals()
    targets: Counter[str] = Counter()
    for start, body_start, body_end in functions:
        if start < FIRST_REQUEST:
            continue
        if re.search(r'addEventListener\("\w+",\s*$', CODE[:start]):
            continue
        own = _own_body(body_start, body_end, functions)
        written = [target for marker, target in WRITERS.items() if marker in own]
        if not written:
            continue
        first = own.strip()
        guards = []
        for guard in (GUARD, SAME_SECRET):
            if first.startswith(guard):
                guards.append(guard)
                first = first[len(guard):].strip()
        statement = YIELD_STATEMENT.match(first)
        assert statement, (
            "a callback writes outside the dialog before yielding to it:\n" + own.strip()[:200]
        )
        assert set(written) == {statement.group(1)}, (
            f"the callback yields focus to #{statement.group(1)}, not to #{written[0]}"
        )
        if statement.group(1) == "copy-button":
            assert guards == [GUARD, SAME_SECRET], (
                "a copy outcome is written without checking that its secret and its sign-in are "
                "still the ones on screen:\n" + own.strip()[:200]
            )
        else:
            assert SAME_SECRET not in guards, own.strip()[:200]
        targets[statement.group(1)] += 1
    assert targets == Counter({"issue-button": 3, "password-button": 3, "copy-button": 2}), targets


def test_the_yield_is_always_a_brace_free_statement() -> None:
    """Never `if (...) { yieldRevokeDialog(...); }`: the writer-set rule above reads the yield
    as its callback's first statement, after at most the sign-in guards."""
    calls = [line.strip() for line in CODE.splitlines() if "yieldRevokeDialog(" in line]
    declaration = "function yieldRevokeDialog(target) {"
    assert declaration in calls
    calls.remove(declaration)
    assert calls, "nothing yields to the dialog"
    for call in calls:
        assert YIELD_STATEMENT.fullmatch(call), f"not a plain statement: {call}"


# --- AC-41: where things live ---------------------------------------------------------------


def test_the_new_helpers_are_closed_declarations_above_the_key_list() -> None:
    """Above loadKeys, so above the first api( call: test_console_error_contract reads the
    helpers out of that head and attributes their branches to the handlers that call them."""
    load_keys = HEAD.index("function loadKeys() {")
    for name in NEW_HELPERS:
        declaration = re.search(rf"function {name}\([^)]*\) \{{", HEAD)
        assert declaration, f"{name} is not declared above the first request"
        assert declaration.start() < load_keys, f"{name} is declared below loadKeys"
        _closing_brace(HEAD, declaration.end() - 1)


def test_the_new_listeners_come_after_every_request_handler() -> None:
    """Each a top-level `$(` statement after the password handler, so no handler slice the
    other tests read is cut short or runs into them."""
    password = CODE.index('api("/console/password"')
    listeners = _listeners()
    for key in NEW_LISTENERS:
        assert key in listeners, f"no top-level {key[1]} listener on #{key[0]}"
        registered = CODE.index(f'\n  $("{key[0]}").addEventListener("{key[1]}"')
        assert registered > password, f"#{key[0]} {key[1]} is registered before the password handler"


# --- AC-42: the secret panel ----------------------------------------------------------------


def test_the_secret_region_holds_the_warning_and_the_secret_only() -> None:
    """role=status is atomic: any change inside re-reads the whole region, secret included.

    #107 gave the warning an id, so 복사 can be described by it; the region still holds the
    warning and the secret and nothing else."""
    match = re.search(r'<div id="secret-box"[^>]*>(.*?)</div>', STATIC_MARKUP, re.S)
    assert match, "#secret-box is gone from the markup"
    assert _normalised(match.group(1)) == (
        f'<strong id="secret-warning">{SECRET_HEADING}</strong> <code id="secret-value"></code>'
    ), match.group(1)


def test_one_rule_hides_the_whole_panel() -> None:
    panel = _secret_panel_markup()
    after = panel.split("</div>", 1)
    assert len(after) == 2 and 'id="secret-box"' in after[0]
    for element_id in ("copy-button", "secret-close", "copy-status"):
        assert f'id="{element_id}"' in after[1], f"#{element_id} is not after #secret-box"
    assert 'role="status"' in _open_tag("copy-status")
    assert re.search(r'<p id="copy-status" role="status"></p>', after[1])
    # The siblings after #secret-box sit directly in the wrapper, so the one rule reaches them.
    assert re.fullmatch(r"\s*(<p\b[^>]*>.*?</p>\s*)+", after[1], re.S), after[1]
    assert ("display", "none") in _rules_for("#secret-box.hidden ~ *")[0]


def test_the_panel_is_hidden_in_one_place_in_a_fixed_order() -> None:
    hide = '$("secret-box").classList.add("hidden")'
    assert CODE.count(hide) == 1, f"the panel is hidden in {CODE.count(hide)} places"
    body = _function_body("function hideSecretPanel() {")
    steps = (hide, 'text($("secret-value"), "")', 'text($("copy-status"), "")', 'text($("copy-button"), "복사")')
    for step in steps:
        assert step in body, f"hiding the panel no longer does {step}"
    assert [body.index(step) for step in steps] == sorted(body.index(step) for step in steps)


def test_closing_and_the_teardown_hide_through_it_and_issuing_never_does() -> None:
    """#107 changed the issuing half. Issuing used to hide the panel before its request, so a
    second issue refused with 409 left the first secret gone for good. Now issuing never takes
    a secret off the screen: it stops, right after stopping the submission, while one is up
    (test_console_page_forms.py holds the disabled button that keeps it from getting there)."""
    issue = _listener("issue-form", "submit")
    assert 'api("/console/keys", {' in issue
    before_request = issue.split('api("/console/keys", {', 1)[0]
    assert not _calls(before_request) & {"hideSecretPanel", "hideSecrets", "clearSignedInView"}, (
        "issuing hides the secret panel before its request"
    )
    assert PANEL_HIDDEN not in before_request and SECRET_DROPPED not in before_request
    assert _normalised(before_request).startswith(
        'event.preventDefault(); if (!$("secret-box").classList.contains("hidden")) { return; }'
    ), "issuing does not stop while a secret is on screen"
    # Closing hides the panel, then hands focus to the control that made it -- and only there.
    close = _listener("secret-close", "click")
    _assert_in_order(close, ("hideSecretPanel();", '$("issue-button").focus();'), "closing")
    assert close.count(".focus(") == 1, "closing the panel moves focus twice"
    # Two statements are all it does, like the other short bodies (#86, PR #88 review).
    assert _normalised(close) == 'hideSecretPanel(); $("issue-button").focus();', close
    assert "hideSecretPanel" in _calls(_without_guard_arm(_teardown_body())), (
        "the teardown does not hide the panel through its one hiding place"
    )


def test_only_two_scripted_writes_touch_the_secret_region() -> None:
    reveal = '$("secret-box").classList.remove("hidden")'
    shown = 'text($("secret-value"), body.secret)'
    cleared = 'text($("secret-value"), "")'
    assert CODE.count('text($("secret-value")') == 2
    assert CODE.count(shown) == 1 and CODE.count(cleared) == 1
    assert reveal in CODE and CODE.index(reveal) < CODE.index(shown)
    hide_body = _function_body("function hideSecretPanel() {")
    hide = '$("secret-box").classList.add("hidden")'
    assert hide in hide_body and cleared in hide_body
    assert hide_body.index(hide) < hide_body.index(cleared)
    box = re.search(r'<div id="secret-box"[^>]*>(.*?)</div>', STATIC_MARKUP, re.S)
    # The warning's id (#107) is for 복사's description only: no script ever names it.
    assert box and re.findall(r'\bid="([\w-]+)"', box.group(1)) == ["secret-warning", "secret-value"]
    assert "secret-warning" not in CODE.split("<script>", 1)[1]
    assert 'text($("secret-box")' not in CODE
    assert '$("secret-value").textContent =' not in CODE


def test_the_secret_panel_is_one_fixed_dark_surface() -> None:
    """The same dark in both themes, so no colour on it follows the theme."""
    selectors = (".secret-panel", ".secret", "#secret-value", "#copy-status", "#secret-box")
    fixed = [
        (selector, declarations)
        for _, selector, declarations in _css_rules()
        if any(part in selector for part in selectors)
    ]
    assert fixed
    for selector, declarations in fixed:
        assert not any("light-dark(" in value for _, value in declarations), (
            f"{selector} is part of the fixed dark panel but follows the theme"
        )
    panel = dict(_rules_for(".secret-panel")[0])
    assert panel.get("background", "").upper() == SECRET_PANEL_COLOUR
    # The dark theme's ring: the light one the rest of the page shows is for a light surface.
    assert ("outline-color", SECRET_PANEL_RING) in _rules_for(".secret-panel :focus-visible")[0]


# --- AC-43: copy ------------------------------------------------------------------------------


def test_copy_uses_the_clipboard_api_and_says_how_it_went() -> None:
    copy = _listener("copy-button", "click")
    # #81: the secret's text is read once, into the name the outcome is checked against, and
    # that name is what goes to the clipboard.
    taken = 'var copied = $("secret-value").textContent;'
    write = "navigator.clipboard.writeText(copied).then(function () {"
    missing = "if (!navigator.clipboard)"
    for marker in (taken, write, missing):
        assert marker in copy, f"{marker} is gone from the copy handler"
    assert copy.index(taken) < copy.index(write)
    assert len(re.findall(r"\bcopied\s*=(?!=)", copy)) == 1, "copied is reassigned"
    absent = _branch_body(copy, missing)
    assert f'text($("copy-status"), "{COPY_FAILED}");' in absent and "return;" in absent

    outcome = copy.split(write, 1)[1]
    assert "}, function () {" in outcome, "a refused copy is never handled"
    copied, refused = outcome.split("}, function () {", 1)
    assert f'text($("copy-button"), "{COPIED_LABEL}");' in copied
    assert f'text($("copy-status"), "{COPIED}");' in copied
    assert f'text($("copy-status"), "{COPY_FAILED}");' in refused, "a refused copy is silent"
    for banned in ("execCommand", ".catch("):
        assert banned not in CODE


# --- AC-44: show password -----------------------------------------------------------------


def test_each_password_form_has_a_show_password_switch() -> None:
    for switch in ("login-show-password", "change-show-passwords"):
        assert 'type="checkbox"' in _open_tag(switch)
        assert re.search(rf'<label for="{switch}">{SHOW_PASSWORD}</label>', STATIC_MARKUP), (
            f"#{switch} has no label of its own"
        )
    login = STATIC_MARKUP.split('<fieldset id="login-panel">', 1)[1].split("</fieldset>", 1)[0]
    change = STATIC_MARKUP.split("<summary>비밀번호 변경</summary>", 1)[1].split("</details>", 1)[0]
    assert 'id="login-show-password"' in login
    assert 'id="change-show-passwords"' in change
    # 2.5.8 Target Size: the box itself is at least 24 by 24 CSS px at the default root size.
    box = dict(_rules_for('input[type="checkbox"]')[0])
    for dimension in ("width", "height"):
        size = re.fullmatch(r"([\d.]+)rem", box.get(dimension, ""))
        assert size and float(size.group(1)) * 16 >= 24, f"checkbox {dimension} {box.get(dimension)}"


def test_the_password_inputs_are_read_from_the_delivered_markup() -> None:
    """Each has an id of its own, and the field each show switch reveals is one of them: the
    set the checks below cover is read from the page, so it can only ever grow past the
    fields the switches name -- never quietly lose one."""
    assert PASSWORD_INPUTS, "the delivered markup has no password input"
    for ids in PASSWORD_INPUT_TAGS:
        assert len(ids) == 1, f"a password input carries {len(ids)} id attributes: {ids}"
        assert re.fullmatch(r"[\w-]+", ids[0]), f"a password input's id is not one token: {ids}"
    assert len(PASSWORD_INPUTS) == len(PASSWORD_INPUT_TAGS), "a password input has no id"
    assert len(set(PASSWORD_INPUTS)) == len(PASSWORD_INPUTS), PASSWORD_INPUTS
    revealed = [
        field for switch in PASSWORD_SWITCHES for field in _typed_fields(_listener(switch, "change"), "")
    ]
    assert revealed, "no switch reveals a field"
    assert set(revealed) <= set(PASSWORD_INPUTS), (
        f"a switch reveals {sorted(set(revealed) - set(PASSWORD_INPUTS))}, not delivered masked"
    )


def test_the_switches_and_the_error_lines_are_read_from_the_delivered_markup() -> None:
    """#86, PR #88 review (the #82 finding, r4835649956, for the two lists still written by
    hand): every checkbox the page delivers is a show-password switch, and every error line in
    the signed-in view is something a sign-in leaves there. Each set is read from the markup
    and has to be the page's own: the switches its SHOW_PASSWORD_SWITCHES, the lines the ones
    clearSignedInView empties -- so a switch or a line added to the page cannot be left out."""
    assert PASSWORD_SWITCHES, "the delivered markup has no checkbox"
    for ids in PASSWORD_SWITCH_TAGS:
        assert len(ids) == 1 and re.fullmatch(r"[\w-]+", ids[0]), f"a checkbox's id: {ids}"
    assert sorted(PASSWORD_SWITCHES) == sorted(_named_lists().get("SHOW_PASSWORD_SWITCHES", [])), (
        "a checkbox on the page is not in SHOW_PASSWORD_SWITCHES, or the list names another"
    )

    assert SIGNED_IN_ERROR_LINES, "the signed-in view has no error line"
    for ids, _ in ERROR_LINES:
        assert len(ids) == 1 and re.fullmatch(r"[\w-]+", ids[0]), f"an error line's id: {ids}"
    error_lines = {found for ids, _ in ERROR_LINES for found in ids}
    helpers = _helpers()
    assert "clearSignedInView" in helpers, "clearSignedInView is gone"
    emptied = re.findall(r'\btext\(\$\("([\w-]+)"\), ""\);', _inlined(helpers["clearSignedInView"]))
    assert sorted(set(emptied) & error_lines) == sorted(SIGNED_IN_ERROR_LINES), (
        "the error lines clearSignedInView empties are not every one in the signed-in view"
    )


def test_every_element_the_script_names_is_in_the_markup() -> None:
    """#86, PR #88 delta review: `$("id")` on an id the page does not deliver is null, and the
    first write to it throws -- inside hideSecretPanel that would stop pagehide, logout and the
    teardown before they mask a field, which no straight-line check can see. So every id the
    script names is one the markup has."""
    named = set(re.findall(r'\$\("([^"]*)"\)', CODE.split("<script>", 1)[1]))
    delivered = set(re.findall(r'(?<![\w-])id="([^"]*)"', STATIC_MARKUP))
    assert named, "the script names no element"
    assert named <= delivered, f"the script names {sorted(named - delivered)}, which the page does not deliver"


def test_no_password_field_goes_to_a_spellchecker() -> None:
    """Shown as text, a password is what enhanced spellcheck services send off the machine."""
    for field in PASSWORD_INPUTS:
        tag = _open_tag(field)
        assert 'spellcheck="false"' in tag, f"#{field} can be spellchecked"
        assert 'type="password"' in tag, f"#{field} is not masked as delivered"


def test_a_revealed_password_is_typed_as_entered() -> None:
    """Shown as text on a phone, a field would capitalise its first letter and autocorrect:
    both new-password fields change alike, the match check passes, and the password saved
    is not the one the person typed."""
    for field in PASSWORD_INPUTS:
        tag = _open_tag(field)
        assert 'autocapitalize="none"' in tag, f"#{field} can be autocapitalised when shown"
        assert 'autocorrect="off"' in tag, f"#{field} can be autocorrected when shown"


def test_a_new_sign_in_starts_without_an_earlier_secret() -> None:
    """An issue answer landing between a teardown and the next sign-in still matches the
    generation and writes its secret into the hidden panel; the next sign-in clears it before
    the view is shown."""
    shown = _inlined(_function_body("function showApp(session) {"))
    reveal = '$("app").classList.remove("hidden")'
    steps = ("signedInGeneration += 1;", PANEL_HIDDEN, SECRET_DROPPED, reveal)
    _assert_in_order(shown, steps, "showApp")


def test_each_switch_governs_the_fields_of_its_own_form() -> None:
    login = _listener("login-show-password", "change")
    assert '$("password").type = $("login-show-password").checked ? "text" : "password";' in login
    change = _listener("change-show-passwords", "change")
    assert 'var type = $("change-show-passwords").checked ? "text" : "password";' in change
    assert _typed_fields(change, "type;") == ["current-password", "new-password", "new-password-confirm"], (
        "the change form's switch no longer shows and hides exactly its three fields"
    )
    # Each listener is all of that and nothing else, like the other short bodies (#86, PR #88
    # delta review): `type = "text";` after the switch is read would leave the change form's
    # fields shown whatever the switch says.
    assert _normalised(login) == LOGIN_SWITCH_BODY, login
    assert _normalised(change) == CHANGE_SWITCH_BODY, change


def test_the_teardown_masks_every_field_again() -> None:
    """Blanked and masked, every one, and both switches off -- read with the helpers the
    teardown calls, so it holds whichever of them a step lives in."""
    teardown = _inlined(_without_guard_arm(_teardown_body()))
    assert sorted(_assigned(teardown, '.value = "";')) == sorted(PASSWORD_INPUTS), (
        "a password field keeps what was typed into it after sign-out"
    )
    assert sorted(_typed_fields(teardown, MASKED_TYPE)) == sorted(PASSWORD_INPUTS), (
        "a field shown as text stays shown after sign-out"
    )
    assert sorted(_assigned(teardown, SWITCHED_OFF)) == sorted(PASSWORD_SWITCHES), (
        "a show-password switch stays on after sign-out"
    )


def test_every_page_load_starts_with_both_switches_off() -> None:
    """Firefox restores a checkbox's checked state across a reload, while each field's type
    comes fresh from the markup, so a switch can load checked beside a masked field. Logout
    reloads rather than calling returnToSignIn, so the teardown's reset never sees that load:
    a reset counts here only where it runs when the script does -- inside no function but the
    script's own wrapper. A walk over a list of switches counts by where the walk starts: its
    callback runs right then."""
    wrapper = CODE.index('(function () {\n  "use strict";') + 1
    functions = _function_literals()
    assert any(start == wrapper for start, _, _ in functions), "the script's wrapper moved"

    def on_load(index: int) -> bool:
        return all(start == wrapper for start, body, end in functions if body <= index <= end)

    reset_on_load = [
        field for start, ids, each in _walks(CODE) if f"$(id){SWITCHED_OFF}" in each and on_load(start)
        for field in ids
    ]
    reset_on_load += [
        match.group(1)
        for match in re.finditer(rf'\$\("([\w-]+)"\){re.escape(SWITCHED_OFF)}', CODE)
        if on_load(match.start())
    ]
    for switch in PASSWORD_SWITCHES:
        assert switch in reset_on_load, f"#{switch} is reset only inside a function, never on load"


# --- AC-45 / AC-46: badges and the threshold --------------------------------------------------


def test_a_status_badge_is_a_drawn_shape_and_a_word() -> None:
    badge = _function_body("function statusBadge(key) {")
    assert (
        'var expiring = key.status === "active" && key.remaining_days !== null '
        "&& key.remaining_days <= EXPIRING_SOON_DAYS;"
    ) in badge
    labels = re.search(r"var labels = \{([^}]*)\};", badge)
    assert labels, "the badge words are gone"
    assert dict(re.findall(r'(\w+): "([^"]*)"', labels.group(1))) == STATUS_LABELS
    assert 'glyph.setAttribute("aria-hidden", "true");' in badge
    assert "text(label, labels[kind] || key.status);" in badge
    assert 'badge.className = "badge badge-" + kind;' in badge
    load_keys = _function_body("function loadKeys() {")
    assert "statusBadge(key)" in load_keys and "expiryCell(key)" in load_keys

    for kind in STATUS_LABELS:
        assert any(f".badge-{kind}" in sel for _, sel, _ in _css_rules()), f"no colour for {kind}"
        shape = dict(_rules_for(f".badge-{kind} .glyph::before")[0])
        assert {"border-radius", "clip-path", "border"} & shape.keys(), f"{kind} has no shape"
    glyph = dict(_rules_for(".glyph::before")[0])
    assert glyph.get("content") == '""'
    for banned in ("<img", "<svg", "data:"):
        assert banned not in CONSOLE_PAGE_HTML, f"the page carries {banned}"


def test_expiring_soon_is_the_admin_threshold() -> None:
    match = ADMIN_THRESHOLD.search(ADMIN_CONSTANTS.read_text(encoding="utf-8"))
    assert match, f"{ADMIN_CONSTANTS} no longer exports EXPIRING_SOON_DAYS"
    assert int(match.group(1)) == CONSOLE_EXPIRING_SOON_DAYS
    binding = f"var EXPIRING_SOON_DAYS = {CONSOLE_EXPIRING_SOON_DAYS};"
    assert CODE.count(binding) == 1, "the page does not bind the threshold it was given"
    assert not re.search(r"__[A-Z_]+__", CONSOLE_PAGE_HTML), "a placeholder was left unfilled"


# --- AC-47: the expiry cell ---------------------------------------------------------------


def test_an_unreadable_expiry_is_shown_as_sent() -> None:
    """format() throws on an invalid date, and one throw stops the whole list from rendering."""
    body = _function_body("function expiryDate(iso) {")
    fallback = "if (isNaN(date.getTime())) { return iso; }"
    formatter = (
        'new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "long", day: "numeric" })'
        ".format(date)"
    )
    for marker in ("var date = new Date(iso);", fallback, formatter):
        assert marker in body, f"{marker} is gone from the expiry formatter"
    assert body.index(fallback) < body.index(formatter)


def test_the_expiry_cell_shows_the_date_the_days_left_and_keeps_the_timestamp() -> None:
    cell = _function_body("function expiryCell(key) {")
    for marker in (
        'cell.setAttribute("title", key.expires_at);',
        "text(date, expiryDate(key.expires_at));",
        'if (key.status === "active" && typeof key.remaining_days === "number") {',
        'text(left, key.remaining_days + "일 남음");',
    ):
        assert marker in cell, f"{marker} is gone from the expiry cell"
    assert ".textContent" not in cell and "innerHTML" not in cell


def test_the_date_and_the_days_left_are_not_read_as_one_word() -> None:
    """Shown as two blocks, the date and "N일 남음" would reach a screen reader and the
    clipboard as one run ("2027년 1월 4일30일 남음"); a visually hidden comma sits between."""
    cell = _function_body("function expiryCell(key) {")
    for marker in ('gap.className = "visually-hidden";', 'text(gap, ", ");', "cell.appendChild(gap);"):
        assert marker in cell, f"{marker} is gone from the expiry cell"
    assert "cell.appendChild(left);" in cell
    assert cell.index("cell.appendChild(gap);") < cell.index("cell.appendChild(left);")


# --- AC-48 ------------------------------------------------------------------------------------


def test_no_message_is_a_substring_of_another() -> None:
    """announce() drops a message already standing by substring, so one sentence inside
    another would silently swallow the shorter -- and two live regions saying overlapping
    things are hard to tell apart when heard rather than read."""
    regions = "|".join(re.escape(element_id) for element_id in LIVE_REGION_IDS)
    # A message call is one line; a write into a region can span three (the conflict ternary).
    calls = re.findall(
        rf'(?<!function )\b(?:announce|returnToSignIn)\(([^\n]*?)\);'
        rf'|text\(\$\("(?:{regions})"\),(.*?)\);',
        CODE,
        re.S,
    )
    literals = {
        literal
        for call in calls
        for argument in call
        for literal in re.findall(r'"([^"]*)"', argument)
        if re.search(r"[A-Za-z가-힣]", literal)
    }
    session_ended = re.search(r'var SESSION_ENDED_MESSAGE = "([^"]*)";', CODE)
    assert session_ended
    literals.add(session_ended.group(1))
    assert {COPIED, COPY_FAILED} <= literals, "the copy sentences were not read as messages"
    for one in literals:
        for other in literals - {one}:
            assert one not in other, f"{one!r} is inside {other!r}"


# --- #81: leaving the page, and outcomes that outlive what they were about --------------------

LOGOUT_PENDING = "로그아웃하는 중입니다."
LOGOUT_FAILED = "로그아웃하지 못했습니다. session이 아직 유효할 수 있으니 다시 시도하세요."
LOGOUT_REQUEST = 'api("/console/logout", { method: "POST" }).then(function (response)'
# #83 replaced the #81 handler, which reloaded on both outcomes, with one that reloads only on
# a 2xx and otherwise stays signed in, through this one arm.
LOGOUT_FAILED_ARM = "var failed = function ()"
# The failure arm replaces the status line only while it still holds the pending sentence.
PENDING_STILL_STANDING = 'if ($("page-status").textContent === LOGOUT_PENDING_MESSAGE)'
PAGEHIDE = 'window.addEventListener("pagehide", hideSecrets);'
# What leaving does not do: it only stops showing. Blanking a field, writing a sentence,
# moving focus, ending the sign-in and the request are the logout's own steps, around it.
NOT_ON_LEAVING = (".value =", "announce(", 'text($("page-status")', ".focus(", "signedInGeneration", "api(")
# The logout before its request leaves: the three statements it opens with, then the rest.
LOGOUT_OPENS = ("signedInGeneration += 1;", "hideSecrets();", "var generation = signedInGeneration;")
LOGOUT_UNDER_WAY = (
    '$("logout-button").disabled = true;',
    'text($("page-status"), "");',
    "announce(LOGOUT_PENDING_MESSAGE);",
    '$("page-status").focus();',
    "var failed = function () {};",
)


def _logout() -> tuple[str, str, str, str]:
    """The logout listener in four parts: what runs before its request leaves (the failure arm
    cut out), the failure arm, the callback the answer reaches, and what follows that
    callback in the same `.then(`."""
    handler = _listener("logout-button", "click")
    for marker in (LOGOUT_FAILED_ARM, LOGOUT_REQUEST):
        assert marker in handler, f"{marker} is gone from the logout handler"
    failed = _branch_body(handler, LOGOUT_FAILED_ARM)
    before = handler.split(LOGOUT_REQUEST, 1)[0].replace(failed, "", 1)
    opening = handler.index("{", handler.index(LOGOUT_REQUEST) + len(LOGOUT_REQUEST))
    closing = _closing_brace(handler, opening)
    return before, failed, handler[opening + 1:closing], handler[closing + 1:]


def test_leaving_hides_the_secret_and_masks_both_forms() -> None:
    """The one piece logout and pagehide share: the panel through its one hiding place, every
    password field back to type=password, and both switches off to agree with them. Read with
    the helpers it calls (#86), so it holds whichever of them a step lives in."""
    hide = _function_body("function hideSecrets() {")
    leaving = _inlined(hide)
    assert "hideSecretPanel" in _calls(hide), "leaving hides the panel some other way"
    _assert_in_order(leaving, (PANEL_HIDDEN, SECRET_DROPPED), "leaving")
    assert sorted(_typed_fields(leaving, MASKED_TYPE)) == sorted(PASSWORD_INPUTS)
    assert sorted(_assigned(leaving, SWITCHED_OFF)) == sorted(PASSWORD_SWITCHES), (
        "a switch stays on beside a field leaving has masked"
    )
    for step in NOT_ON_LEAVING:
        assert step not in leaving, f"leaving does {step}, which belongs to the logout around it"
    # And nothing else (#86, PR #88 review): each statement is one of the panel's one hiding
    # place, or masks a field or turns a switch off -- a walk doing only that to each id.
    rest = leaving
    for match in FIELD_LOOP.finditer(leaving):
        each = _statements(match.group(3))
        if len(each) == 1 and each[0] in MASK_EACH:
            rest = rest.replace(match.group(0), "", 1)
    panel = _statements(_inlined(_helpers()["hideSecretPanel"]))
    for statement in _statements(rest):
        assert statement in panel or MASK_ONE.fullmatch(statement), (
            f"leaving does {statement}, which neither hides the panel nor masks"
        )


def test_leaving_and_the_teardown_mask_every_password_input_the_page_has() -> None:
    """Exactly the password inputs in the markup, each once: a field added to the page and
    left out of either list stays shown as text after leaving or signing out."""
    masked = {
        "hideSecrets": _typed_fields(_inlined(_function_body("function hideSecrets() {")), MASKED_TYPE),
        "returnToSignIn": _typed_fields(_inlined(_without_guard_arm(_teardown_body())), MASKED_TYPE),
    }
    assert {name: sorted(fields) for name, fields in masked.items()} == dict.fromkeys(
        masked, sorted(PASSWORD_INPUTS)
    )


def test_what_the_sign_in_and_leaving_clear_runs_every_time() -> None:
    """#86, PR #88 review. The pins above read what runs as text, and text inside an `if`, a
    deferred callback or after an early return still reads as present and in order. So the
    helpers that hide the secret, clear the view and mask the fields run straight through --
    nothing that branches, loops, returns or opens a block, beyond their walks of one statement
    and the loop emptying the key rows -- and each helper showApp, the teardown and leaving
    call, and each walk of the teardown, is one of their own statements, outside every block,
    with no return before it. maskPasswordFields serves pagehide, logout and the teardown at
    once, so one condition in it would take masking off all three. And the teardown runs
    leaving itself, so a step added to leaving reaches it."""
    helpers = _helpers()
    for name in SECRET_PATH_HELPERS:
        assert name in helpers, f"{name} is gone"
        branching = _branching(_inlined(helpers[name]))
        assert not branching, f"{name} does not run straight through: {branching}"

    call = re.compile(rf"(?<![\w.$])(?:{'|'.join(map(re.escape, helpers))})\(\);")
    teardown = _without_guard_arm(_teardown_body())
    for where, body in (
        ("showApp", _function_body("function showApp(session) {")),
        ("returnToSignIn", teardown),
        ("hideSecrets", helpers["hideSecrets"]),
    ):
        sites = [match.start() for match in call.finditer(body)]
        assert sites, f"{where} calls no helper"
        for at in sites + [start for start, _, _ in _walks(body)]:
            assert _unconditional(body, at), (
                f"{where} runs {_normalised(body[at:]).split(';', 1)[0]} only some of the time"
            )
    called = [match.group(0) for match in call.finditer(teardown)]
    assert "hideSecrets();" in called, "the teardown does not run what leaving runs"


def test_only_the_two_switches_ever_show_a_password() -> None:
    """#86, PR #88 review, page-wide so that no path -- leaving, the teardown, logout, the
    observer's setup -- can show a field again after masking it, through whatever helper. A
    type is set to anything but "password" only by the two switch listeners, each to what its
    switch says, and on elements the script creates, which are no fields; every write to a
    checked state turns a switch off -- only the person ever turns one on; and no other
    spelling sets a type or an autocomplete token (#86, PR #88 delta review)."""

    def shown(body: str) -> list[tuple[str, str]]:
        return [(name, value.strip()) for name, value in TYPE_WRITE.findall(body) if value.strip() != '"password"']

    login = shown(_listener("login-show-password", "change"))
    change = shown(_listener("change-show-passwords", "change"))
    assert login == [("", LOGIN_SWITCH_TYPE)], login
    assert change == [("", "type")], change
    # A created element is left out by the name it is bound to, and that name is bound once,
    # to what was created: rebound to a field first, a type set on it would show the field.
    functions = _function_literals()
    on_created = []
    for _, body_start, body_end in functions:
        own = _own_body(body_start, body_end, functions)
        for name in CREATED_ELEMENT.findall(own):
            bound = re.findall(rf"(?<![\w$.]){re.escape(name)}\s*=(?!=)", CODE[body_start:body_end])
            assert len(bound) == 1, f"{name} is created and then bound to something else: {bound}"
            on_created += [write for write in shown(own) if write[0] == name]
    load_keys = _function_body("function loadKeys() {")
    assert 'var button = document.createElement("button");' in load_keys
    assert 'button.type = "button";' in load_keys and ("button", '"button"') in on_created, load_keys
    rest = sorted((Counter(shown(CODE)) - Counter(on_created)).elements())
    assert rest == sorted([*login, *change]), f"something else shows a field: {rest}"
    turned = [value.strip() for value in CHECKED_WRITE.findall(CODE)]
    assert turned and set(turned) == {"false"}, f"a script turns a switch on: {turned}"

    script = CODE.split("<script>", 1)[1]
    assert script.count(TOKEN_FOLLOWS_TYPE) == 1, "the observer's rule is gone or repeated"
    elsewhere = script.replace(TOKEN_FOLLOWS_TYPE, "", 1)
    assert not re.search(r"""(?:set|remove|toggle)Attribute\(\s*["'](?:type|autocomplete)["']""", elsewhere), (
        "a type or an autocomplete token is set through its attribute outside the observer's rule"
    )
    assert not re.search(r"\.autocomplete\s*=(?!=)", script), "an autocomplete token is set as a property"
    assert not re.search(r"""\[\s*["'](?:type|autocomplete)["']\s*\]\s*=(?!=)""", script), (
        "a type or an autocomplete token is set by a computed property name"
    )


def test_the_helpers_are_only_declared_called_or_listened_with() -> None:
    """#86, PR #88 review: the pins read what runs by inlining each helper's declared body, so
    that body has to be what runs -- declared once, and only ever called or handed to a
    listener. `maskPasswordFields = function () {};` would leave every pin reading masking
    that no longer happens."""
    for name in _helpers():
        uses = len(re.findall(rf"\b{name}\b", CODE))
        declared = len(re.findall(rf"\bfunction {name}\(", CODE))
        called = len(re.findall(rf"(?<![\w.$]){name}\(\)", CODE)) - declared
        listened = len(re.findall(rf'addEventListener\("\w+", {name}\)', CODE))
        assert declared == 1, f"{name} is declared {declared} times"
        assert uses == declared + called + listened, f"{name} is used other than called or listened with"


def test_logout_ends_the_sign_in_before_its_request_leaves() -> None:
    """Logout used to reload only once its POST answered, and never moved the generation: an
    issue answer landing in between was taken for the current sign-in's, and its secret went
    into the page. The generation moves first, then the screen is cleared, then the request
    goes (#81) -- the button disabled and the pending sentence said on a cleared line, with
    focus on it. And only a 2xx reloads (#83): the next test holds that half."""
    before, _, _, _ = _logout()
    assert _normalised(before).startswith("signedInGeneration += 1;"), (
        "something runs before the sign-in ends"
    )
    # #86, PR #88 review: the sign-in ends, the screen is cleared and the generation is taken
    # first, unconditionally and with nothing between them; what follows before the request is
    # exactly the steps below, each once, and the page sends one logout.
    statements = _statements(before)
    assert statements[:3] == list(LOGOUT_OPENS), statements[:3]
    assert sorted(statements[3:]) == sorted(LOGOUT_UNDER_WAY), (
        f"the logout does something else before its request: {statements[3:]}"
    )
    assert CODE.count("/console/logout") == 1, "the page sends a second logout"
    opening = _inlined(before)
    steps = (
        "signedInGeneration += 1;",
        PANEL_HIDDEN,
        SECRET_DROPPED,
        "var generation = signedInGeneration;",
        '$("logout-button").disabled = true;',
        'text($("page-status"), "");',
        "announce(LOGOUT_PENDING_MESSAGE);",
        '$("page-status").focus();',
    )
    _assert_in_order(opening, steps, "the logout before its request")
    assert sorted(_typed_fields(opening, MASKED_TYPE)) == sorted(PASSWORD_INPUTS), (
        "a password shown as text stays shown while the logout is out"
    )
    assert sorted(_assigned(opening, SWITCHED_OFF)) == sorted(PASSWORD_SWITCHES)


def test_logout_reloads_only_when_the_server_signed_the_session_out() -> None:
    """The decision of #83, piece by piece, so a failure names the piece that moved.

    The reload sits inside the `response.ok` branch and nowhere else on the page; both the
    refusal and the rejection reach the one failure arm, which gives the button back, says the
    session may still be live, and reads the list again under the new generation -- and
    clears the status line first only while the pending sentence is still the one on it.
    """
    _, failed, answered, after = _logout()
    assert CODE.count("window.location.reload()") == 1, "the page reloads somewhere else too"
    ok = "if (response.ok)"
    assert _normalised(answered).startswith(ok), "the answer is acted on before its status is read"
    granted = _branch_body(answered, ok)
    _assert_in_order(granted, ("window.location.reload();", "return;"), "the 2xx arm")
    assert _normalised(answered.split(granted, 1)[1]) == "} failed();", (
        "an answer that is not a 2xx does not go, every time, to the failure arm"
    )
    assert re.match(r"\s*,\s*failed\s*\);", after), "a logout that got no answer is dropped"

    steps = (
        '$("logout-button").disabled = false;',
        GUARD,
        PENDING_STILL_STANDING,
        f'announce("{LOGOUT_FAILED}");',
        "loadKeys();",
        "loadUsage(usageDays);",
    )
    _assert_in_order(failed, steps, "the logout's failure arm")
    # #86, PR #88 review: nothing runs before the guard but giving the button back -- a stale
    # answer moves no focus and writes nothing -- and the guard's is the arm's only way out.
    assert _normalised(failed).startswith(" ".join(steps[:2])), (
        "something runs before the failure arm checks it is still the current sign-in's"
    )
    assert len(re.findall(r"\breturn\b", failed)) == 1, "the failure arm leaves early"
    pending_only = _branch_body(failed, PENDING_STILL_STANDING)
    assert 'text($("page-status"), "")' in pending_only
    assert 'text($("page-status")' not in failed.replace(pending_only, "", 1), (
        "a failed logout erases a sentence that is not the logout's own"
    )
    # No navigation of any spelling in the arm (#83), and the 2xx reload is the page's one.
    assert "location" not in failed, "a failed logout navigates to the sign-in form"
    assert len(re.findall(r"\blocation\b", CODE)) == 1, "the page navigates somewhere else too"
    assert f'var LOGOUT_PENDING_MESSAGE = "{LOGOUT_PENDING}";' in HEAD


def test_a_failed_logout_names_its_own_sentences_apart_from_every_other() -> None:
    """announce() drops a sentence already standing by substring, and the failure arm replaces
    the line only while it holds exactly the pending sentence: either breaks if one logout
    sentence sits inside another message. test_no_message_is_a_substring_of_another reads
    literal arguments only, so the named pending sentence is checked here."""
    messages = set(re.findall(r'(?:announce|returnToSignIn)\("([^"]*)"', CODE))
    messages |= set(re.findall(r'var [A-Z_]+_MESSAGE = "([^"]*)";', CODE))
    assert {LOGOUT_PENDING, LOGOUT_FAILED} <= messages, messages
    for one in (LOGOUT_PENDING, LOGOUT_FAILED):
        for other in messages - {one}:
            assert one not in other and other not in one, f"{one!r} overlaps {other!r}"


def test_pagehide_clears_the_page_and_nothing_blocks_the_cache() -> None:
    """A page restored from the back/forward cache comes back as it was hidden, so pagehide
    is where the secret and a shown password leave. Registered when the script runs -- inside
    no function but the wrapper -- and no unload or beforeunload listener anywhere."""
    assert CODE.count(PAGEHIDE) == 1, "pagehide does not hide the secrets, or does it twice"
    wrapper = CODE.index('(function () {\n  "use strict";') + 1
    at = CODE.index(PAGEHIDE)
    enclosing = [start for start, body, end in _function_literals() if body <= at <= end]
    assert enclosing == [wrapper], "pagehide is registered inside a handler, not on load"
    assert CODE.count('addEventListener("pagehide"') == 1
    assert "unload" not in CODE, "an unload or beforeunload listener keeps the page from the cache"


def test_a_copy_outcome_is_written_only_for_the_secret_it_copied() -> None:
    """writeText settles later; by then the panel can be closed, a new secret issued into it,
    or the sign-in over. Both outcomes check the sign-in and the secret on screen against what
    was taken when the copy started, before anything -- the dialog's yield included."""
    copy = _listener("copy-button", "click")
    write = "navigator.clipboard.writeText(copied).then(function () {"
    taken = ("var generation = signedInGeneration;", 'var copied = $("secret-value").textContent;')
    for marker in (*taken, write):
        assert marker in copy, f"{marker} is gone from the copy handler"
    for marker in taken:
        assert copy.index(marker) < copy.index(write)
    assert len(re.findall(r"\bgeneration\s*=(?!=)", copy)) == 1, "generation is reassigned"
    outcome = copy.split(write, 1)[1]
    assert "}, function () {" in outcome, "a refused copy is never handled"
    succeeded, refused = outcome.split("}, function () {", 1)
    for callback in (succeeded, refused):
        assert _normalised(callback).startswith(
            f'{GUARD} {SAME_SECRET} yieldRevokeDialog($("copy-button"));'
        ), callback


def test_no_switch_is_restored_by_the_browser() -> None:
    """Measured in Chromium (#81): on a history navigation back, form-state restoration runs
    after the script's on-load reset and re-checked a switch beside its masked field. A
    control marked autocomplete="off" is never saved or restored, so the reset is the state
    every load ends in."""
    for switch in PASSWORD_SWITCHES:
        assert 'autocomplete="off"' in _open_tag(switch), f"#{switch} can be restored checked"


# --- #83 ---------------------------------------------------------------------------------------

PASSWORD_INPUTS_ON_LOAD = 'document.querySelectorAll("input[type=password]")'
# The rule the observer applies on every type change: the field's own token while it is
# masked, "off" while it is shown.
TOKEN_FOLLOWS_TYPE = 'field.setAttribute("autocomplete", field.type === "password" ? token : "off");'


def test_the_teardown_leaves_the_sign_in_generation_alone() -> None:
    """Decided in #83, and the reason is the second-arrival arm.

    The generation tells one sign-in from the next; the next starts in showApp, and logout
    ends one before its request leaves. The teardown is neither: the person at the sign-in
    form is still the one whose requests are answering, and a password change that went
    through after another request found the session gone is the only thing that tells them
    which password to use now. Moved here, the generation would make every such answer stale
    and the arm that adds its sentence unreachable. So exactly two statements move it.
    """
    teardown = _teardown_body()
    assert "signedInGeneration" not in teardown, "the teardown moves the generation"
    assert "signedInGeneration" not in _inlined(teardown), "a helper the teardown calls moves it"
    writes = re.findall(r"\bsignedInGeneration\s*(?:\+\+|--|[-+*/]?=(?!=))[^;]*;", CODE)
    assert sorted(writes) == sorted(
        ["signedInGeneration = 0;", "signedInGeneration += 1;", "signedInGeneration += 1;"]
    ), writes
    shown = _function_body("function showApp(session) {")
    assert shown.lstrip().startswith("signedInGeneration += 1;")
    assert _normalised(_listener("logout-button", "click")).startswith("signedInGeneration += 1;")
    arm = 'if (!$("login-panel").classList.contains("hidden"))'
    assert arm in teardown and "announce(message);" in _branch_body(teardown, arm), (
        "the arm a later answer of the same sign-in adds its sentence through is gone"
    )


def test_a_new_sign_in_starts_from_an_empty_view() -> None:
    """The other half of that decision: answers of an ended sign-in can still write into the
    hidden view -- a key list its rows, a refusal its error line -- and into the status line
    the sign-in form shows, and the next sign-in must not find them there. showApp clears what
    the teardown cleared, and the status line, before the view is shown -- read with the
    helpers it calls, so it holds whichever of them a step lives in."""
    shown = _inlined(_function_body("function showApp(session) {"))
    started, status_cleared = "signedInGeneration += 1;", 'text($("page-status"), "");'
    reveal = '$("app").classList.remove("hidden")'
    _assert_in_order(shown, (started, status_cleared, reveal), "showApp")
    # Each after the sign-in starts and before its view is shown; among themselves they are
    # synchronous writes to a hidden view, in no order anyone can see.
    for step in SIGNED_IN_LEFTOVERS:
        assert step in shown, f"{step} is gone from showApp"
        assert shown.index(started) < shown.index(step) < shown.index(status_cleared), (
            f"showApp does {step} outside the window between the new sign-in and its view"
        )
    assert 'var rows = $("key-rows");' in shown


def test_the_teardown_takes_down_what_the_sign_in_left() -> None:
    """The first half: the teardown that signs the person out (not the second arrival, which
    returns early) leaves nothing of the ended sign-in's view behind the sign-in form, and
    empties the sign-in form's own error line too (#83, #86)."""
    teardown = _inlined(_without_guard_arm(_teardown_body()))
    for step in (*SIGNED_IN_LEFTOVERS, 'text($("login-error"), "");'):
        assert step in teardown, f"the teardown no longer does {step}"


def test_one_definition_of_what_a_sign_in_leaves_serves_both_ends_of_it() -> None:
    """#86: the list is written once, and the teardown, the next sign-in and leaving all use
    it rather than a copy -- a step added to one place reaches every path that needs it.

    What a sign-in leaves in its view is cleared by one helper both showApp and the teardown
    call, and neither writes a step of it itself. Every password field and switch id is
    written in exactly one list in the script, and the masking that leaving and the teardown
    share is one helper both of them call."""
    helpers = _helpers()
    shown = _function_body("function showApp(session) {")
    teardown = _without_guard_arm(_teardown_body())
    leaving = _function_body("function hideSecrets() {")
    holders = [
        name
        for name in _calls(shown) & _calls(teardown)
        if all(step in _inlined(helpers[name]) for step in SIGNED_IN_LEFTOVERS)
    ]
    assert len(holders) == 1, f"what a sign-in leaves is cleared by {holders}, not by one helper"
    for name, body in (("showApp", shown), ("returnToSignIn", teardown)):
        for step in SIGNED_IN_LEFTOVERS:
            assert step not in body, f"{name} writes {step} itself instead of through {holders[0]}"

    script = CODE.split("<script>", 1)[1]
    for field in (*PASSWORD_INPUTS, *PASSWORD_SWITCHES):
        lists = [written for written in re.findall(r"\[([^\[\]]*)\]", script) if f'"{field}"' in written]
        assert len(lists) == 1, f"#{field} is written in {len(lists)} lists in the script"

    maskers = [
        name
        for name in _calls(leaving) & _calls(teardown)
        if sorted(_typed_fields(_inlined(helpers[name]), MASKED_TYPE)) == sorted(PASSWORD_INPUTS)
        and sorted(_assigned(_inlined(helpers[name]), SWITCHED_OFF)) == sorted(PASSWORD_SWITCHES)
    ]
    assert len(maskers) == 1, f"leaving and the teardown mask through {maskers}, not one helper"
    for name, body in (("hideSecrets", leaving), ("returnToSignIn", teardown)):
        assert not _typed_fields(body, MASKED_TYPE) and not _assigned(body, SWITCHED_OFF), (
            f"{name} masks a field or a switch itself instead of through {maskers[0]}"
        )


def test_the_named_field_lists_are_never_changed_after_they_are_declared() -> None:
    """A named list is only declared, walked or joined: a list shortened or replaced later
    would let the checks above read one set of ids while the page walks another."""
    lists = _named_lists()
    assert {"PASSWORD_FIELDS", "CHANGE_PASSWORD_FIELDS", "SHOW_PASSWORD_SWITCHES"} <= lists.keys()
    for name in lists:
        uses = len(re.findall(rf"\b{name}\b", CODE))
        declared = len(re.findall(rf"\bvar {name} = ", CODE))
        walked = len(re.findall(rf"\b{name}\.forEach\(function \(id\) \{{", CODE))
        joined = len(re.findall(rf"\.concat\({name}\);", CODE))
        assert declared == 1, f"{name} is declared {declared} times"
        assert uses == declared + walked + joined, f"{name} is used other than walked or joined"


def test_a_password_shown_as_text_is_never_saved_with_the_page() -> None:
    """Measured in Chromium 153 (#83): a field revealed as text had its value written into the
    profile's Sessions/ file within seconds, and a killed browser never runs pagehide. Every
    field delivered as a password carries autocomplete="off" while it is shown and its own
    token again when masked, following the type attribute itself -- registered when the script
    runs, inside no function but the wrapper, so every later type change goes through it.

    Piece by piece: every password input as the page loads, each field's own token read once
    then, and an observer on that field's type attribute that applies the rule above."""
    assert CODE.count(PASSWORD_INPUTS_ON_LOAD) == 1
    start = CODE.index(PASSWORD_INPUTS_ON_LOAD)
    each_field = f"{PASSWORD_INPUTS_ON_LOAD}.forEach(function (field) {{"
    assert CODE.startswith(each_field, start), "the observer is not set up for each password input"
    opening = start + len(each_field) - 1
    per_field = _normalised(CODE[opening + 1:_closing_brace(CODE, opening)])
    token = 'var token = field.getAttribute("autocomplete");'
    watcher = "new MutationObserver(function () {"
    _assert_in_order(per_field, (token, watcher), "the per-field setup")
    callback = _branch_body(per_field, watcher.rstrip(" {"))
    assert TOKEN_FOLLOWS_TYPE in callback, (
        "the observer does not give a shown field off and a masked one its token"
    )
    # #86, PR #88 review: the rule is all the observer does -- not under a condition, not
    # overwritten, the token not read again -- and the setup around it is the token read and
    # the observe call, nothing more; and nothing else on the page sets autocomplete.
    assert _normalised(callback) == TOKEN_FOLLOWS_TYPE, callback
    setup = _statements(per_field.replace(callback, "", 1))
    assert len(setup) == 2 and setup[0] == token, setup
    assert setup[1].startswith("new MutationObserver(function () {}).observe(field, {"), setup
    assert CODE.count('setAttribute("autocomplete"') == 1, "something else sets autocomplete"
    observed = re.search(r"\}\)\.observe\(field, \{([^{}]*)\}\);", per_field)
    assert observed, "the observer watches something other than the field"
    assert re.search(r"\battributes: true\b", observed.group(1)), observed.group(1)
    watched = re.search(r"\battributeFilter: \[([^\[\]]*)\]", observed.group(1))
    assert watched and re.findall(r'"([^"]*)"', watched.group(1)) == ["type"], observed.group(1)
    wrapper = CODE.index('(function () {\n  "use strict";') + 1
    enclosing = [begin for begin, body, close in _function_literals() if body <= start <= close]
    assert enclosing == [wrapper], "the observer is set up inside a handler, not on load"
    for field in PASSWORD_INPUTS:
        token = re.search(r'\bautocomplete="([^"]*)"', _open_tag(field))
        assert token and token.group(1) not in ("", "off"), (
            f"#{field} has no token of its own to get back when it is masked again"
        )
