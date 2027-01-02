from __future__ import annotations

from pathlib import Path

from llm_auth_gateway.routers.console import ConsoleNoStore


REPO_ROOT = Path(__file__).resolve().parents[2]


def _read(name: str) -> str:
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_readme_records_console_user_actor_attribution() -> None:
    # AC-29. The audit-limits section must distinguish the two actor kinds, otherwise a
    # reader concludes /admin/usage only ever carries the shared bootstrap principal.
    document = _read("docs/admin-app.md")
    section = document.split("## Admin audit 한계", 1)

    assert len(section) == 2, "docs/admin-app.md lost its 'Admin audit 한계' section"
    limits = section[1]

    assert "console_user" in limits
    assert "bootstrap_admin_bearer" in limits


def test_readme_pins_the_log_redaction_contract() -> None:
    # A naive reading of "every new secret-shaped value goes into
    # configure_logging(secrets=[...])" is impossible to satisfy for a per-request random, so
    # a future contributor could "fix" the deliberate omission and break the pattern rules
    # instead. The contract is pinned in docs/ because this repo's CLAUDE.md is untracked
    # (.git/info/exclude) and therefore cannot carry a test-enforced guarantee.
    security = _read("docs/security-boundary.md").split("## 보안 경계", 1)

    assert len(security) == 2, "docs/security-boundary.md lost its '보안 경계' section"
    boundary = security[1]

    assert "lag_cs_" in boundary
    assert "lag_tp_" in boundary
    assert "extra=" in boundary


def test_readme_records_what_the_show_password_switches_rely_on() -> None:
    # #83 item 7. The switches' autocomplete="off" works by measured Chromium behaviour, not by
    # the standard, which lists autocomplete as not applying to a checkbox. A reader deciding
    # whether another browser is covered has to find that, and the section it cites.
    document = _read("docs/security-boundary.md")
    section = document.split("### 개발자 콘솔 페이지 전달", 1)
    assert len(section) == 2, "docs/security-boundary.md lost its '개발자 콘솔 페이지 전달' section"
    delivery = section[1].split("\n### ", 1)[0]

    assert "4.10.5.1.15" in delivery
    assert "must not be specified and do not apply" in delivery
    assert "측정된 Chromium 동작에 기댑니다" in delivery


def test_a_prefix_deployment_is_unsupported_and_a_root_path_cannot_drop_no_store() -> None:
    # #86 item 4, as the PR #88 review left it. The page calls the console at absolute
    # /console paths, so serving it under a prefix is unsupported. uvicorn --root-path puts
    # the root_path in front of scope["path"], and ConsoleNoStore strips it the way routing
    # does, so a stray --root-path cannot quietly take no-store off every console answer.
    # Both places say both halves; tests/unit/test_console_no_store_app.py holds the behaviour.
    section = _read("docs/security-boundary.md").split("### 개발자 콘솔 페이지 전달", 1)
    assert len(section) == 2, "docs/security-boundary.md lost its '개발자 콘솔 페이지 전달' section"
    delivery = section[1].split("\n### ", 1)[0]
    unsupported = "**경로 접두사 아래 서빙은 지원하지 않습니다**: 페이지가 콘솔을 `/console` 절대 경로로"
    assert unsupported in delivery
    stripped = delivery.split(unsupported, 1)[1].split("|", 1)[0]
    assert "`ConsoleNoStore`는 라우팅처럼(`starlette._utils.get_route_path`)" in stripped
    assert '`scope["path"]`에서 `scope["root_path"]`를 뗀 경로로 판정' in stripped
    assert "`--root-path`가 no-store를 조용히 빼지 못합니다" in stripped

    docstring = " ".join((ConsoleNoStore.__doc__ or "").split())
    assert "absolute /console paths (page.py), so serving it under a path prefix is unsupported" in docstring
    assert 'The path match strips scope["root_path"] from scope["path"] the way routing does' in docstring
    assert "starlette._utils.get_route_path" in docstring
    assert 'a stray --root-path, which uvicorn puts in front of scope["path"], cannot silently drop no-store' in docstring
