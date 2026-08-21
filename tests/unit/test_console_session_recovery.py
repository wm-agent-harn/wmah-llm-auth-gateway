"""What each console path does when the session behind it has already stopped resolving.

Every signed-in route answers 401 `{"error": "unauthenticated"}` once that happens, and it is
an ordinary event rather than a corner case: changing the password re-mints `auth_epoch`,
which signs out every session including the ones open in other tabs. Before #49 only the
password form recognised it. The key list dropped the refusal and left its rows on screen;
issue and revoke reported it as their own failure, naming a cause the person cannot act on
and leaving them where every later request is refused the same way.

These read the delivered page, so what they hold is the branch that produced the measured
behaviour rather than the behaviour itself -- there is no browser in this suite. Each one was
checked against a mutation that removes exactly the handling it covers, and the assertions
are scoped to one handler for the same reason `test_console_error_contract` scopes its own:
care taken in the password form says nothing about what the key paths do with the same
status.

The server half of this contract -- that a retired session really does answer 401 with this
code on all three key routes -- is held in `tests/integration/test_console_keys.py`, because
a page branching on a code nothing sends is a branch that is never taken and never fails.
"""

from __future__ import annotations

import re

# _branch_body matches braces rather than searching a whole function, which is what keeps an
# assertion about one arm from being satisfied by another. Re-implementing it here would put
# two brace matchers in the suite to drift apart.
from tests.security.test_console_page_invariants import _branch_body, page_code


SESSION_ENDED = "Your session is no longer valid. Sign in again."

# The three signed-in fetch calls, by the literal each one opens with.
KEY_LIST = '/console/keys")'
KEY_ISSUE = '/console/keys", {'
KEY_REVOKE = '/console/keys/"'
PASSWORD = '/console/password"'


def _handler(opens_with: str) -> str:
    """One fetch handler: from its `api("` call to the end of the function that made it.

    Both bounds matter. Splitting on `api("` alone runs each slice into whatever follows the
    request it made -- the key-list slice would swallow revoke's confirm dialog and its
    failure message -- so an assertion about one path could be met by the next path's code.
    """
    for part in page_code().split('api("')[1:]:
        if part.startswith(opens_with):
            return re.split(r"\n  (?:function |\$\()", part, maxsplit=1)[0]
    raise AssertionError(f'nothing on the page calls api("{opens_with}')


def _shared_check() -> str:
    body = page_code().split("function handledSessionEnd(response, code) {", 1)
    assert len(body) == 2, "the shared session-end check is gone"
    return body[1].split("\n  }", 1)[0]


def test_one_situation_gets_one_sentence() -> None:
    """Four paths can discover the session is gone; they must not word it four ways.

    A person who meets this twice in two places should not have to work out whether they
    were told the same thing, so the sentence exists once and is named, never retyped.
    """
    code = page_code()

    assert f'var SESSION_ENDED_MESSAGE = "{SESSION_ENDED}";' in code, (
        "the session-ended sentence is not the shared constant the paths name"
    )
    assert code.count(f'"{SESSION_ENDED}"') == 1, (
        "the sentence appears more than once as a literal, so the paths that use it can be "
        "edited apart"
    )


def test_the_shared_check_reads_both_halves_of_the_refusal() -> None:
    """The status is not enough, and this is the one place that can still get it wrong.

    401 means two different things on this API -- a wrong password and a session that no
    longer resolves -- so signing someone out on the status alone would throw out a person
    who merely mistyped their current password. The key routes have only ever raised the
    second, which is exactly why the check has to keep reading the code: the day a second
    401 is added under them, nothing else would notice.

    `test_console_error_contract` cannot hold this. It reads `code ===` branches per handler
    slice, and this branch deliberately lives in a shared helper so all three paths converge
    on one handling -- which puts it outside every slice that gate inspects.
    """
    check = _shared_check()

    assert "response.status === 401" in check, "the check no longer looks at the status"
    assert 'code === "unauthenticated"' in check, (
        "the check no longer reads the code, so any 401 signs the person out -- including a "
        "wrong current password on the form next to it"
    )
    assert "returnToSignIn(SESSION_ENDED_MESSAGE)" in check
    assert "return true;" in check, (
        "callers decide whether to write their own failure message from what this returns"
    )


def test_the_teardown_moves_focus_out_of_the_view_it_removes() -> None:
    """SC 2.4.3 Focus Order (A). Whatever had focus is inside what this tears down.

    Three of the four paths that reach `returnToSignIn` arrive from a control the person just
    activated -- Revoke, Issue, the password submit -- and it hides `#app` and empties the key
    rows out from under it. Focus then collapses to `<body>`: a keyboard user restarts from
    the top of the document and a screen reader loses its position, neither of them told why.

    `#page-status` is the destination because it sits outside `#app` (so hiding the view does
    not take it away), carries `tabindex="-1"`, and is where the sentence explaining the
    sign-out has just been written. The revoke success path already does the same thing after
    its own re-render, for the same reason.
    """
    teardown = page_code().split("function returnToSignIn(message) {", 1)
    assert len(teardown) == 2, "the sign-in teardown is gone"
    body = teardown[1].split("\n  }", 1)[0]

    assert '$("page-status").focus();' in body, (
        "the teardown removes the focused element without moving focus anywhere"
    )
    assert body.index('text($("page-status"), message)') < body.index('$("page-status").focus()'), (
        "focus lands on the status region before the sentence does, so what gets focused is "
        "an empty element"
    )


def test_a_refused_key_list_is_inspected_rather_than_dropped() -> None:
    """The list had no failure path at all: `if (!response.ok) { return; }`.

    Of the four paths this was the worst, because it produced no visible change whatsoever.
    The table kept rendering rows the server would no longer serve, and nothing on screen
    looked wrong -- so the next click was refused for a reason that was never shown.
    """
    handler = _handler(KEY_LIST)

    assert "errorCode(response)" in handler, (
        "the refusal's code is never read, so the shared check can only ever see null"
    )
    assert "handledSessionEnd(response, code)" in handler, (
        "the key list no longer asks whether the refusal was the session ending"
    )


def test_a_revoke_refused_by_a_dead_session_does_not_blame_the_revoke() -> None:
    """"Could not revoke key <kid>." is a lie about which thing failed.

    It also lands in a live region, so it is read aloud -- and it names an irreversible
    action the person is now likely to retry, on a screen that will refuse it again.

    The fallback has to be the else. Writing it unconditionally puts "could not revoke" into
    the very status line `returnToSignIn` has just used to explain the sign-out.
    """
    refusal = _branch_body(_handler(KEY_REVOKE), "if (!response.ok)")

    assert "handledSessionEnd(response, code)" in refusal, (
        "revoke no longer tells a dead session apart from a refused revoke"
    )
    assert re.search(
        r"if \(!handledSessionEnd\(response, code\)\) \{\s*"
        r'text\(\$\("page-status"\), "Could not revoke key "',
        refusal,
    ), "the failure message is not guarded by the session check"


def test_an_issue_refused_by_a_dead_session_does_not_blame_the_issue() -> None:
    """Same lie, and the check has to come first or it is unreachable.

    This handler has already parsed the body -- it needs it for the 409 -- so the code is
    read from what it holds. A second pass over the response would reject, because a body
    answers once, and every refusal here would look unparseable.
    """
    handler = _handler(KEY_ISSUE)

    assert "handledSessionEnd(response, detailCode(body))" in handler, (
        "issue no longer tells a dead session apart from a refused issue"
    )
    assert handler.index("handledSessionEnd(") < handler.index('"Could not issue a key."'), (
        "the generic message is written first, so the session check is never reached"
    )


def test_a_wrong_current_password_still_keeps_the_person_on_the_form() -> None:
    """The other meaning of 401, which this change is one line away from breaking.

    Mistyping the current password has to leave the form standing with the fields the person
    is about to correct. Sending them to sign-in instead would discard what they typed and
    tell them their session ended, which is not what happened.
    """
    branch = _branch_body(_handler(PASSWORD), 'if (code === "invalid_credentials")')

    assert "Current password is not correct." in branch
    assert "returnToSignIn" not in branch, (
        "a wrong current password now signs the person out of a session that is still valid"
    )
