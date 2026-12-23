"""What the console page holds about Enter, the locked 발급, its placeholders and its usage note
(#107).

Like the other console-page tests these read the delivered page: the console lane
(admin-ui/console-e2e/enter.spec.ts, keys.spec.ts, layout.spec.ts) measures what they come to
in Chromium. Every order check first asserts that each thing it orders is there at all.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

from llm_auth_gateway.page import CONSOLE_PAGE_HTML

from tests.security.test_console_page_invariants import STATIC_MARKUP, _branch_body, _open_tag, page_code
from tests.security.test_console_page_presentation import _rules_for
from tests.unit.test_console_page_behaviour import (
    _function_literals,
    _helpers,
    _listener,
    _listeners,
    _normalised,
    _statements,
)
from tests.unit.test_console_session_recovery import KEY_ISSUE, _handler


CODE = page_code()
# Each input group's form, its submit button, and the fields Enter submits it from.
FORMS = {
    "login-form": ("login-button", ("username", "password", "login-show-password")),
    "issue-form": ("issue-button", ("project", "label")),
    "password-form": (
        "password-button",
        ("current-password", "new-password", "new-password-confirm", "change-show-passwords"),
    ),
}
STOPPED = "event.preventDefault();"
SECRET_ON_SCREEN = 'if (!$("secret-box").classList.contains("hidden")) { return; }'
LOCKED = '$("issue-button").disabled = true;'
UNLOCKED = '$("issue-button").disabled = false;'
LOCKED_NOTE = "secret을 저장하고 패널을 닫으면 새 key를 발급할 수 있습니다."
REPEAT_GUARD = 'if (event.key === "Enter" && event.repeat) { event.preventDefault(); }'
BASE_URL = 'var baseUrl = (window.origin === "null" ? "<게이트웨이 주소>" : window.origin) + "/v1";'
DESCRIBED = '$("issue-button").setAttribute("aria-describedby", "issue-locked");'
UNDESCRIBED = '$("issue-button").removeAttribute("aria-describedby");'
# One issue at a time (#107 review): the mark, the guard, where it is set and where it goes.
IN_FLIGHT = "var issuingGeneration = null;"
IN_FLIGHT_GUARD = "if (issuingGeneration === signedInGeneration) { return; }"
IN_FLIGHT_SET = "issuingGeneration = signedInGeneration; var generation = signedInGeneration;"
IN_FLIGHT_CLEARED = (
    "}).finally(function () { if (issuingGeneration === generation) { issuingGeneration = null; } });"
)
FOCUS_TO_COPY = (
    "var active = document.activeElement; "
    'if (!active || active === document.body || $("issue-form").contains(active)) '
    '{ $("copy-button").focus(); }'
)
BASE_URL_TARGETS = ("usage-base-url", "usage-env-base-url")


class _Forms(HTMLParser):
    """Every <form> in the markup, with its attributes and the ids of the elements inside it,
    and every form control's attributes, wherever it is."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[tuple[dict[str, str | None], list[str]]] = []
        self.controls: list[tuple[str, dict[str, str | None]]] = []
        self._open: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "form":
            assert self._open is None, "a form is nested in a form"
            self._open = []
            self.forms.append((attributes, self._open))
        elif self._open is not None and attributes.get("id"):
            self._open.append(attributes["id"] or "")
        if tag in ("input", "button", "select", "textarea"):
            self.controls.append((tag, attributes))

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._open = None


def _forms() -> _Forms:
    parser = _Forms()
    parser.feed(STATIC_MARKUP)
    parser.close()
    return parser


# --- Enter submits, and nothing navigates ------------------------------------------------------


def test_each_input_group_is_a_form_its_own_fields_submit() -> None:
    """Enter in a field submits that field's form: the browser clicks the form's default button,
    its first submit button. So each group is one form holding its own fields and exactly one
    submit button, the button that names the action -- and nothing in it the browser would read
    as a form submission target."""
    parsed = _forms()
    found = {attributes.get("id"): (attributes, inside) for attributes, inside in parsed.forms}
    assert sorted(found) == sorted(FORMS), f"the page's forms are {sorted(map(str, found))}"
    for form_id, (button, fields) in FORMS.items():
        attributes, inside = found[form_id]
        assert "novalidate" in attributes, f"#{form_id} lets the browser's validation speak first"
        for target in ("action", "method", "target", "enctype"):
            assert target not in attributes, f"#{form_id} carries {target}"
        for field in fields:
            assert field in inside, f"#{field} is not in #{form_id}"
        assert button in inside, f"#{button} is not in #{form_id}"
        assert 'type="submit"' in _open_tag(button), f"#{button} is not #{form_id}'s submit button"
    submits = [attributes.get("id") for tag, attributes in parsed.controls if attributes.get("type") == "submit"]
    assert sorted(map(str, submits)) == sorted(button for button, _ in FORMS.values()), submits
    # Every other button is type=button, so none of them submits whatever form it sits near.
    for tag, attributes in parsed.controls:
        if tag == "button" and attributes.get("id") not in submits:
            assert attributes.get("type") == "button", f"#{attributes.get('id')} is not type=button"


def test_no_form_control_carries_a_name() -> None:
    """A form submits only controls that have a name. With none, a submission that nothing
    stopped -- a browser ignoring form-action 'none' -- would carry no field, so no password
    or secret could ever reach a URL."""
    controls = _forms().controls
    assert controls, "the markup has no form control"
    for tag, attributes in controls:
        assert "name" not in attributes, f"<{tag} id={attributes.get('id')}> has a name"
    assert not re.search(r"\.name\s*=(?!=)|setAttribute\(\s*[\"']name[\"']", CODE), (
        "the script gives a control a name"
    )


def test_each_form_stops_its_submission_before_anything_else() -> None:
    """The submit listener is the action's one path: a click on the button and Enter in a field
    both arrive as a submission. Stopped first, so nothing it does after -- even a step that
    throws -- can let the browser navigate; and no click listener on the button runs the
    action a second time."""
    for form_id, (button, _) in FORMS.items():
        body = _listener(form_id, "submit")
        assert _normalised(body).startswith(STOPPED), f"#{form_id} acts before stopping the submission"
        assert body.count("preventDefault") == 1
        assert (button, "click") not in _listeners(), f"#{button} still has a click listener of its own"
    assert len(re.findall(r'addEventListener\("submit"', CODE)) == len(FORMS)
    # Each form's own request, and only its own, is made from its listener.
    for form_id, path in (
        ("login-form", "/console/login"),
        ("issue-form", "/console/keys"),
        ("password-form", "/console/password"),
    ):
        assert re.findall(r'api\("([^"]+)"', _listener(form_id, "submit")) == [path], form_id


def test_the_csp_still_refuses_every_form_submission() -> None:
    """The forms changed nothing in the policy: form-action 'none' is still there, so even a
    submission the script did not stop could not leave."""
    policy = re.search(r'<meta http-equiv="Content-Security-Policy"\s+content="([^"]*)"', STATIC_MARKUP)
    assert policy, "the page has no CSP meta"
    assert "form-action 'none'" in policy.group(1).split("; ")


def test_a_held_enter_submits_once() -> None:
    """A held key repeats, and every repeat would submit again: a wrong password held down
    would reach the login lockout in about a second. The guard is registered when the script
    runs (inside no function but the wrapper) and does exactly that, nothing else."""
    header = 'document.addEventListener("keydown", function (event) {'
    assert CODE.count(header) == 1, "the held-Enter guard is gone or repeated"
    start = CODE.index(header)
    assert _normalised(_branch_body(CODE[start:], "function (event)")) == REPEAT_GUARD
    wrapper = CODE.index('(function () {\n  "use strict";') + 1
    enclosing = [begin for begin, body, end in _function_literals() if body <= start <= end]
    assert enclosing == [wrapper], "the guard is registered inside a handler, not on load"
    assert CODE.count('addEventListener("keydown"') == 1


# --- a secret on screen stays there ------------------------------------------------------------


def test_issuing_is_disabled_while_a_secret_is_on_screen() -> None:
    """Disabled and described by its note in the success arm, once the secret is in the panel,
    and given back undescribed in the panel's one hiding place -- which every path that hides it
    runs (closing, leaving, logout, the teardown, the next sign-in; test_console_page_behaviour.py
    holds those). The success arm also empties #issue-error, so no earlier sentence stands beside
    the secret (#107 review)."""
    handler = _normalised(_handler(KEY_ISSUE))
    steps = (
        'text($("issue-error"), "");',
        '$("secret-box").classList.remove("hidden");',
        'text($("secret-value"), body.secret);',
        LOCKED,
        DESCRIBED,
        FOCUS_TO_COPY,
        "loadKeys();",
    )
    for step in steps:
        assert step in handler, f"{step} is gone from the issue answer"
    assert " ".join(steps) in handler, "the success arm no longer runs these together, in order"
    for set_once in (LOCKED, UNLOCKED, DESCRIBED, UNDESCRIBED):
        assert CODE.count(set_once) == 1, f"{set_once} is written more than once"
    panel = _statements(_helpers()["hideSecretPanel"])
    assert panel[-2:] == [UNLOCKED, UNDESCRIBED], "hiding the panel does not give 발급 back, undescribed"
    assert not re.search(r'\$\("issue-button"\)\.disabled\s*=(?!=)(?!\s*(?:true|false);)', CODE)
    assert "aria-describedby" not in _open_tag("issue-button"), (
        "a description in the markup would name the note while it is hidden"
    )
    assert len(re.findall(r"aria-describedby", CODE.split("<script>", 1)[1])) == 2


def test_focus_moves_to_copy_only_from_the_issue_form_or_from_nowhere() -> None:
    """#107 review: an answer can arrive after the person has moved on -- into the password
    form, say. Focus moves to 복사 only when it was in the issue form (발급 itself, or the
    field Enter was pressed in) or nowhere, which is where disabling the focused 발급 drops it."""
    handler = _normalised(_handler(KEY_ISSUE))
    assert handler.count(".focus(") == 1 and FOCUS_TO_COPY in handler


def test_copy_is_described_by_the_warning_and_never_by_the_secret() -> None:
    """Focus lands on 복사 in the same task as the secret region's text changes, and a screen
    reader can drop the polite announcement for the focus change; the warning reaches it as
    복사's description instead. The secret is never a description."""
    copy = _open_tag("copy-button")
    described = re.search(r'aria-describedby="([^"]*)"', copy)
    assert described and described.group(1) == "secret-warning", copy
    warning = re.search(r'<strong id="secret-warning">([^<]*)</strong>', STATIC_MARKUP)
    assert warning and warning.group(1) == "지금 한 번만 보입니다. 이 패널을 닫으면 다시 볼 수 없습니다."
    for reference in re.findall(r'aria-(?:describedby|labelledby)="([^"]*)"', STATIC_MARKUP):
        assert "secret-value" not in reference.split(), "the secret is a description or a name"
    assert "secret-value" not in re.findall(r'setAttribute\("aria-[a-z]+", "([^"]*)"\)', CODE)


def test_issuing_stops_while_a_secret_is_on_screen_or_an_issue_is_out() -> None:
    """The disabled button keeps a click and Enter from getting past a secret on screen; a
    submission that came some other way stops right after it is stopped, before anything is
    cleared or sent. Then one issue at a time (#107 review): while this sign-in's request is
    out, a second submission -- another click, Enter, a double click -- stops too."""
    body = _normalised(_listener("issue-form", "submit"))
    assert body.startswith(f"{STOPPED} {SECRET_ON_SCREEN} {IN_FLIGHT_GUARD}"), body[:240]


def test_one_issue_request_is_out_at_a_time_and_every_settle_lets_go() -> None:
    """The mark is the sign-in's number, set just before the request leaves and dropped in a
    finally on the whole chain, so every way it settles lets go -- 201, 409, another refusal,
    an unreadable body, no answer, and an answer for an ended sign-in that returns early -- and
    only its own mark: a newer sign-in's issue may be out by then. A number rather than a flag,
    so moving the generation (logout, the next sign-in) frees issuing even from a request that
    never settles; nothing else writes it."""
    head = CODE[: CODE.index('api("')]
    state = head.split("var signedInGeneration = 0;", 1)
    assert len(state) == 2 and IN_FLIGHT in state[1].split("function ", 1)[0], (
        "the mark is not declared with the page's other sign-in state"
    )
    handler = _normalised(_handler(KEY_ISSUE))
    listener = _normalised(_listener("issue-form", "submit"))
    assert f'{IN_FLIGHT_SET} api("/console/keys", {{' in listener, "the mark is not set as the request leaves"
    # The last thing the listener does: the finally hangs on the outermost chain, after both of
    # its callbacks, so nothing the request does can settle past it.
    assert handler.endswith(f"{IN_FLIGHT_CLEARED} }});"), "the mark is not dropped however the request settles"
    assert listener.index(IN_FLIGHT_GUARD) < listener.index(IN_FLIGHT_SET)
    writes = re.findall(r"\bissuingGeneration\s*=(?!=)\s*([^;]*);", CODE)
    assert writes == ["null", "signedInGeneration", "null"], writes
    assert CODE.count(".finally(") == 1, "another request settles through a finally"


def test_the_locked_note_is_on_screen_exactly_while_issuing_is_disabled() -> None:
    """The note sits right after the button, and the button's own disabled state is the one
    switch that shows it, so it cannot say issuing is locked while it is not. The script names
    it only to describe the disabled button by it, never to show or hide it."""
    paragraph = re.search(r'<p><button id="issue-button"[^>]*>발급</button>(.*?)</p>', STATIC_MARKUP, re.S)
    assert paragraph, "#issue-button is not the first thing in its paragraph"
    note = re.fullmatch(
        r'\s*<span class="note issue-locked" id="issue-locked">([^<]*)</span>\s*', paragraph.group(1)
    )
    assert note, f"the locked note is not right after 발급: {paragraph.group(1)}"
    assert note.group(1) == LOCKED_NOTE
    assert ("display", "none") in _rules_for("#issue-button:not(:disabled) + .issue-locked")[0]
    script = CODE.split("<script>", 1)[1]
    assert re.findall(r"[^\s]*issue-locked[^\s]*", script) == ['"issue-locked");'], (
        "the script shows or hides the note itself"
    )
    disabled = dict(_rules_for("button:disabled")[0])
    assert disabled.get("opacity") == ".5", "a disabled button looks enabled"


# --- the 409, the placeholders and the usage note --------------------------------------------------


def test_every_placeholder_is_an_example_and_names_no_project() -> None:
    placeholders = dict(re.findall(r'<input id="([\w-]+)"[^>]*\bplaceholder="([^"]*)"', STATIC_MARKUP))
    assert sorted(placeholders) == ["label", "project"], placeholders
    for field, text in placeholders.items():
        assert text.startswith("예: "), f"#{field}'s placeholder reads like a value: {text}"
    assert "wmah" not in placeholders["project"] and "agent" not in placeholders["project"]


def _usage() -> str:
    match = re.search(r'<div class="usage">(.*?)\n        </div>\n', STATIC_MARKUP, re.S)
    assert match, "the usage note is gone from the markup"
    return match.group(1)


def test_the_usage_note_sits_in_the_issue_card_after_the_secret_panel() -> None:
    card = STATIC_MARKUP.split("<legend>새 API key 발급</legend>", 1)
    assert len(card) == 2, "the issue card is gone"
    card_body = card[1].split("</fieldset>", 1)[0]
    for marker in ('id="issue-button"', 'class="secret-panel"', 'class="usage"'):
        assert marker in card_body, f"{marker} is not in the issue card"
    order = [card_body.index(marker) for marker in ('id="issue-button"', 'class="secret-panel"', 'class="usage"')]
    assert order == sorted(order), "the usage note is not after the button and the secret panel"
    assert "hidden" not in re.search(r'<div class="usage"[^>]*>', STATIC_MARKUP).group(0)


def test_the_usage_note_says_where_and_how_without_the_secret() -> None:
    usage = _usage()
    assert re.search(r"<h2>이 key 쓰는 법</h2>", usage)
    assert '<code>OPENAI_BASE_URL=<span id="usage-env-base-url"></span></code>' in usage
    assert "<code>OPENAI_API_KEY=&lt;방금 받은 secret&gt;</code>" in usage
    assert '<code id="usage-base-url"></code>' in usage
    assert "streaming은 지원하지 않습니다." in usage
    assert "<code>ChatOpenAI(disable_streaming=True)</code>" in usage
    assert "href" not in usage and "lag_sk_" not in usage
    # The secret is written in one place, the panel's; nothing else ever reads it off the answer.
    assert CODE.count("body.secret") == 1


def test_the_base_url_is_this_pages_origin_written_as_text() -> None:
    """Read once when the script runs and written with textContent into the two places that
    show it, and nowhere else. window.origin: the page's one use of location is the logout's
    reload (test_console_page_behaviour.py holds that), and this is no navigation. An opaque
    origin serialises as "null" (#107 review), and the note then names what goes there."""
    assert CODE.count(BASE_URL) == 1
    start = CODE.index(BASE_URL)
    wrapper = CODE.index('(function () {\n  "use strict";') + 1
    enclosing = [begin for begin, body, end in _function_literals() if body <= start <= end]
    assert enclosing == [wrapper], "the base URL is read inside a handler, not on load"
    for target in BASE_URL_TARGETS:
        writes = re.findall(rf'\$\("{target}"\)[^;]*;', CODE)
        assert writes == [f'$("{target}"), baseUrl);'], writes
        assert CODE.count(f'text($("{target}"), baseUrl);') == 1
    assert len(re.findall(r"\bbaseUrl\b", CODE)) == 1 + len(BASE_URL_TARGETS)
    markup = re.sub(r"<!--.*?-->", "", CONSOLE_PAGE_HTML.split("</style>", 1)[1].split("<script>", 1)[0], flags=re.S)
    assert "/v1" not in markup, "the markup writes a base URL of its own"

