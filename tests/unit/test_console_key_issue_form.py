"""What the key-issue form tells someone whose requested scope is already taken.

The server knows exactly which key holds that scope. These assertions are about the handler
that receives that answer, not about the page as a whole: the key table renders every kid it
lists, so a page-wide search for a kid is satisfied whether or not the conflict message names
one.
"""

from __future__ import annotations

import re

from llm_auth_gateway.page import CONSOLE_PAGE_HTML

from tests.security.test_console_page_invariants import _branch_body, page_code


def _issue_handler() -> str:
    """The POST /console/keys handler, comments stripped.

    page_code() rather than the raw page: this handler is explained in prose that names the
    very things being asserted, and a comment is not behaviour. The list handler calls the
    same path without a body, which is what the trailing brace tells them apart by.
    """
    for part in page_code().split('api("')[1:]:
        if part.startswith('/console/keys", {'):
            return part
    raise AssertionError("nothing on the page posts to /console/keys any more")


def _conflict_branch() -> str:
    branch = _issue_handler().split("response.status === 409", 1)[1].split("return;", 1)[0]
    assert 'text($("issue-error")' in branch, "the 409 arm no longer writes to issue-error"
    return branch


def test_the_conflict_message_names_the_key_that_holds_the_scope() -> None:
    """The kid has to reach the sentence, not merely be computed.

    Asserting only that the read appears before the write is satisfied by a branch that reads
    the kid and throws it away -- verified: replacing the subject with a constant string left
    every test in this file green. So each link is bound to the next by name.
    """
    branch = _conflict_branch()

    read = re.search(r"var (\w+) = body\.detail && body\.detail\.kid;", branch)
    assert read, "the branch no longer reads the kid off the response"
    kid = read.group(1)

    named = re.search(rf'var (\w+) = {kid} \? "key " \+ {kid}\b', branch)
    assert named, f"{kid} is read but never becomes the name in the sentence"

    written = branch.split('text($("issue-error"),', 1)[1].split(");", 1)[0]
    assert named.group(1) in written, "the name is built but never reaches the message"


def test_the_conflict_message_still_says_something_when_the_body_names_no_key() -> None:
    # A body whose detail carries no kid must not produce "Key undefined is already active."
    assert "내 key 중 하나" in _conflict_branch()


def test_the_conflict_reads_the_refused_scope_from_the_response_not_the_input() -> None:
    """The project field stays editable while the request is in flight.

    Reading it when the 409 lands lets a keystroke during the wait choose the wrong arm
    outright: clear the field after clicking and the screen says the conflict has no project,
    when the slot that was actually refused is the one that was submitted.
    """
    branch = _conflict_branch()
    assert "body.detail.project" in branch
    assert '$("project").value' not in branch, "the message re-reads an input it must not trust"


def test_the_conflict_does_not_blame_a_project_name_that_was_never_named() -> None:
    # The empty project is a scope slot of its own, so this branch is reached by people who
    # left the field alone. Telling them to use a different project name names a field they
    # never touched.
    empty_project_arm = _conflict_branch().split(": subject +", 1)[1]
    assert "다른 project 이름" not in empty_project_arm
    assert "project 없이" in empty_project_arm


def test_the_conflict_names_the_list_rather_than_pointing_at_it() -> None:
    """#107. The list sits beside the issue form from 1280px and above it below that, so the old
    「아래 목록에서」 was wrong at every width. Both arms name the list by the name the table
    carries (its caption), and neither uses a direction word."""
    caption = re.search(r"<caption[^>]*>([^<]*)</caption>", CONSOLE_PAGE_HTML)
    assert caption and caption.group(1) == "내 API key 목록"
    branch = _conflict_branch()
    named, unnamed = branch.split(": subject +", 1)
    for arm in (named, unnamed):
        assert f"{caption.group(1)}에서 폐기하거나" in arm, arm
        for direction in ("아래", "위 ", "위에", "왼쪽", "오른쪽", "옆"):
            assert direction not in arm, f"the conflict sentence points {direction!r}"


def test_the_conflict_refreshes_the_list_its_message_points_at() -> None:
    # The conflicting key can come from another tab or an earlier session, so the row the
    # sentence tells the person to revoke is not necessarily on screen yet.
    assert "loadKeys()" in _conflict_branch()


def test_a_refusal_the_page_cannot_parse_still_says_the_issue_failed() -> None:
    """Two rejection paths, both silent before this.

    response.json() rejects on an HTML error page from an intermediary and api() rejects on a
    network failure. fetch() fulfils on 4xx and 5xx, so neither is covered by the status
    checks -- an unhandled one leaves issue-error empty and the click looks like nothing
    happened.

    Each rejection callback is read to its own closing brace (#83): since the sign-in guard
    opens each one, reading only up to the first closing brace would read the guard alone.
    """
    handler = _issue_handler()
    header = "}, function ()"
    bodies = [
        _branch_body(handler[match.start():], header)
        for match in re.finditer(re.escape(header), handler)
    ]
    reporting = [body for body in bodies if "key를 발급하지 못했습니다." in body]
    assert len(reporting) >= 2, (
        f"only {len(reporting)} rejection handler(s) report the failure; a rejection that "
        "writes nothing makes the Issue button a silent no-op"
    )
