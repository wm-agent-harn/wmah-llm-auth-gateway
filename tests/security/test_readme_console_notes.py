from __future__ import annotations

from pathlib import Path

from llm_auth_gateway.routers.console import ConsoleNoStore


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


def test_readme_records_what_the_show_password_switches_rely_on() -> None:
    # #83 item 7. The switches' autocomplete="off" works by measured Chromium behaviour, not by
    # the standard, which lists autocomplete as not applying to a checkbox. A reader deciding
    # whether another browser is covered has to find that, and the section it cites.
    readme = _read("README.md")
    section = readme.split("### 개발자 콘솔 페이지 전달", 1)
    assert len(section) == 2, "README lost its '개발자 콘솔 페이지 전달' section"
    delivery = section[1].split("\n### ", 1)[0]

    assert "4.10.5.1.15" in delivery
    assert "must not be specified and do not apply" in delivery
    assert "측정된 Chromium 동작에 기댑니다" in delivery


def test_a_root_path_deployment_is_recorded_as_unsupported_with_what_it_would_take() -> None:
    # #86 item 4. ConsoleNoStore compares scope["path"] with /console, and under a root_path
    # uvicorn prefixes scope["path"] with it, so no console answer would carry no-store. Not a
    # defect while root_path is unsupported -- which is what both places have to say, with the
    # path match named as the second thing that would have to change.
    section = _read("README.md").split("### 개발자 콘솔 페이지 전달", 1)
    assert len(section) == 2, "README lost its '개발자 콘솔 페이지 전달' section"
    delivery = section[1].split("\n### ", 1)[0]
    unsupported = "root_path 배치(`uvicorn --root-path`, 경로 접두사 아래 서빙)는 지원하지 않습니다"
    assert unsupported in delivery
    supporting = delivery.split(unsupported, 1)[1].split("root_path를 지원하기로 하면", 1)
    assert len(supporting) == 2, "README does not say what supporting root_path would take"
    assert "`_no_store`" in supporting[1].split("|", 1)[0], (
        "README does not name the no-store path match among what supporting root_path takes"
    )

    docstring = " ".join((ConsoleNoStore.__doc__ or "").split())
    assert "A root_path deployment (uvicorn --root-path" in docstring
    assert "is not supported" in docstring
    assert "`_no_store`" in docstring
    assert "Supporting root_path means changing both: the page's paths, and this path match" in docstring
