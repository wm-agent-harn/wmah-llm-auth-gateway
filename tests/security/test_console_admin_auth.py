from __future__ import annotations

import inspect

from llm_auth_gateway.routers import admin_console


CONSOLE_ADMIN_ROUTES = [
    ("post", "/admin/console/users"),
    ("get", "/admin/console/users"),
    ("get", "/admin/console/users/alice"),
    ("post", "/admin/console/users/alice/reset"),
    ("delete", "/admin/console/users/alice"),
]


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
    source = inspect.getsource(admin_console)

    assert "cookie" not in source.lower()
    assert "session" not in source.lower()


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
