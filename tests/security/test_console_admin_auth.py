from __future__ import annotations

import ast
import inspect

from llm_auth_gateway.routers import admin_console


CONSOLE_ADMIN_ROUTES = [
    ("post", "/admin/console/users"),
    ("get", "/admin/console/users"),
    ("get", "/admin/console/users/alice"),
    ("post", "/admin/console/users/alice/reset"),
    ("delete", "/admin/console/users/alice"),
    ("post", "/admin/console/users/alice/offboard"),
]


def _code_without_prose(module) -> str:
    """The module's code with its comments and docstrings removed.

    A substring ban over raw source counts an explanation as the thing it explains. The word
    the ban below is looking for is exactly the word a handler needs in order to say why it
    does not touch sessions, so the module could not document its own boundary without
    failing the test that holds it. `ast.unparse` drops comments; the docstrings have to be
    taken out by hand. The console error-contract gate reads the page the same way and for
    the same reason.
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


def test_every_console_admin_route_requires_the_admin_bearer() -> None:
    # AC-6. Asserted structurally rather than over HTTP so a missing Redis can never turn
    # this into a skip: every route function must depend on require_admin.
    source = inspect.getsource(admin_console)

    route_definitions = source.count("@router.")
    require_admin_uses = source.count("Depends(require_admin)")

    assert route_definitions > 0
    assert require_admin_uses == route_definitions, (
        f"{route_definitions} routes but {require_admin_uses} require_admin dependencies — "
        "every /admin/console/* route must be admin-gated"
    )


def test_console_admin_router_does_not_accept_a_session_cookie() -> None:
    # A console session must grant nothing on /admin/*. The admin gate reads the
    # Authorization header only, so the router must not introduce any cookie handling.
    # Read as code, not as text: prose about sessions is not session handling.
    code = _code_without_prose(admin_console).lower()

    assert "cookie" not in code
    assert "session" not in code


def test_console_admin_responses_are_built_only_from_the_public_projection() -> None:
    """The handlers may *handle* a hash — they pass one into the store — but must never put
    one in a response. Every payload starts from public_dict(), whose key set is pinned by a
    unit test, and the single key added afterwards is the one-shot temporary password."""
    source = inspect.getsource(admin_console)

    assert "public_dict()" in source

    added_keys = {
        line.split("[", 1)[1].split("]", 1)[0].strip("\"'")
        for line in source.splitlines()
        if "response[" in line and "=" in line
    }
    assert added_keys == {"temporary_password"}, added_keys


def test_scrypt_work_is_offloaded_and_bounded() -> None:
    # PM3(a)+(b): scrypt must never run on the event loop, and never without a slot.
    source = inspect.getsource(admin_console)

    assert "run_in_threadpool" in source
    assert "try_acquire" in source
    assert "console_busy" in source
    # The slot must be released on every path, including failures.
    assert "finally:" in source
