"""The console's error surface spans two files that never reference each other.

`routers/console.py` decides which status and which code a refusal carries; `page.py`
decides what the person reading the screen is told. Nothing links them, so a refusal added
on one side is explained by whatever branch the other side already had. These tests derive
both sides from the sources rather than restating them, so a new refusal has to be given a
decision instead of inheriting one.

Both sides are read per route. A refusal is attributed to the routes that can raise it --
through the route function, the helpers it calls, and the dependencies in its signature --
and an explanation is attributed to the handler that calls that path, including the branches
it inherits from shared page helpers. Reading either side whole makes the gate answer a
question nobody asked: a code only `/console/login` raises was being weighed against a
handler that calls `/console/keys`, while a key route raising a code the password form
already explains was weighed against nothing at all.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from fastapi import status

import llm_auth_gateway.routers.console as console_router
from tests.security.test_console_page_invariants import _branch_body, page_code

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


def _refusal_calls(node: ast.AST) -> list[ast.Call]:
    return [
        child
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        and isinstance(child.func, ast.Name)
        and child.func.id == ERROR_HELPER
    ]


def _read_refusal(node: ast.Call, constants: dict[str, str]) -> tuple[int, str]:
    """The status and code one call site carries. Every unreadable shape raises."""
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
    return getattr(status, http_status.attr), _code_from_detail(detail, constants)


def _emitted_refusals() -> tuple[dict[int, set[str]], int]:
    tree = ast.parse(ROUTER_SOURCE)
    # Collected first and separately: `_invalid_credentials` passes a module constant, and
    # one pass would try to resolve it before the constant is known.
    constants = _error_constants(tree)

    refusals: dict[int, set[str]] = {}
    call_sites = 0
    for call in _refusal_calls(tree):
        http_status, code = _read_refusal(call, constants)
        refusals.setdefault(http_status, set()).add(code)
        call_sites += 1
    return refusals, call_sites


ROUTER_TREE = ast.parse(ROUTER_SOURCE)
CONSTANTS = _error_constants(ROUTER_TREE)
FUNCTIONS: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {
    node.name: node
    for node in ROUTER_TREE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}


def _hands_control_to(node: ast.AST) -> set[str]:
    """Everything a function can refuse through, other than its own body.

    `Depends(require_console_session)` raises on the caller's behalf as surely as a helper
    the body calls, and for three of these routes it is the only refusal they have. The walk
    covers the signature as well as the body, which is where those dependencies are declared.
    """
    handed: set[str] = set()
    for child in ast.walk(node):
        if not isinstance(child, ast.Call) or not isinstance(child.func, ast.Name):
            continue
        if child.func.id == "Depends":
            for argument in child.args:
                if isinstance(argument, ast.Name):
                    handed.add(argument.id)
        else:
            handed.add(child.func.id)
    return handed


def _refusals_reachable_from(name: str, seen: frozenset[str]) -> dict[int, set[str]]:
    """Every refusal one route can answer with, through whatever it calls.

    Reading only a function's own body is what let the substitute check in
    `test_console_session_recovery` say so about itself: a 401 introduced through a new
    helper would have slipped past it.
    """
    if name in seen or name not in FUNCTIONS:
        return {}
    node = FUNCTIONS[name]
    reachable: dict[int, set[str]] = {}
    for call in _refusal_calls(node):
        http_status, code = _read_refusal(call, CONSTANTS)
        reachable.setdefault(http_status, set()).add(code)
    for callee in _hands_control_to(node):
        for http_status, codes in _refusals_reachable_from(callee, seen | {name}).items():
            reachable.setdefault(http_status, set()).update(codes)
    return reachable


def _router_level_dependencies() -> set[str]:
    """The dependencies the router declares once for every route it carries.

    These are not in any route function's signature, so following signatures alone loses
    them entirely -- and a refusal raised for every console route is the last one that
    should go unattributed. #33 declares the Origin check here rather than per route, so a
    route added later inherits it.
    """
    names: set[str] = set()
    for dependency in console_router.router.dependencies:
        function = getattr(dependency, "dependency", None)
        name = getattr(function, "__name__", None)
        assert name in FUNCTIONS, (
            f"the console router declares a dependency ({name!r}) that is not a "
            "module-level function of routers/console.py; this gate reads that source and "
            "cannot follow it, and it applies to every route"
        )
        names.add(name)
    return names


def _emitted_by_path() -> dict[str, dict[int, set[str]]]:
    """Refusals keyed by the literal path prefix a caller writes to reach them.

    A path template is cut at its first parameter so the key is what `page.py` can be seen
    to build: revoke opens `api("/console/keys/" + kid + ...)`, and the route it reaches is
    `/console/keys/{kid}/revoke`. Methods are folded together deliberately -- the page's
    slices are keyed by the literal each `api(` call opens with, which does not carry one.
    """
    by_path: dict[str, dict[int, set[str]]] = {}
    for route in console_router.router.routes:
        endpoint = getattr(route, "endpoint", None)
        name = getattr(endpoint, "__name__", None)
        assert name in FUNCTIONS, (
            f"{route.path} is served by {name!r}, which is not a module-level function of "
            "routers/console.py; this gate reads the router's source and cannot follow it"
        )
        literal = route.path.split("{", 1)[0]
        by_path.setdefault(literal, {})
        for source in {name} | ROUTER_DEPENDENCIES:
            for http_status, codes in _refusals_reachable_from(source, frozenset()).items():
                by_path[literal].setdefault(http_status, set()).update(codes)
    return by_path


def _closed_body(head: str, declaration: str) -> str | None:
    """The braces of one declaration, or None when they do not close inside `head`.

    Not closing is the signal that separates the two kinds of function up here. `loadKeys`
    is declared above the first `api(` call but is cut open by it -- the slice for
    `/console/keys` starts inside its body -- so it is a handler this gate already reads,
    not a helper to be attributed to others.
    """
    start = head.index("{", head.index(declaration) + len(declaration)) + 1
    depth, index = 1, start
    while depth:
        if index >= len(head):
            return None
        if head[index] == "{":
            depth += 1
        elif head[index] == "}":
            depth -= 1
        index += 1
    return head[start:index - 1]


def _page_helpers() -> dict[str, str]:
    """The page's shared functions, by name, bodies included.

    These are declared above the first `api(` call, so no handler slice contains them. #50
    moved the session-ended branch into one of them and every key handler lost it from this
    gate's view at once: the three of them then held no `response.status ===` branch at all,
    and a status they do explain -- through the helper -- looked unexplained.
    """
    head = PAGE_CODE.split('api("')[0]
    helpers: dict[str, str] = {}
    for name in re.findall(r"function ([A-Za-z_$][\w$]*)\s*\(", head):
        body = _closed_body(head, f"function {name}")
        if body is not None:
            helpers[name] = body
    assert "handledSessionEnd" in helpers, (
        "the shared session check is no longer a closed declaration above the first api( "
        "call; this gate reads the helpers out of that head and would attribute none of "
        "its branches to the handlers that reach them"
    )
    return helpers


PAGE_HELPERS = _page_helpers()


def _with_helpers_it_calls(body: str) -> str:
    """One handler's code plus the shared helpers it reaches, transitively.

    A branch explains a refusal for the handler that can arrive at it, and calling a helper
    is how these handlers arrive at one. Attributing every helper to every handler instead
    would put the whole page back in one bucket, which is the thing this gate stopped doing.
    """
    reached: set[str] = set()
    pending, collected = [body], [body]
    while pending:
        current = pending.pop()
        for name, helper_body in PAGE_HELPERS.items():
            if name in reached or not re.search(rf"\b{re.escape(name)}\s*\(", current):
                continue
            reached.add(name)
            collected.append(helper_body)
            pending.append(helper_body)
    return "\n".join(collected)


def _ui_handlers() -> list[tuple[str, str]]:
    """The page's fetch handlers, one slice each, keyed by the path they call.

    Scope is the point. A `code ===` branch in the password handler says nothing about how
    the key-issue handler explains the same status, so a page-wide set of branches would
    count one handler's care as another's.
    """
    slices = PAGE_CODE.split('api("')[1:]
    assert slices, "the page no longer calls api(), or page_code() stopped returning its body"
    return [(part.split('"', 1)[0], _with_helpers_it_calls(part)) for part in slices]


ROUTER_DEPENDENCIES = _router_level_dependencies()
EMITTED, CALL_SITES = _emitted_refusals()
EMITTED_BY_PATH = _emitted_by_path()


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


def test_every_refusal_a_route_can_send_is_attributed_to_that_route() -> None:
    """Counted a third way, because per-route reading is where a refusal can now vanish.

    The walk in `_emitted_refusals` reads the module; `_refusals_reachable_from` reads one
    route and follows what it calls. A call site no route reaches is one this gate has
    stopped weighing against anything -- green, and blind to exactly the refusal it stopped
    seeing. A helper nothing calls, or a route whose dependency is declared in a shape
    `_hands_control_to` cannot read, both land here.
    """
    attributed: dict[int, set[str]] = {}
    for by_status in EMITTED_BY_PATH.values():
        for http_status, codes in by_status.items():
            attributed.setdefault(http_status, set()).update(codes)

    missing = {
        http_status: sorted(codes - attributed.get(http_status, set()))
        for http_status, codes in EMITTED.items()
        if codes - attributed.get(http_status, set())
    }
    assert not missing, (
        f"the router raises {missing}, and no route reaches it. Every assertion keyed by "
        "path is silent about those refusals."
    )


def test_every_status_a_handler_explains_carries_exactly_one_meaning() -> None:
    """A status a handler explains from the status alone must not be able to mean two things.

    `page.py` says "You already have an active key for that project" for any 409 the issue
    handler sees, and "The console is busy" for any 503 the password handler sees. Both are
    true only while those statuses carry a single code *on the route that handler calls*.

    Both halves are now read per route. 401 means a wrong password on `/console/login` and a
    session that stopped resolving on every signed-in route, and only `/console/password` can
    answer with either -- so only that handler is asked to tell them apart. The key handlers
    explain 401 through `handledSessionEnd`, a shared helper above the first `api(` call, and
    that branch is counted for them because they call it.

    What this leaves is the case the gate exists for: a key route that starts raising a code
    the password form already explains. Nothing about the module-wide set of 401 codes
    changes, and before per-route reading nothing here could see it.
    """
    for path, body in _ui_handlers():
        assert path in EMITTED_BY_PATH, (
            f"page.py fetches {path!r}, which matches no route of routers/console.py. Either "
            "the path moved, or it is built in a shape this gate cannot key on -- and the "
            "refusals it can meet are checked against nothing."
        )
        emitted = EMITTED_BY_PATH[path]
        explained = set(CODE_BRANCH.findall(body))
        spoken_about = {int(found) for found in STATUS_BRANCH.findall(body)}
        for http_status in sorted(spoken_about & emitted.keys()):
            codes = emitted[http_status]
            if len(codes) == 1:
                continue
            unexplained = codes - explained
            assert not unexplained, (
                f"the handler for {path} branches on HTTP {http_status}, which that route "
                f"now carries {sorted(codes)} for. {sorted(unexplained)} would be explained "
                "by the sentence written for the others. Either branch on the code in that "
                "handler, or give the new refusal its own status."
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
