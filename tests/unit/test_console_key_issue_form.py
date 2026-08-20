"""What the key-issue form tells someone whose requested scope is already taken.

The server knows exactly which key holds that scope. These assertions are about the arm of
the handler that receives that answer, not about the page as a whole: the key table renders
every kid it lists, so a page-wide search for a kid is satisfied whether or not the conflict
message names one.
"""

from __future__ import annotations

from tests.security.test_console_page_invariants import page_code


def _conflict_branch() -> str:
    """The 409 arm of the issue handler, comments stripped.

    page_code() rather than the raw page: the branch is explained in prose that names the
    very things being asserted, and a comment is not behaviour.
    """
    handler = page_code().split('api("/console/keys", {', 1)[1]
    branch = handler.split("response.status === 409", 1)[1].split("return;", 1)[0]
    assert 'text($("issue-error")' in branch, "the 409 arm no longer writes to issue-error"
    return branch


def test_the_conflict_message_names_the_key_that_holds_the_scope() -> None:
    # The whole point of the issue: the kid reaches the browser and nothing on screen uses it.
    branch = _conflict_branch()
    assert "body.detail.kid" in branch
    named = branch.split("body.detail.kid", 1)[1]
    assert 'text($("issue-error")' in named, "the kid is read but never reaches the message"


def test_the_conflict_message_still_says_something_when_the_body_names_no_key() -> None:
    # A proxy error page, or a server that predates the kid, must not produce
    # "Key undefined is already active."
    assert "One of your keys" in _conflict_branch()


def test_the_conflict_does_not_blame_a_project_name_that_was_never_typed() -> None:
    """The empty project is a scope slot of its own, so this branch is reached by people who
    left the field alone. Telling them to use a different project name names a field they
    never touched."""
    branch = _conflict_branch()
    assert '$("project").value' in branch, "the message does not vary on what was submitted"

    empty_project_arm = branch.split(": subject +", 1)[1]
    assert "different project name" not in empty_project_arm
    assert "no project" in empty_project_arm


def test_the_conflict_refreshes_the_list_its_message_points_at() -> None:
    # The conflicting key can come from another tab or an earlier session, so the row the
    # sentence tells the person to revoke is not necessarily on screen yet.
    assert "loadKeys()" in _conflict_branch()
