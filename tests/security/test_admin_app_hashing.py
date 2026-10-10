"""The admin app runs scrypt off the event loop (plan B1, the property F14 holds for the
gateway's console admin router in test_console_admin_auth.py).

Asserted on the source: hashing on the loop changes no response body, only how long every
other request waits. That wait is visible over HTTP, but only with a stand-in hash that blocks
or a timing comparison, and this suite uses neither: a stand-in hash is mocking, and a timing
ratio moves with machine load. Read as a syntax tree, so a comment
or docstring naming a function is not a use of it. A reference is resolved to the object it
names in the module, not matched by spelling, so an `as` alias or `console_accounts.
hash_password` is the same use as the bare name.

Not seen here: a hash reached through another module's code, or an import made inside a
function body. That every route which hashes takes a slot is asserted by behaviour, route by
route, in test_admin_app_operations.py.
"""

from __future__ import annotations

import ast
import inspect

from llm_auth_gateway import console_accounts
from llm_auth_gateway.admin_app import app as admin_app
from llm_auth_gateway.admin_app import operators

BLOCKING_HASHES = (console_accounts.hash_password, operators.verify_password)
# The one offload function, the gateway's own. asyncio.to_thread is off the loop as well and
# is still reported here on purpose: a change of mechanism is a change to read, not to pass.
OFFLOAD = "run_in_threadpool"


def _bound_object(node: ast.AST, namespace: dict) -> object | None:
    """What a bare name or a `module.attribute` reference is bound to in the module."""
    if isinstance(node, ast.Name):
        return namespace.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        owner = namespace.get(node.value.id)
        return getattr(owner, node.attr, None) if inspect.ismodule(owner) else None
    return None


def _blocking_hash_references(module) -> tuple[list[str], list[str]]:
    """Every reference to a blocking hash, split into those handed to the thread pool as
    its callable and all others (a direct call, an alias, a lambda wrapping one)."""
    tree = ast.parse(inspect.getsource(module))
    namespace = vars(module)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    offloaded: list[str] = []
    elsewhere: list[str] = []
    for node in ast.walk(tree):
        bound = _bound_object(node, namespace)
        if not any(bound is blocking for blocking in BLOCKING_HASHES):
            continue
        parent = parents[node]
        handed_to_pool = (
            isinstance(parent, ast.Call)
            and isinstance(parent.func, ast.Name)
            and parent.func.id == OFFLOAD
            and bool(parent.args)
            and parent.args[0] is node
        )
        (offloaded if handed_to_pool else elsewhere).append(bound.__name__)
    return sorted(offloaded), sorted(elsewhere)


def test_every_scrypt_run_in_the_admin_app_goes_through_the_thread_pool() -> None:
    offloaded, elsewhere = _blocking_hash_references(admin_app)

    assert elsewhere == []
    # One sign-in check and one temporary-password hash; both are reached through these.
    assert offloaded == ["hash_password", "verify_password"]
