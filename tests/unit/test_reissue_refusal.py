"""What both reissue APIs answer when the key that stands in the way (#130) stops between the
vault's refusal and the answer. A vault that refuses with a stopped key puts them there."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_auth_gateway.admin_app.app import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, create_app
from llm_auth_gateway.admin_app.operators import format_operator
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from llm_auth_gateway.console_sessions import ConsoleSession
from llm_auth_gateway.routers import admin
from llm_auth_gateway.vault import PreviousKeyStillValidError
from tests.conftest import (
    ADMIN_PORT,
    KEY_NOW,
    SENTINEL_PEPPER,
    UNUSED_DSN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    admin_headers,
    key_record,
    make_settings,
)

STOPPED = replace(key_record(timedelta(0)), replaced_by_kid="kid0000000000002")
REFUSAL = {
    "error": "previous_key_still_valid",
    "kid": STOPPED.kid,
    "grace_until": KEY_NOW.isoformat(),
}


class RefusingVault:
    async def reissue_secret_record(self, **_asked: Any) -> None:
        raise PreviousKeyStillValidError(STOPPED)


class OneSession:
    def __init__(self, session: ConsoleSession) -> None:
        self._session = session

    async def get(self, _session_id: str) -> ConsoleSession:
        return self._session


def test_the_gateway_names_the_time_of_a_key_that_has_just_stopped() -> None:
    app = FastAPI()
    app.include_router(admin.router)
    app.state.settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    app.state.vault, app.state.usage_store = RefusingVault(), None

    response = TestClient(app).post("/admin/secrets/any/reissue", headers=admin_headers())

    assert (response.status_code, response.json()) == (409, {"detail": REFUSAL})


def test_the_admin_app_names_the_time_of_a_key_that_has_just_stopped(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<!doctype html>")
    settings = AdminAppSettings(
        operators=format_operator("alice", "alice-password-for-unit-tests"),
        secret_pepper=SENTINEL_PEPPER,
        redis_url=UNUSED_REDIS_URL,
        database_url=UNUSED_DSN,
        ui_dist=tmp_path,
        port=ADMIN_PORT,
    )
    (operator,) = settings.operator_list
    session = ConsoleSession("alice", operator.auth_epoch, KEY_NOW.isoformat(), csrf_token="c")
    app = create_app(settings)
    app.state.settings, app.state.sessions = settings, OneSession(session)
    app.state.vault, app.state.usage_store = RefusingVault(), None

    # Not entered as a context manager, so the app's startup, which needs Redis, does not run.
    response = TestClient(app, base_url=f"https://127.0.0.1:{ADMIN_PORT}").post(
        "/api/keys/any/reissue",
        headers={CSRF_HEADER_NAME: "c", "Cookie": f"{SESSION_COOKIE_NAME}=s"},
    )

    assert (response.status_code, response.json()) == (409, REFUSAL)
