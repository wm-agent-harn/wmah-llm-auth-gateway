"""The admin app's settings: what it requires, what it refuses, what it does not take (#64)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import load_admin_settings

DSN_PASSWORD = "dsn-password-sentinel"
PEPPER = "pepper-sentinel-value-for-hmac"


@pytest.fixture
def ui_dist(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html>")
    return tmp_path


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, ui_dist: Path) -> dict[str, str]:
    for name in ("LAG_PROVIDER_API_KEY", "LAG_ADMIN_TOKEN", "LAG_SECRET_PEPPER"):
        monkeypatch.delenv(name, raising=False)
    values = {
        "LAG_ADMIN_OPERATORS": format_operator("alice", "alice-password-long"),
        "LAG_ADMIN_SECRET_PEPPER": PEPPER,
        "LAG_ADMIN_REDIS_URL": "redis://127.0.0.1:6379/0",
        "LAG_ADMIN_DATABASE_URL": f"postgresql://wm_user:{DSN_PASSWORD}@127.0.0.1:5432/wm_db",
        "LAG_ADMIN_UI_DIST": str(ui_dist),
        "LAG_ADMIN_PORT": "18006",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


def _refusal(monkeypatch: pytest.MonkeyPatch, **changes: str | None) -> str:
    for name, value in changes.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError) as caught:
        load_admin_settings()
    return str(caught.value)


def test_it_starts_without_the_provider_key_or_the_admin_token(env) -> None:
    settings = load_admin_settings()

    assert [operator.user for operator in settings.operator_list] == ["alice"]
    assert settings.redis_candidate_list == ("redis://127.0.0.1:6379/0",)
    assert settings.redis_key_prefix == "lag"
    assert settings.allowed_hosts == {"127.0.0.1:18006", "localhost:18006"}
    assert (settings.session_ttl_seconds, settings.lockout_threshold) == (3600, 50)
    assert settings.lockout_window_seconds == 900


def test_it_takes_no_provider_key_admin_token_or_session_key(env) -> None:
    fields = set(load_admin_settings().model_dump())

    assert not fields & {"provider_api_key", "admin_token", "token", "session_key"}


@pytest.mark.parametrize(
    "missing",
    [
        "LAG_ADMIN_OPERATORS",
        "LAG_ADMIN_SECRET_PEPPER",
        "LAG_ADMIN_DATABASE_URL",
        "LAG_ADMIN_UI_DIST",
        "LAG_ADMIN_PORT",
    ],
)
def test_a_missing_required_variable_refuses_the_start(env, monkeypatch, missing) -> None:
    message = _refusal(monkeypatch, **{missing: None})

    assert missing.removeprefix("LAG_ADMIN_").lower() in message


def test_a_missing_redis_target_refuses_the_start(env, monkeypatch) -> None:
    message = _refusal(monkeypatch, LAG_ADMIN_REDIS_URL=None)

    assert "LAG_ADMIN_REDIS_CANDIDATES" in message


def test_an_operator_name_outside_the_pattern_refuses_the_start(env, monkeypatch) -> None:
    line = format_operator("alice", "alice-password-long").replace("alice", "al|ce", 1)

    message = _refusal(monkeypatch, LAG_ADMIN_OPERATORS=line)

    assert "LAG_ADMIN_OPERATORS: operator entry #1 has a name outside" in message


def test_a_ui_dist_without_a_build_refuses_the_start(env, monkeypatch, tmp_path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    _refusal(monkeypatch, LAG_ADMIN_UI_DIST=str(empty))


def test_an_unreadable_dsn_refuses_the_start(env, monkeypatch) -> None:
    message = _refusal(
        monkeypatch, LAG_ADMIN_DATABASE_URL=f"host=x password={DSN_PASSWORD} port='"
    )

    assert "database_url is not a valid PostgreSQL DSN" in message
