from __future__ import annotations

import inspect

from llm_auth_gateway import auth as auth_module
from tests.conftest import SENTINEL_ADMIN_TOKEN


def test_admin_auth_failure_does_not_reveal_token(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.get(
        "/admin/secrets",
        headers={"Authorization": f"Bearer {SENTINEL_ADMIN_TOKEN}-wrong"},
    )

    assert response.status_code == 401
    assert SENTINEL_ADMIN_TOKEN not in response.text


def test_admin_auth_uses_constant_time_compare_path() -> None:
    source = inspect.getsource(auth_module.verify_admin_bearer)
    assert "compare_digest" in source
