"""Why `/admin/*` is outside the console's Origin check, held as a fact rather than a habit.

The exclusion in #33 was first justified by saying operators reach `/admin/*` with curl and
not a browser. That claim may be true, but it is a claim about people, it cannot be checked,
and requiring an `Origin` there would refuse every script — an ergonomics argument that
stops holding the moment someone adds a `--header` convenience.

The real reason is narrower and checkable: **CSRF needs an ambient credential**, one the
browser attaches on its own. `/admin/*` authenticates from the `Authorization` header, which
a page on another origin cannot set on a request the browser sends for it. No ambient
credential, no cross-site request forgery — regardless of who types what.

This file pins that premise. `tests/integration/test_console_origin.py` pins the exclusion
itself (a cross-site Origin still gets 201), and pinning only that would be backwards: if
`/admin/*` ever grew a cookie-authenticated path, that test would keep passing and would
defend the exclusion instead of questioning it.

🔴 The prose stripper below is a **copy**. The original is `_code_without_prose` in
`tests/security/test_console_admin_auth.py`, added by wmah-llm-auth-gateway#29 — that is the
one to keep. Two branches needed it before either had landed (#29 is based on `dev`, this is
based on #52), and sharing it would have meant rebasing one onto the other for no other
reason. Fold this one into the original once both are on `dev`; if they have drifted by
then, the original wins.
"""

from __future__ import annotations

import ast
import inspect

from llm_auth_gateway.routers import admin, admin_console, admin_models


def _code_without_prose(module) -> str:
    """The module's code with its comments and docstrings removed.

    A ban read over raw source counts an explanation as the thing it explains — this very
    file's subject is a word a handler needs in order to say why it does not use one.
    `ast.unparse` drops comments; docstrings come out by hand.
    """
    tree = ast.parse(inspect.getsource(module))
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def test_no_admin_route_reads_an_ambient_credential() -> None:
    """The premise the Origin-check exclusion rests on.

    If this becomes false, the exclusion is no longer sound and `/admin/*` needs the same
    check the console routes carry — so this failing is the signal to revisit #33, not a
    reason to loosen the test.
    """
    for module in (admin, admin_console, admin_models):
        code = _code_without_prose(module).lower()
        assert "cookies" not in code, (
            f"{module.__name__} now reads a cookie. A cookie is an ambient credential, so "
            "these routes become forgeable from another origin and the Origin check that "
            "console routes carry can no longer be skipped here (#33)."
        )
        assert "session" not in code, (
            f"{module.__name__} now handles a session. The admin gate reads the "
            "Authorization header alone; anything session-shaped here is ambient."
        )
