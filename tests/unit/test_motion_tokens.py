"""The two screens' motion tokens (#90): the developer console's and the admin app's agree.

Both declare the same four custom properties, one in the console page's inline <style>, one in
admin-ui/src/index.css, so the screens move alike. Nothing else reads a literal duration or
curve; test_console_page_motion.py and admin-ui's motion.test.ts hold that side.
"""

from __future__ import annotations

import re
from pathlib import Path

from llm_auth_gateway.page import CONSOLE_PAGE_HTML

ADMIN_CSS = Path(__file__).resolve().parents[2] / "admin-ui" / "src" / "index.css"
# Carbon productive motion. Fast is colour and press; moderate is a dialog, a panel or a toast.
EXPECTED = {
    "--motion-ease-standard": "cubic-bezier(0.2, 0, 0.38, 0.9)",
    "--motion-ease-entrance": "cubic-bezier(0, 0, 0.38, 0.9)",
    "--motion-fast": "110ms",
    "--motion-moderate": "200ms",
}
STYLE = CONSOLE_PAGE_HTML.split("<style>", 1)[1].split("</style>", 1)[0]


def _tokens(css: str) -> dict[str, str]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return {name: " ".join(value.split()) for name, value in re.findall(r"(--motion-[\w-]+)\s*:\s*([^;]+);", css)}


def test_the_console_declares_the_tokens() -> None:
    assert _tokens(STYLE) == EXPECTED


def test_the_admin_app_declares_the_same_tokens() -> None:
    assert _tokens(ADMIN_CSS.read_text(encoding="utf-8")) == EXPECTED
