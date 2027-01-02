from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]



def test_readme_uses_placeholders_and_keeps_runtime_vault_external() -> None:
    # The README and the detail it links, read as one: a key in either is a key in public.
    pages = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    readme = "\n".join(page.read_text(encoding="utf-8") for page in pages)

    assert not re.search(r"sk-[A-Za-z0-9][A-Za-z0-9_-]{10,}", readme)
    assert not re.search(r"lag_sk_[A-Za-z0-9_-]{16}_[A-Za-z0-9_-]{43}", readme)
    assert "<gateway-issued-secret>" in readme
    assert "<admin-token>" in readme
    assert "external bootstrap" in readme
    assert "https://github.com/wm-agent-harn/wmah-key-vault" in readme
    assert "LAG는 `/runtime-vault/*` route family" in readme
