from __future__ import annotations

from urllib.parse import urlparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-only runtime settings.

    Dotenv loading is disabled both in model_config and in load_settings().
    """

    provider_base_url: str = Field(min_length=1)
    provider_api_key: str = Field(min_length=1)
    redis_url: str = Field(min_length=1)
    secret_pepper: str = Field(min_length=16)
    admin_token: str = Field(min_length=16)
    upstream_timeout_seconds: float = Field(gt=0)
    redis_key_prefix: str = Field(default="lag", min_length=1)
    # How many scrypt hashes may run concurrently. Bounds the CPU/memory an unauthenticated
    # caller can consume on the console login and account routes — see HashSlots.
    console_hash_slots: int = Field(default=4, ge=1)
    console_session_ttl_seconds: int = Field(default=8 * 60 * 60, gt=0)
    # Fixed window anchored to the first failure, so a caller who keeps failing cannot
    # extend their own lockout. See console_sessions.RedisLoginLockout.
    console_lockout_threshold: int = Field(default=5, ge=1)
    console_lockout_global_threshold: int = Field(default=50, ge=1)
    console_lockout_window_seconds: int = Field(default=15 * 60, gt=0)

    model_config = SettingsConfigDict(
        env_prefix="LAG_",
        env_file=None,
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("provider_base_url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("provider_base_url must be an absolute http(s) URL")
        return value.rstrip("/")

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in {"redis", "rediss"} or not parsed.netloc:
            raise ValueError("redis_url must be an absolute redis(s) URL")
        return value

    @field_validator("redis_key_prefix")
    @classmethod
    def validate_key_prefix(cls, value: str) -> str:
        if any(char.isspace() for char in value) or ":" in value:
            raise ValueError("redis_key_prefix must not contain whitespace or ':'")
        return value


def load_settings() -> Settings:
    return Settings(_env_file=None)
