from __future__ import annotations

import pytest
from pydantic import ValidationError

from llm_auth_gateway.config import Settings


def _settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "provider_base_url": "http://provider.local",
        "provider_api_key": "provider-key",
        "secret_pepper": "pepper-sentinel-value",
        "admin_token": "admin-token-sentinel-value",
        "upstream_timeout_seconds": 1.0,
        "console_allowed_origins": "https://console.local:28000",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_single_url_back_compat() -> None:
    settings = _settings(redis_url="redis://h:6379/0")
    assert settings.redis_candidate_list == ("redis://h:6379/0",)


def test_candidates_win_and_are_deduped_in_order() -> None:
    settings = _settings(
        redis_candidates="redis://a:1  redis://b:2 redis://a:1",
        redis_url="redis://z:9",
    )
    assert settings.redis_candidate_list == ("redis://a:1", "redis://b:2")


def test_candidates_split_on_whitespace_not_comma() -> None:
    # A redis password may legally contain a comma, so the list is whitespace-separated.
    settings = _settings(
        redis_candidates="redis://:pw,with,commas@a:1 redis://b:2",
    )
    assert settings.redis_candidate_list == (
        "redis://:pw,with,commas@a:1",
        "redis://b:2",
    )


def test_requires_a_redis_target() -> None:
    with pytest.raises(ValidationError):
        _settings()


def test_rejects_non_redis_scheme() -> None:
    with pytest.raises(ValidationError):
        _settings(redis_candidates="http://a:1")
