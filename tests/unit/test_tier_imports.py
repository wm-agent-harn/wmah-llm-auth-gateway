"""What a unit test may reach (#80): not the integration tier, whose modules build apps against
real Redis and PostgreSQL; and, for the console's unit tests, not the admin app either -- the
console is the gateway's, which cannot import the admin app (its psycopg is only an extra). A
constant or builder two of them share lives in tests/conftest.py instead.

Read from the import statements under tests/, followed through every test module they name --
and through tests.conftest, which pytest imports before any test -- so a module that reaches
one through another counts too.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parents[1]
UNIT_DIR = TESTS_DIR / "unit"
INTEGRATION_TIER = "tests.integration"
ADMIN_APP = "llm_auth_gateway.admin_app"


def _module_name(path: Path) -> str:
    return ".".join(path.relative_to(TESTS_DIR.parent).with_suffix("").parts)


def _imports(path: Path) -> set[str]:
    """The absolute module names `path` imports. `from a import b` names a.b as well, since b
    may be a module."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


GRAPH = {_module_name(path): _imports(path) for path in TESTS_DIR.rglob("*.py")}


def _reached(module: str) -> set[str]:
    """Every module `module` imports, followed through the test modules among them."""
    seen: set[str] = set()
    stack = [module, "tests.conftest"]
    while stack:
        for name in GRAPH.get(stack.pop(), ()):
            if name not in seen:
                seen.add(name)
                stack.append(name)
    return seen


@pytest.mark.parametrize("path", sorted(UNIT_DIR.glob("*.py")), ids=lambda path: path.name)
def test_no_unit_test_reaches_the_integration_tier(path: Path) -> None:
    reached = _reached(_module_name(path))

    assert sorted(name for name in reached if name.startswith(INTEGRATION_TIER)) == []


@pytest.mark.parametrize(
    "path", sorted(UNIT_DIR.glob("test_console_*.py")), ids=lambda path: path.name
)
def test_no_console_unit_test_reaches_the_admin_app(path: Path) -> None:
    reached = _reached(_module_name(path))

    assert sorted(name for name in reached if name.startswith(ADMIN_APP)) == []


def test_the_scan_follows_a_test_module_to_what_it_imports() -> None:
    # The control: the scan sees an import of the integration tier where there is one, and
    # names a module imported by `from package import module`.
    assert "tests.integration.admin_app_harness" in _reached("tests.integration.conftest")
    assert _imports(Path(__file__)) >= {"ast", "pathlib", "pathlib.Path"}
