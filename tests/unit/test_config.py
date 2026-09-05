from __future__ import annotations

import pytest
from pydantic import ValidationError

from llm_auth_gateway.config import Settings, load_settings


REQUIRED_ENV = {
    "LAG_PROVIDER_BASE_URL": "http://127.0.0.1:18080",
    "LAG_PROVIDER_API_KEY": "provider-key-for-config-test",
    "LAG_REDIS_URL": "redis://127.0.0.1:6379/0",
    "LAG_SECRET_PEPPER": "pepper-for-config-test",
    "LAG_ADMIN_TOKEN": "admin-token-for-config-test",
    "LAG_UPSTREAM_TIMEOUT_SECONDS": "1.5",
    "LAG_CONSOLE_ALLOWED_ORIGINS": "https://console.local:28000",
}


def test_load_settings_reads_required_env_and_disables_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)

    settings = load_settings()

    assert settings.provider_base_url == REQUIRED_ENV["LAG_PROVIDER_BASE_URL"]
    assert settings.redis_url == REQUIRED_ENV["LAG_REDIS_URL"]
    assert settings.upstream_timeout_seconds == 1.5
    assert Settings.model_config["env_file"] is None


def test_missing_required_env_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValidationError):
        load_settings()


def test_invalid_urls_fail_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(
            provider_base_url="not-a-url",
            provider_api_key="provider-key",
            redis_url="redis://127.0.0.1:6379/0",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
        )

    with pytest.raises(ValidationError):
        Settings(
            provider_base_url="http://127.0.0.1:18080",
            provider_api_key="provider-key",
            redis_url="file:///tmp/redis.sock",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
        )
