"""The admin app runs scrypt off the event loop (plan B1, the property F14 holds for the
gateway's console admin router in test_console_admin_auth.py).

Asserted on the source: hashing on the loop changes no response, only how long every other
request waits, so no HTTP assertion tells the two apart. Read as a syntax tree, so a comment
or docstring naming a function is not a use of it.
"""

from __future__ import annotations

import ast
import inspect

from llm_auth_gateway.admin_app import app as admin_app

BLOCKING_HASHES = {"hash_password", "verify_password"}
OFFLOAD = "run_in_threadpool"


def _blocking_hash_references(module) -> tuple[list[str], list[str]]:
    """Every reference to a blocking hash, split into those handed to the thread pool as
    its callable and all others (a direct call, an alias, a lambda wrapping one)."""
    tree = ast.parse(inspect.getsource(module))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    offloaded: list[str] = []
    elsewhere: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and node.id in BLOCKING_HASHES):
            continue
        parent = parents[node]
        handed_to_pool = (
            isinstance(parent, ast.Call)
            and isinstance(parent.func, ast.Name)
            and parent.func.id == OFFLOAD
            and bool(parent.args)
            and parent.args[0] is node
        )
        (offloaded if handed_to_pool else elsewhere).append(node.id)
    return sorted(offloaded), sorted(elsewhere)


def test_every_scrypt_run_in_the_admin_app_goes_through_the_thread_pool() -> None:
    offloaded, elsewhere = _blocking_hash_references(admin_app)

    assert elsewhere == []
    # One sign-in check and one temporary-password hash; both are reached through these.
    assert offloaded == ["hash_password", "verify_password"]
