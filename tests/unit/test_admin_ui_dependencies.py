"""The admin UI's runtime `dependencies` (#80): only what the built page is made of.

shadcn is the CLI that generated src/components/ui; the page takes one stylesheet from it
(src/index.css imports shadcn/tailwind.css, which Vite inlines at build time). Its own
dependencies -- an MCP server, a registry client, ts-morph -- never reach the page, but as a
runtime dependency they were in every `npm audit --omit=dev` and every production install.
It is a devDependency: `npm ci`, the documented install, still brings it to the build.
"""

from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# Read, never written.
PACKAGE_JSON = REPO_ROOT / "admin-ui" / "package.json"


def test_the_shadcn_cli_is_a_dev_dependency_not_a_runtime_one() -> None:
    package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))

    assert "shadcn" not in package["dependencies"]
    assert "shadcn" in package["devDependencies"]
