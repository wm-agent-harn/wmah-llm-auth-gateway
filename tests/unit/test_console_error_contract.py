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
from llm_auth_gateway.page import CONSOLE_PAGE_HTML

ROUTER_SOURCE = Path(console_router.__file__).read_text(encoding="utf-8")
ERROR_HELPER = "_error_response"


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
                "module-level dict literal this gate can resolve"
            )
        return constants[node.id]
    raise AssertionError(
        f"{ERROR_HELPER} at line {node.lineno} passes a detail this gate cannot read"
    )


def _emitted_refusals() -> tuple[dict[int, set[str]], int]:
    tree = ast.parse(ROUTER_SOURCE)

    # Collected first and separately: `_invalid_credentials` passes a module constant, and
    # walking in one pass would resolve it before the constant is known.
    constants: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Dict):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                constants[target.id] = _code_from_detail(node.value, {})

    refusals: dict[int, set[str]] = {}
    call_sites = 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Name) or node.func.id != ERROR_HELPER:
            continue
        http_status, detail = node.args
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


EMITTED, CALL_SITES = _emitted_refusals()
UI_CODE_BRANCHES = set(re.findall(r'code === "([a-z_]+)"', CONSOLE_PAGE_HTML))
UI_STATUS_BRANCHES = {int(found) for found in re.findall(r"response\.status === (\d{3})", CONSOLE_PAGE_HTML)}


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


def test_every_status_the_page_speaks_about_carries_exactly_one_meaning() -> None:
    """A status the page explains from the status alone must not be able to mean two things.

    `page.py` says "You already have an active key for that project" for any 409 on key
    issue, and "The console is busy" for any 503. Both are true only while those statuses
    carry a single code. A second code under either would be explained by the wrong
    sentence, and no existing test would notice.
    """
    for http_status in sorted(UI_STATUS_BRANCHES & EMITTED.keys()):
        codes = EMITTED[http_status]
        if len(codes) == 1:
            continue
        unexplained = codes - UI_CODE_BRANCHES
        assert not unexplained, (
            f"HTTP {http_status} now carries {sorted(codes)}, and the page branches on the "
            f"status alone. {sorted(unexplained)} would be explained by the sentence written "
            "for the other one. Either branch on the code in page.py, or give the new "
            "refusal its own status."
        )


def test_the_page_branches_on_no_code_the_router_cannot_send() -> None:
    """The opposite drift: a branch left behind after the server stopped sending its code.

    Nothing fails when that happens -- the branch is simply never taken, and the person sees
    the generic fallback for a case someone wrote a specific sentence for.
    """
    sendable: set[str] = set().union(*EMITTED.values())
    stranded = UI_CODE_BRANCHES - sendable
    assert not stranded, (
        f"page.py branches on {sorted(stranded)}, which routers/console.py never sends. "
        "Either the code was renamed on the server, or the branch outlived its refusal."
    )
