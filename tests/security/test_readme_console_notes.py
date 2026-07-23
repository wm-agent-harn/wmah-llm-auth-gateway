from __future__ import annotations

from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(name: str) -> str:
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_readme_records_console_user_actor_attribution() -> None:
    # AC-29. The audit-limits section must distinguish the two actor kinds, otherwise a
    # reader concludes /admin/usage only ever carries the shared bootstrap principal.
    readme = _read("README.md")
    section = readme.split("## Admin audit 한계", 1)

    assert len(section) == 2, "README lost its 'Admin audit 한계' section"
    limits = section[1]

    assert "console_user" in limits
    assert "bootstrap_admin_bearer" in limits


def test_readme_pins_the_log_redaction_contract() -> None:
    # A naive reading of "every new secret-shaped value goes into
    # configure_logging(secrets=[...])" is impossible to satisfy for a per-request random, so
    # a future contributor could "fix" the deliberate omission and break the pattern rules
    # instead. The contract is pinned in README because this repo's CLAUDE.md is untracked
    # (.git/info/exclude) and therefore cannot carry a test-enforced guarantee.
    security = _read("README.md").split("## 보안 경계", 1)

    assert len(security) == 2, "README lost its '보안 경계' section"
    boundary = security[1]

    assert "lag_cs_" in boundary
    assert "lag_tp_" in boundary
    assert "extra=" in boundary
