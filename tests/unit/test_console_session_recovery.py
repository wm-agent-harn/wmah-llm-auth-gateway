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


SESSION_ENDED = "session이 더 이상 유효하지 않습니다. 다시 로그인하세요."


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


def _all_handlers() -> list[tuple[str, str]]:
    """Every fetch handler on the page, sliced the same way as `_handler`."""
    parts = page_code().split('api("')[1:]
    assert parts, "the page no longer calls api()"
    return [
        (part.split('"', 1)[0], re.split(r"\n  (?:function |\$\()", part, maxsplit=1)[0])
        for part in parts
    ]


def _shared_check() -> str:
    body = page_code().split("function handledSessionEnd(response, code, generation) {", 1)
    assert len(body) == 2, "the shared session-end check is gone"
    return body[1].split("\n  }", 1)[0]


# The narrow substitute that used to sit here -- an AST read of the three key routes'
# own bodies, asserting none of them raises its own 401 -- is gone. It existed because
# `test_console_error_contract` read the router per status rather than per route, and #52
# moved that resolution into the gate itself: a key route raising a code the password form
# already explains now fails there, and so does a 401 introduced through a helper these
# routes call, which this one never could see.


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


def test_a_refusal_from_a_replaced_sign_in_is_not_acted_on() -> None:
    """A response can outlive the session it was made under, and then it lies.

    Two requests are outstanding when the session dies. The first refusal signs the person
    out. They sign in again from the form already on screen -- `#username` is deliberately
    left filled, so that is one click and a password. The second refusal, minted under the
    session that is now gone, then arrives: view state alone says "signed in", so without
    this it tears down a view whose cookie is perfectly good and announces that the session
    is invalid. A reload would silently put everything back, which is what makes the sentence
    false rather than merely early.

    Before this change the password form was the only caller and it made one request at a
    time. Three concurrent-capable callers are what this change added, so the guard is part
    of it.
    """
    check = _shared_check()
    assert "generation !== signedInGeneration" in check, (
        "the check cannot tell which sign-in the refusal belongs to"
    )
    assert check.index("generation !== signedInGeneration") < check.index("response.status === 401"), (
        "the session-end branch is reached before the refusal is placed, so a stale 401 still "
        "tears the current view down"
    )

    code = page_code()
    assert re.search(r"function showApp\(session\) \{\s*signedInGeneration \+= 1;", code), (
        "signing in does not start a new generation, so nothing is ever stale"
    )
    # Captured before the request goes out, not read when it comes back -- reading it in the
    # callback would always find the current value and compare equal to itself.
    for opens_with in (KEY_LIST, KEY_ISSUE, KEY_REVOKE):
        handler = _handler(opens_with)
        assert "generation)" in handler, f"the handler at {opens_with} passes no generation"
    for capture in (
        r"function loadKeys\(\) \{\s*var generation = signedInGeneration;",
        r"var generation = signedInGeneration;\s*api\(\"/console/keys/\"",
        r"var generation = signedInGeneration;\s*api\(\"/console/keys\", \{",
        r"var generation = signedInGeneration;\s*api\(\"/console/password\", \{",
    ):
        assert re.search(capture, code), f"no generation captured before the request: {capture}"


def test_every_path_that_can_tear_the_view_down_is_placed_in_a_sign_in() -> None:
    """Four paths call `returnToSignIn`, so four have to know which sign-in they belong to.

    Guarding three of them is the shape of coverage without the fact of it: the password form
    tears the view down on two of its arms, and a slow answer from a session that has since
    been replaced would take a valid view apart just as surely as a slow refusal from a key
    route. Its 204 arm is the worse half -- it would tell someone to sign in with a password
    that was set under a session that no longer exists.
    """
    handler = _handler(PASSWORD)
    guard = "if (generation !== signedInGeneration) { return; }"

    assert guard in handler, "the password form acts on answers from a replaced sign-in"
    assert handler.index(guard) < handler.index("response.status === 204"), (
        "the guard sits after an arm that already tore the view down"
    )
    # Derived from the page rather than counted by hand, so a fifth path added later has to
    # answer this too instead of inheriting a number someone wrote down once.
    for opens_with, body in _all_handlers():
        if "returnToSignIn(" not in body and "handledSessionEnd(" not in body:
            continue
        assert "generation" in body, (
            f'the handler for api("{opens_with} can tear the view down without knowing which '
            "sign-in its request belongs to"
        )


def test_a_list_from_a_replaced_sign_in_is_not_rendered() -> None:
    """The same staleness on the success side, where the rows belong to someone else.

    An explicit sign-out reloads the page, so this is only reachable through a teardown: the
    session dies, someone signs in on the same browser, and a list request from before then
    answers 200 with the previous person's kids, projects and labels.
    """
    handler = _handler(KEY_LIST)
    guard = "if (generation !== signedInGeneration) { return; }"
    assert guard in handler, "a key list from an older sign-in is still rendered"
    assert handler.index(guard) < handler.index("body.keys.forEach"), (
        "the rows are built before the check, so they are already on screen"
    )


GUARD = "if (generation !== signedInGeneration) { return; }"


def test_an_issue_answer_from_an_ended_sign_in_writes_nothing() -> None:
    """The success side for issue (#81), and its 409 arm.

    `handledSessionEnd` places only refusals in a sign-in. The 409 arm ran before it and the
    success arm after it, so an answer landing once its sign-in had ended -- logout bumps the
    generation, and a reload is still on its way -- wrote the conflict sentence, or put the
    one-time secret into the page. The guard is the callback's first statement: before the
    dialog yields, before either arm.
    """
    handler = _handler(KEY_ISSUE)
    callback = "return response.json().then(function (body) {"
    assert callback in handler, "the issue answer is no longer read in one callback"
    body = handler.split(callback, 1)[1]
    assert body.lstrip().startswith(GUARD), (
        "something runs before the issue answer is placed in a sign-in"
    )
    for later in (
        'yieldRevokeDialog($("issue-button"));',
        "response.status === 409",
        'text($("secret-value"), body.secret)',
    ):
        assert later in body, f"{later} is gone from the issue answer"
        assert body.index(GUARD) < body.index(later)


def test_a_revoke_that_lands_after_its_sign_in_ended_says_nothing() -> None:
    """The success side for revoke (#81): no sentence, no list refresh, no focus moved.

    The refusal arm is placed by `handledSessionEnd`. The success arm had no check at all, so
    a revoke confirmed before a logout announced itself, refreshed a list and pulled focus in
    a page about to reload -- or in a view signed in since by someone else.
    """
    handler = _handler(KEY_REVOKE)
    refusal = "if (!response.ok)"
    assert refusal in handler
    after = handler.split(_branch_body(handler, refusal), 1)[1]
    assert after.startswith("}"), "the refusal arm does not end where it was cut"
    after = after[1:].lstrip()
    assert after.startswith(GUARD), "the success arm writes before it is placed in a sign-in"
    steps = (GUARD, 'announce("key를 폐기했습니다: "', "loadKeys();", '$("page-status").focus();')
    for step in steps:
        assert step in after, f"{step} is gone from the revoke success arm"
    assert [after.index(step) for step in steps] == sorted(after.index(step) for step in steps)


REJECTION = "}, function ()"


def _rejections(handler: str) -> list[str]:
    """Every `}, function () { ... }` rejection callback in a handler, each read to its own
    closing brace."""
    return [
        _branch_body(handler[match.start():], REJECTION)
        for match in re.finditer(re.escape(REJECTION), handler)
    ]


def test_a_rejection_from_an_ended_sign_in_writes_nothing() -> None:
    """The rejection side for issue and revoke (#83).

    A request that never got an answer (a network failure), or an issue answer whose body
    would not parse, settles through a rejection callback -- and those wrote their failure
    sentence for whichever sign-in was current when they settled. After a logout, or a
    teardown and a new sign-in, that told the next sign-in an issue or a revoke of its own had
    failed, and closed a dialog it had opened. Each rejection now opens with the same guard
    as the answers, before the dialog yields and before anything is written. Revoke has one:
    its unparseable body resolves to a null code and is placed by handledSessionEnd.
    """
    expected = {
        KEY_ISSUE: ('text($("issue-error"), "key를 발급하지 못했습니다.");', 2),
        KEY_REVOKE: ('announce("key 폐기에 실패했습니다: "', 1),
    }
    for opens_with, (failure, count) in expected.items():
        rejections = _rejections(_handler(opens_with))
        assert len(rejections) == count, (
            f"the handler at {opens_with} has {len(rejections)} rejection callbacks, not {count}"
        )
        for body in rejections:
            assert failure in body, f"a rejection at {opens_with} no longer reports the failure"
            assert body.strip().startswith(GUARD), (
                f"a rejection at {opens_with} acts before it is placed in a sign-in:\n"
                + body.strip()[:200]
            )


def test_a_sign_out_does_not_erase_what_a_finished_action_already_reported() -> None:
    """The status line can hold the only record of something that cannot be undone.

    `revoke()` writes "Key <kid> revoked." into #page-status and then calls `loadKeys()` --
    and that refresh is precisely where a session that ended gets discovered, because a
    password change in any tab retires every session. Overwriting the line there would leave
    the person told their session is over and never told whether the revoke they confirmed
    took effect, for an action that cannot be repeated to find out.

    The same writer covers the second-arrival guard, where the loss runs the other way: a
    successful password change explains that the *new* password is the one to use, and a
    slower 401 landing afterwards must not replace that with the generic sentence.
    """
    parts = page_code().split("function announce(message) {", 1)
    assert len(parts) == 2, "the status line no longer goes through one writer"
    writer = parts[1].split("\n  }", 1)[0]

    read = re.search(r"var (\w+) = \$\(\"page-status\"\)\.textContent;", writer)
    assert read, "the writer never reads the sentence already standing, so it can only overwrite"
    standing = read.group(1)
    # Adding is only right for a *different* sentence. Concurrent refusals carry the same one,
    # and a live region reading it twice to someone already typing their password is the very
    # thing one shared sentence exists to prevent.
    assert re.search(rf"{standing}\.indexOf\(message\) !== -1", writer), (
        "the writer repeats a sentence that is already standing"
    )
    assert re.search(rf"{standing} \? {standing} \+ \" \" \+ message : message", writer), (
        f"{standing} is read but never carried into what gets written"
    )

    teardown = _teardown_body()
    assert 'text($("page-status")' not in teardown, (
        "the teardown writes the status line directly, going around the writer that keeps it"
    )
    assert "announce(message);" in teardown

    # The loss runs both ways: a revoke that finishes *after* some other request has already
    # signed the person out would replace the sentence explaining that with one about a key
    # they can no longer see. (That the message appears there at all is the wider stale-
    # response problem, which this change does not solve -- only the erasure is closed here.)
    revoke = _handler(KEY_REVOKE)
    assert 'text($("page-status")' not in revoke, (
        "revoke writes the status line directly, so whichever request answers last wins and "
        "the other explanation is gone"
    )


def _teardown_body() -> str:
    parts = page_code().split("function returnToSignIn(message) {", 1)
    assert len(parts) == 2, "the sign-in teardown is gone"
    return parts[1].split("\n  }", 1)[0]


def test_a_second_refusal_does_not_tear_the_sign_in_form_down_again() -> None:
    """Two paths can be in flight at once, and both can come back 401.

    Nothing on this page disables a control while its request is outstanding, and nothing
    cancels a request once the view is gone: click Issue, then confirm a Revoke before the
    first answer lands, and two refusals arrive at a screen that is already back at sign-in.
    A second full teardown blanks `#password` -- which the person may already have started
    retyping -- and drags focus back out of it.

    Before #49 this could not happen: the password form was the only caller and it made one
    request at a time. Three concurrent-capable callers are what this change added, so the
    guard belongs with it.
    """
    body = _teardown_body()
    guard = _branch_body(body, 'if (!$("login-panel").classList.contains("hidden"))')

    assert "return;" in guard, "the second arrival still runs the whole teardown"
    assert "announce(message);" in guard, (
        "the second arrival is dropped entirely, so the newer explanation never appears"
    )
    assert body.index('classList.contains("hidden")') < body.index('$(id).value = ""'), (
        "the guard runs after the fields have already been blanked"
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
    body = _teardown_body()
    # The guard added for concurrent refusals writes the same sentence, higher up. Searching
    # the whole function finds *that* write, and the ordering below then holds no matter what
    # the teardown itself does -- verified vacuous: moving the focus call above the sentence
    # and deleting the trailing one left every test in this file green. So the guard's arm is
    # excised before anything is measured.
    guard_header = 'if (!$("login-panel").classList.contains("hidden"))'
    teardown = body.replace(_branch_body(body, guard_header), "", 1) if guard_header in body else body

    assert '$("page-status").focus();' in teardown, (
        "the teardown removes the focused element without moving focus anywhere"
    )
    assert teardown.index("announce(message)") < teardown.index('$("page-status").focus()'), (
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
    assert "handledSessionEnd(response, code, generation)" in handler, (
        "the key list no longer asks whether the refusal was the session ending"
    )


def test_a_key_list_refused_for_any_other_reason_is_still_reported() -> None:
    """The half #50 left open: the list said nothing unless the session had ended.

    Issue and revoke both carry a generic fallback; the list had none, so a Redis failover
    answering 503 left the previous snapshot standing under live Revoke buttons with an
    empty status line. Nothing on screen was wrong-looking, and nothing said how old the
    rows were.

    The sentence goes through `announce`, and that is the constraint rather than a
    preference. Revoke announces "Key <kid> revoked." and *then* calls this refresh, so a
    message written straight into #page-status would overwrite the only record of an
    irreversible action with the news that a refresh failed.
    """
    handler = _handler(KEY_LIST)
    refresh_failed = r'announce\("key 목록을 새로 고치지 못했습니다\.'

    assert re.search(
        r"if \(handledSessionEnd\(response, code, generation\)\) \{ return null; \}\s*"
        + refresh_failed,
        handler,
    ), (
        "the list either says nothing when the refusal is not a session ending, or says it "
        "without letting the session check answer first -- which would report a refresh "
        "failure to someone the sign-in form has already been put back up for"
    )

    assert not re.search(r'text\(\$\("page-status"\), "key 목록을 새로 고치지', handler), (
        "the refresh failure is written over the status line instead of added to it, so a "
        "revoke that succeeded and then failed to refresh loses its own confirmation"
    )


def test_a_revoke_refused_by_a_dead_session_does_not_blame_the_revoke() -> None:
    """"Could not revoke key <kid>." is a lie about which thing failed.

    It also lands in a live region, so it is read aloud -- and it names an irreversible
    action the person is now likely to retry, on a screen that will refuse it again.

    The fallback has to be the else. Writing it unconditionally puts "could not revoke" into
    the very status line `returnToSignIn` has just used to explain the sign-out.
    """
    refusal = _branch_body(_handler(KEY_REVOKE), "if (!response.ok)")

    assert "handledSessionEnd(response, code, generation)" in refusal, (
        "revoke no longer tells a dead session apart from a refused revoke"
    )
    assert re.search(
        r"if \(!handledSessionEnd\(response, code, generation\)\) \{\s*"
        r'announce\("key 폐기에 실패했습니다: "',
        refusal,
    ), "the failure message is not guarded by the session check"


def test_an_issue_refused_by_a_dead_session_does_not_blame_the_issue() -> None:
    """Same lie, and the check has to come first or it is unreachable.

    This handler has already parsed the body -- it needs it for the 409 -- so the code is
    read from what it holds. A second pass over the response would reject, because a body
    answers once, and every refusal here would look unparseable.
    """
    handler = _handler(KEY_ISSUE)

    assert "handledSessionEnd(response, detailCode(body), generation)" in handler, (
        "issue no longer tells a dead session apart from a refused issue"
    )
    assert handler.index("handledSessionEnd(") < handler.index('"key를 발급하지 못했습니다."'), (
        "the generic message is written first, so the session check is never reached"
    )


def test_a_wrong_current_password_still_keeps_the_person_on_the_form() -> None:
    """The other meaning of 401, which this change is one line away from breaking.

    Mistyping the current password has to leave the form standing with the fields the person
    is about to correct. Sending them to sign-in instead would discard what they typed and
    tell them their session ended, which is not what happened.
    """
    branch = _branch_body(_handler(PASSWORD), 'if (code === "invalid_credentials")')

    assert "현재 비밀번호가 맞지 않습니다." in branch
    assert "returnToSignIn" not in branch, (
        "a wrong current password now signs the person out of a session that is still valid"
    )
