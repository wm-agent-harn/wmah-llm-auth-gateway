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
from llm_auth_gateway.admin_app.app import create_app
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from tests.conftest import ADMIN_PORT, SENTINEL_PEPPER, UNUSED_DSN, UNUSED_REDIS_URL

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


# The one function that may open a connection, and the reads that must take theirs from it:
# the pins above hold for the helper alone, so a read that connected by itself would skip
# both its read-only transaction and its timeout with every other test still green.
CONNECTION_HELPER = ("AuditReader", "read_only_connection")
READS = ("_page", "summary_rows", "latency", "last_used", "_bucket_rows")


def _connection_sites(source: str) -> tuple[list[tuple[str, ...]], dict[str, list[bool]]]:
    """Where `source` calls anything named `connect` (psycopg.AsyncConnection.connect,
    psycopg.connect, a bare alias), by the class and function it is in; and, per AuditReader
    method, whether each of its `async with` items is `self.read_only_connection()`."""
    tree = ast.parse(source)
    connects: list[tuple[str, ...]] = []
    withs: dict[str, list[bool]] = {}

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            scope = (*scope, node.name)
        if isinstance(node, ast.Call):
            func = node.func
            if (isinstance(func, ast.Attribute) and func.attr == "connect") or (
                isinstance(func, ast.Name) and func.id == "connect"
            ):
                connects.append(scope)
        if isinstance(node, ast.AsyncWith) and scope[:1] == ("AuditReader",):
            for item in node.items:
                call = item.context_expr
                withs.setdefault(scope[-1], []).append(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == CONNECTION_HELPER[1]
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "self"
                )
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree, ())
    return connects, withs


def _helper_violations(sources: dict[str, str]) -> list[str]:
    found: list[str] = []
    reader_withs: dict[str, list[bool]] = {}
    for name, source in sources.items():
        connects, withs = _connection_sites(source)
        found.extend(
            f"{name}: connect in {'.'.join(scope) or 'module'}"
            for scope in connects
            if (name, scope) != ("audit_pg.py", CONNECTION_HELPER)
        )
        if name == "audit_pg.py":
            reader_withs = withs
            if connects.count(CONNECTION_HELPER) != 1:
                found.append(f"{name}: {connects.count(CONNECTION_HELPER)} connects in the helper")
    for method, items in reader_withs.items():
        found.extend(
            f"AuditReader.{method}: a connection not from the helper" for ok in items if not ok
        )
    found.extend(
        f"AuditReader.{read}: no connection from the helper"
        for read in READS
        if not any(reader_withs.get(read, []))
    )
    return found


def test_every_read_takes_its_connection_from_the_one_helper_that_opens_one() -> None:
    sources = {path.name: path.read_text() for path in sorted(ADMIN_APP_DIR.glob("*.py"))}

    assert _helper_violations(sources) == []


def test_the_connection_scan_catches_a_read_that_connects_by_itself() -> None:
    helper = '''
class AuditReader:
    async def read_only_connection(self):
        connection = await psycopg.AsyncConnection.connect(self._dsn)
'''
    bypass = helper + '''
    async def _page(self, search):
        async with self.read_only_connection() as connection:
            pass

    async def summary_rows(self, *, by, since, until, limit):
        async with await psycopg.AsyncConnection.connect(self._dsn) as connection:
            pass

    async def latency(self, *, since, until):
        async with self.read_only_connection() as connection:
            pass

    async def last_used(self, kids):
        async with self.read_only_connection() as connection:
            pass

    async def _bucket_rows(self, **kwargs):
        async with self._other() as connection:
            pass
'''

    assert _helper_violations({"audit_pg.py": bypass}) == [
        "audit_pg.py: connect in AuditReader.summary_rows",
        "AuditReader.summary_rows: a connection not from the helper",
        "AuditReader._bucket_rows: a connection not from the helper",
        "AuditReader.summary_rows: no connection from the helper",
        "AuditReader._bucket_rows: no connection from the helper",
    ]
    # A second connect anywhere else in the app is caught too, by its module.
    elsewhere = {"audit_pg.py": helper, "app.py": "psycopg.connect(dsn)"}
    assert "app.py: connect in module" in _helper_violations(elsewhere)


def test_a_cancelled_statement_has_its_own_handler_ahead_of_the_database_outage_one(
    tmp_path: Path,
) -> None:
    # QueryCanceled is an OperationalError, which app.py answers with 503
    # audit_database_unavailable. Starlette picks the handler of the first class in the
    # exception's MRO that has one, so the timeout's own handler (504 audit_query_timeout,
    # proven against PostgreSQL in the integration tests) must be registered for the subclass.
    (tmp_path / "index.html").write_text("<!doctype html>")
    handlers = create_app(
        AdminAppSettings(
            operators=format_operator("alice", "alice-password-for-unit-tests"),
            secret_pepper=SENTINEL_PEPPER,
            redis_url=UNUSED_REDIS_URL,
            database_url=UNUSED_DSN,
            ui_dist=tmp_path,
            port=ADMIN_PORT,
        )
    ).exception_handlers
    chosen = next(
        handlers[cls] for cls in psycopg.errors.QueryCanceled.__mro__ if cls in handlers
    )

    assert issubclass(psycopg.errors.QueryCanceled, psycopg.OperationalError)
    assert chosen is handlers[psycopg.errors.QueryCanceled]
    assert chosen is not handlers[psycopg.OperationalError]
