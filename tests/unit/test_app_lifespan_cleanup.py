from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import llm_auth_gateway.app as app_module
from llm_auth_gateway.config import Settings


class _FakeRedisClient:
    def __init__(self) -> None:
        self.closed = False

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        self.closed = True


class _FakeHttpClient:
    def __init__(self) -> None:
        self.closed = False
        self.headers = {}

    async def aclose(self) -> None:
        self.closed = True


def test_lifespan_closes_initialized_clients_when_startup_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    redis_client = _FakeRedisClient()
    http_client = _FakeHttpClient()

    monkeypatch.setattr(app_module, "default_redis_client_factory", lambda *_args, **_kwargs: redis_client)
    monkeypatch.setattr(app_module.httpx, "AsyncClient", lambda **_kwargs: http_client)
    monkeypatch.setattr(app_module, "RedisVault", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")))

    settings = Settings(
        provider_base_url="http://127.0.0.1:18080",
        provider_api_key="provider-key-for-startup-test",
        redis_url="redis://127.0.0.1:6379/0",
        secret_pepper="pepper-for-startup-test",
        admin_token="admin-token-for-startup-test",
        upstream_timeout_seconds=1,
        console_allowed_origins="https://testserver",
        redis_key_prefix="lagtest",
    )

    with pytest.raises(RuntimeError, match="boom"):
        with TestClient(app_module.create_app(settings)):
            pass

    assert http_client.closed is True
    assert redis_client.closed is True
