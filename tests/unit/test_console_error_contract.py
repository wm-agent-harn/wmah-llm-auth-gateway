"""The console's error surface spans two files that never reference each other.

`routers/console.py` decides which status and which code a refusal carries; `page.py`
decides what the person reading the screen is told. Nothing links them, so a refusal added
on one side is explained by whatever branch the other side already had. These tests derive
both sides from the sources rather than restating them, so a new refusal has to be given a
decision instead of inheriting one.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from fastapi import status

import llm_auth_gateway.routers.console as console_router
from tests.security.test_console_page_invariants import page_code

ROUTER_SOURCE = Path(console_router.__file__).read_text(encoding="utf-8")
ERROR_HELPER = "_error_response"

# The page with comments stripped, not the raw HTML. Every branch here is explained in prose
# that names the very codes being matched, so scanning the source would count a comment as a
# branch -- and would count a comment about a retired code as a live one.
PAGE_CODE = page_code()
# Digits are legal in these identifiers (`oauth2_required`); a letters-only class would make
# such a code invisible to both directions of this gate.
CODE_BRANCH = re.compile(r'code === "([a-z0-9_]+)"')
STATUS_BRANCH = re.compile(r"response\.status === (\d{3})")


def _code_from_detail(node: ast.expr, constants: dict[str, str]) -> str:
    """The code carried by one detail argument.

    Every unreadable shape raises. A silent skip here would not weaken the gate, it would
    empty it: the assertions below only ever see what this function returns.
    """
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value == "error":
                if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                    raise AssertionError(
                        f"{ERROR_HELPER} at line {node.lineno} carries a computed error code; "
                        "this gate can only read literals"
                    )
                return value.value
        raise AssertionError(f"{ERROR_HELPER} detail at line {node.lineno} has no 'error' key")
    if isinstance(node, ast.Name):
        if node.id not in constants:
            raise AssertionError(
                f"{ERROR_HELPER} at line {node.lineno} passes {node.id}, which is not a "
                "module-level dict literal carrying an 'error' key"
            )
        return constants[node.id]
    raise AssertionError(
        f"{ERROR_HELPER} at line {node.lineno} passes a detail this gate cannot read"
    )


def _is_error_detail(node: ast.Dict) -> bool:
    """Whether a module-level dict is an error detail at all.

    The module holds dicts for other purposes, and treating every one of them as a refusal
    would abort collection with a message pointing at a line that raises nothing.
    """
    return any(isinstance(key, ast.Constant) and key.value == "error" for key in node.keys)


def _error_constants(tree: ast.Module) -> dict[str, str]:
    constants: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names, value = [node.target.id], node.value
        else:
            continue
        if not isinstance(value, ast.Dict) or not _is_error_detail(value):
            continue
        for name in names:
            constants[name] = _code_from_detail(value, {})
    return constants


def _emitted_refusals() -> tuple[dict[int, set[str]], int]:
    tree = ast.parse(ROUTER_SOURCE)
    # Collected first and separately: `_invalid_credentials` passes a module constant, and
    # one pass would try to resolve it before the constant is known.
    constants = _error_constants(tree)

    refusals: dict[int, set[str]] = {}
    call_sites = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != ERROR_HELPER:
            continue
        # The helper's own parameter names are as valid a call as the positional form, and a
        # tuple unpack would die on one with a bare ValueError -- no line, no guidance.
        keywords = {keyword.arg: keyword.value for keyword in node.keywords}
        http_status = node.args[0] if node.args else keywords.get("status_code")
        detail = node.args[1] if len(node.args) > 1 else keywords.get("detail")
        if http_status is None or detail is None:
            raise AssertionError(
                f"{ERROR_HELPER} at line {node.lineno} is called in a shape this gate cannot "
                "read: it needs a status and a detail, positionally or by the helper's own "
                "parameter names"
            )
        if (
            not isinstance(http_status, ast.Attribute)
            or not isinstance(http_status.value, ast.Name)
            or http_status.value.id != "status"
        ):
            raise AssertionError(
                f"{ERROR_HELPER} at line {node.lineno} does not name its status through "
                "fastapi's status module; this gate cannot resolve it"
            )
        refusals.setdefault(getattr(status, http_status.attr), set()).add(
            _code_from_detail(detail, constants)
        )
        call_sites += 1
    return refusals, call_sites


def _ui_handlers() -> list[tuple[str, str]]:
    """The page's fetch handlers, one slice each, keyed by the path they call.

    Scope is the point. A `code ===` branch in the password handler says nothing about how
    the key-issue handler explains the same status, so a page-wide set of branches would
    count one handler's care as another's.
    """
    slices = PAGE_CODE.split('api("')[1:]
    assert slices, "the page no longer calls api(), or page_code() stopped returning its body"
    return [(part.split('"', 1)[0], part) for part in slices]


EMITTED, CALL_SITES = _emitted_refusals()


def test_the_extractor_reads_every_call_site_in_the_router() -> None:
    """Counted a second way, because every assertion below inherits this one's blind spots.

    An AST walk that quietly matched fewer calls than the file contains would leave the gate
    green while knowing nothing about the refusals it missed, so the count is taken again
    over the raw text -- a method that cannot fail in the same way.
    """
    textual = len(re.findall(rf"(?<!def ){ERROR_HELPER}\(", ROUTER_SOURCE))

    assert textual > 0, "the router no longer raises through the helper this gate reads"
    assert CALL_SITES == textual, (
        f"the walk read {CALL_SITES} of {textual} call sites; the refusals it missed are "
        "unchecked by every assertion in this file"
    )


def test_every_status_a_handler_explains_carries_exactly_one_meaning() -> None:
    """A status a handler explains from the status alone must not be able to mean two things.

    `page.py` says "You already have an active key for that project" for any 409 the issue
    handler sees, and "The console is busy" for any 503 the password handler sees. Both are
    true only while those statuses carry a single code. A second code under either would be
    explained by the wrong sentence, and no other test would notice.

    The router's codes are read per status, not per route, so this can ask a handler to
    account for a refusal another route raises. That is the conservative direction on
    purpose: the resolution is to branch on the code, or to give the new refusal its own
    status -- both of which are decisions, which is what this gate exists to force.
    """
    for path, body in _ui_handlers():
        explained = set(CODE_BRANCH.findall(body))
        spoken_about = {int(found) for found in STATUS_BRANCH.findall(body)}
        for http_status in sorted(spoken_about & EMITTED.keys()):
            codes = EMITTED[http_status]
            if len(codes) == 1:
                continue
            unexplained = codes - explained
            assert not unexplained, (
                f"the handler for {path} branches on HTTP {http_status}, which now carries "
                f"{sorted(codes)}. {sorted(unexplained)} would be explained by the sentence "
                "written for the others. Either branch on the code in that handler, or give "
                "the new refusal its own status."
            )


def test_the_page_branches_on_no_code_the_router_cannot_send() -> None:
    """The opposite drift: a branch left behind after the server stopped sending its code.

    Nothing fails when that happens -- the branch is simply never taken, and the person sees
    the generic fallback for a case someone wrote a specific sentence for.
    """
    sendable: set[str] = set().union(*EMITTED.values())
    stranded = set(CODE_BRANCH.findall(PAGE_CODE)) - sendable
    assert not stranded, (
        f"page.py branches on {sorted(stranded)}, which routers/console.py never sends. "
        "Either the code was renamed on the server, or the branch outlived its refusal."
    )
