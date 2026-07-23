from __future__ import annotations

import re
from pathlib import Path

from llm_auth_gateway.page import CONSOLE_PAGE_HTML


REPO_ROOT = Path(__file__).resolve().parents[2]

# Anything that would make the browser fetch from — or post to — another origin. `action` is
# here for a form the page does not have yet: this pattern exists to catch the edit that adds
# one, not only the code as it stands.
EXTERNAL_URL_PATTERN = re.compile(
    r"""(?:src|href|action)\s*=\s*["'](?:https?:)?//""", re.IGNORECASE
)
# Bound to the fetch option, not the bare string: "same-origin" appearing anywhere in the
# page would otherwise satisfy the assertion. The page assigns it (`options.credentials =`),
# so `=` has to be accepted alongside the object-literal `:`.
CREDENTIALS_PATTERN = re.compile(r"""credentials\s*[:=]\s*["']same-origin["']""")

DOM_INJECTION_SINKS = (
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function(",
)


def page_code() -> str:
    """The page with comments stripped.

    Scanning the raw source would match the very comments that explain why a construct is
    avoided — the page documents the storage prohibition in prose, so a naive substring ban
    fails on its own rationale.
    """
    lines = []
    for line in CONSOLE_PAGE_HTML.splitlines():
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        lines.append(line.split("//", 1)[0] if "//" in line and "://" not in line else line)
    return "\n".join(lines)


def test_page_loads_nothing_from_another_origin() -> None:
    # AC-22. A compromised CDN would be able to read the one-shot secret while it is on
    # screen, so the page has no external dependency at all.
    assert EXTERNAL_URL_PATTERN.search(CONSOLE_PAGE_HTML) is None


def test_page_never_uses_a_dom_injection_sink() -> None:
    # The CSP has to allow inline script, so textContent-only rendering is what actually
    # stops a crafted label or project name from executing.
    code = page_code()
    for sink in DOM_INJECTION_SINKS:
        assert sink not in code, f"page uses {sink}"
    assert "textContent" in code


def test_page_declares_a_restrictive_csp() -> None:
    assert "Content-Security-Policy" in CONSOLE_PAGE_HTML
    assert "default-src 'none'" in CONSOLE_PAGE_HTML
    assert "connect-src 'self'" in CONSOLE_PAGE_HTML
    # unsafe-eval would defeat the point of banning the injection sinks above.
    assert "unsafe-eval" not in CONSOLE_PAGE_HTML


def test_page_never_persists_the_secret_in_browser_storage() -> None:
    # AC-21. The page is reachable from the public internet; browser storage outlives the
    # tab and would turn a one-shot value into a durable one.
    code = page_code()
    for store in ("localStorage", "sessionStorage", "document.cookie", "indexedDB"):
        assert store not in code, f"page touches {store}"


def test_page_sends_credentials_same_origin_only() -> None:
    assert CREDENTIALS_PATTERN.search(page_code()) is not None


def test_readme_separates_the_admin_ui_from_the_developer_console() -> None:
    # AC-23. Without this, a reader hits "admin web UI/dashboard" in the out-of-scope list
    # and concludes the console contradicts it.
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert "MVP 비범위" in readme
    scope_line = next(line for line in readme.splitlines() if "MVP 비범위" in line)
    assert "admin web UI" in scope_line
    # The distinction has to be stated somewhere a reader of that line will find it.
    assert "개발자 셀프서비스 콘솔" in readme
