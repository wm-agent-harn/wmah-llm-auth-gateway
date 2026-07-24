from __future__ import annotations

from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _validate_redis_url(value: str) -> None:
    parsed = urlparse(value)
    if parsed.scheme not in {"redis", "rediss"} or not parsed.netloc:
        raise ValueError("redis URL must be an absolute redis(s) URL")


class Settings(BaseSettings):
    """Environment-only runtime settings.

    Dotenv loading is disabled both in model_config and in load_settings().
    """

    provider_base_url: str = Field(min_length=1)
    provider_api_key: str = Field(min_length=1)
    # HA-aware Redis target. LAG_REDIS_CANDIDATES (whitespace-separated) is the source of
    # truth for the standalone node set — the app probes ROLE and connects to the one
    # master, re-resolving on failover (see redis_master.py). LAG_REDIS_URL stays the
    # single-node/dev value and the fallback when no candidate list is injected; exactly one
    # of the two must resolve (validated below).
    redis_url: str = Field(default="")
    redis_candidates: str = Field(default="")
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
        if value:
            _validate_redis_url(value)
        return value

    @model_validator(mode="after")
    def validate_redis_target(self) -> "Settings":
        candidates = self.redis_candidate_list
        if not candidates:
            raise ValueError(
                "a Redis target is required: set LAG_REDIS_CANDIDATES "
                "(whitespace-separated redis URLs) or LAG_REDIS_URL"
            )
        for url in candidates:
            _validate_redis_url(url)
        return self

    @property
    def redis_candidate_list(self) -> tuple[str, ...]:
        """Ordered, de-duplicated Redis candidates the app probes for the master.

        LAG_REDIS_CANDIDATES (whitespace-separated) wins; otherwise the single
        LAG_REDIS_URL. Split on whitespace, never comma: a redis URL password may legally
        contain a comma but never unencoded whitespace — the same convention the vault uses
        for WM_RUNTIME_VAULT_REDIS_URL, the value that injects this list.
        """
        raw = self.redis_candidates.split()
        if not raw and self.redis_url:
            raw = [self.redis_url]
        seen: set[str] = set()
        ordered: list[str] = []
        for url in raw:
            if url not in seen:
                seen.add(url)
                ordered.append(url)
        return tuple(ordered)

    @field_validator("redis_key_prefix")
    @classmethod
    def validate_key_prefix(cls, value: str) -> str:
        if any(char.isspace() for char in value) or ":" in value:
            raise ValueError("redis_key_prefix must not contain whitespace or ':'")
        return value


def load_settings() -> Settings:
    return Settings(_env_file=None)
