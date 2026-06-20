from __future__ import annotations

import re
from pathlib import Path


def test_readme_uses_placeholders_instead_of_real_secret_examples() -> None:
    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text(encoding="utf-8")

    assert not re.search(r"sk-[A-Za-z0-9][A-Za-z0-9_-]{10,}", readme)
    assert not re.search(r"lag_sk_[A-Za-z0-9_-]{16}_[A-Za-z0-9_-]{43}", readme)
    assert "<gateway-issued-secret>" in readme
    assert "<admin-token>" in readme
