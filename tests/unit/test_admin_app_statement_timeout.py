"""The admin app's bound on a PostgreSQL read: how it may be set, and what a timeout becomes.

The bound is set by `select set_config('statement_timeout', %s, true)` as the first statement
of each read's transaction (audit_pg.read_only_connection). The two easier ways are wrong in
production, where the shared wm_user DSN goes through pgbouncer: startup `options` (or
`server_settings`) are dropped there, so no timeout would reach the server, and a session-level
SET survives a committed transaction on the pooled server backend that wmah-data's and
wmah-be's sessions reuse. They are banned here by scanning the code -- calls and SQL strings,
not comments or docstrings. That the value really is transaction-local is proven against
PostgreSQL in tests/integration/test_admin_app_audit_pg.py.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import psycopg

from llm_auth_gateway import admin_app

ADMIN_APP_DIR = Path(admin_app.__file__).parent
BANNED_KEYWORDS = frozenset({"options", "server_settings"})
SESSION_SET = re.compile(r"(?i)\bSET\s+(SESSION\s+)?statement_timeout\b")


def _docstrings(tree: ast.Module) -> set[int]:
    """The ids of the docstring constants of the module, its classes and its functions."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def _violations(source: str, name: str) -> list[str]:
    tree = ast.parse(source, filename=name)
    docstrings = _docstrings(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            found.extend(
                f"{name}:{keyword.lineno} call keyword {keyword.arg}="
                for keyword in node.keywords
                if keyword.arg in BANNED_KEYWORDS
            )
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and SESSION_SET.search(node.value)
        ):
            found.append(f"{name}:{node.lineno} SQL {node.value!r}")
    return found


def test_no_admin_app_code_sets_the_timeout_by_startup_options_or_a_session_set() -> None:
    sources = {path.name: path.read_text() for path in sorted(ADMIN_APP_DIR.glob("*.py"))}

    assert "audit_pg.py" in sources
    assert [v for name, source in sources.items() for v in _violations(source, name)] == []


def test_the_scan_catches_each_banned_form_and_passes_set_config_and_docstrings() -> None:
    banned = '''
connect(dsn, options="-c statement_timeout=10s")
connect(dsn, server_settings={"statement_timeout": "10s"})
execute("SET statement_timeout = 0")
execute("set session statement_timeout to '10s'")
'''
    allowed = '''
"""A session `SET statement_timeout` would leak; this docstring may say so."""
def read():
    """Nor does SET SESSION statement_timeout in a function docstring count."""
    execute("select set_config('statement_timeout', %s, true)", ("10s",))
'''

    assert len(_violations(banned, "banned.py")) == 4
    assert _violations(allowed, "allowed.py") == []


def test_the_read_transaction_sets_its_timeout_with_set_config() -> None:
    tree = ast.parse((ADMIN_APP_DIR / "audit_pg.py").read_text())
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "execute"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and "set_config('statement_timeout'" in str(node.args[0].value)
    ]

    assert len(calls) == 1


def test_a_cancelled_statement_is_an_operational_error_so_already_a_503() -> None:
    # app.py maps psycopg.OperationalError to 503 audit_database_unavailable.
    assert issubclass(psycopg.errors.QueryCanceled, psycopg.OperationalError)
