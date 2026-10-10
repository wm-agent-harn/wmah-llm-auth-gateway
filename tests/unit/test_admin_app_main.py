"""The admin app's entrypoint: loopback, no proxy-header trust, quiet refusals (#64, §4 #14-#15)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from llm_auth_gateway.admin_app import main as entrypoint
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings

PEPPER = "pepper-sentinel-value-for-hmac"
DSN_PASSWORD = "dsn-password-sentinel"


@pytest.fixture
def ui_dist(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html>")
    return tmp_path


def test_it_binds_loopback_and_does_not_trust_forwarded_headers(ui_dist) -> None:
    settings = AdminAppSettings(
        operators=format_operator("alice", "alice-password-long"),
        secret_pepper=PEPPER,
        redis_url="redis://127.0.0.1:6379/0",
        database_url="postgresql://wm_user:x@127.0.0.1:5432/wm_db",
        ui_dist=ui_dist,
        port=18006,
    )

    config = entrypoint.uvicorn_config(settings)

    assert config.host == "127.0.0.1"
    assert config.port == 18006
    assert config.proxy_headers is False
    assert config.server_header is False


def test_a_refused_start_names_each_variable_and_repeats_no_value(
    monkeypatch, capsys, ui_dist
) -> None:
    monkeypatch.setattr(entrypoint, "configure_output", lambda: None)
    line = format_operator("alice", "alice-password-long")
    credential = line.partition(":")[2]
    for name, value in {
        "LAG_ADMIN_OPERATORS": "al|ce:" + credential,
        "LAG_ADMIN_SECRET_PEPPER": "short-pepper",
        "LAG_ADMIN_REDIS_URL": "redis://127.0.0.1:6379/0",
        "LAG_ADMIN_DATABASE_URL": f"host=x password={DSN_PASSWORD} port='",
        "LAG_ADMIN_UI_DIST": str(ui_dist),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("LAG_ADMIN_PORT", raising=False)

    assert entrypoint.main() == 2

    err = capsys.readouterr().err
    for name in ("LAG_ADMIN_SECRET_PEPPER", "LAG_ADMIN_DATABASE_URL", "LAG_ADMIN_PORT"):
        assert f"refusing to start: {name}:" in err, err
    for value in ("short-pepper", DSN_PASSWORD, credential.split("$")[-1], "al|ce"):
        assert value not in err


def test_the_log_line_carries_the_lag_extras_and_nothing_else(ui_dist) -> None:
    record = logging.LogRecord("llm_auth_gateway.audit", logging.INFO, __file__, 1, "x", (), None)
    record.lag_admin_user = "alice"
    record.other_extra = "dropped"

    line = json.loads(entrypoint.JsonLineFormatter().format(record))

    assert line["event"] == "x"
    assert line["lag_admin_user"] == "alice"
    assert "other_extra" not in line
