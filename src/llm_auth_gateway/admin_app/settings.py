"""Every setting of the admin app, read once from `LAG_ADMIN_*` environment variables (#64).

The admin app shares exactly three things with the gateway: the pepper (it issues keys),
the Redis target and the key prefix (it reads and writes the same records). It does not
take the provider key or the bearer admin token, and its sessions live in Redis, so there
is no session-signing key either. Anything required that is missing or unusable refuses
the start; a refusal names the variable, never its value.
"""

from __future__ import annotations

from pathlib import Path

import psycopg
from pydantic import Field, PrivateAttr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from llm_auth_gateway.admin_app.operators import (
    Operator,
    OperatorFormatError,
    parse_operators,
    probe_operators,
)
from llm_auth_gateway.config import (
    resolve_redis_candidates,
    validate_key_prefix,
    validate_redis_target,
)

ENV_PREFIX = "LAG_ADMIN_"
# Loopback only, and not configurable: nginx on the same host is the one way in.
BIND_HOST = "127.0.0.1"


class AdminAppSettings(BaseSettings):
    operators: str = Field(min_length=1, repr=False)
    secret_pepper: str = Field(min_length=16, repr=False)
    redis_url: str = Field(default="", repr=False)
    redis_candidates: str = Field(default="", repr=False)
    redis_key_prefix: str = Field(default="lag", min_length=1)
    database_url: str = Field(min_length=1, repr=False)
    ui_dist: Path
    # The port the app listens on. Also what the Host allow-list expects: nginx rewrites
    # Host to this loopback address, so a request naming anything else did not come
    # through it.
    port: int = Field(ge=1, le=65535)
    # One hour. This session can issue keys and offboard people.
    session_ttl_seconds: int = Field(default=60 * 60, gt=0)
    lockout_threshold: int = Field(default=50, ge=1)
    lockout_window_seconds: int = Field(default=15 * 60, gt=0)
    # Concurrent scrypt runs (sign-in checks, temporary-password hashes). Separate from the
    # gateway's own slots, so the host bound is the sum of the two -- see lag-admin-deploy.
    hash_slots: int = Field(default=2, ge=1)

    _operators: tuple[Operator, ...] = PrivateAttr(default=())

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=None,
        extra="ignore",
        case_sensitive=False,
    )

    @field_validator("redis_key_prefix")
    @classmethod
    def _key_prefix(cls, value: str) -> str:
        return validate_key_prefix(value)

    @field_validator("database_url")
    @classmethod
    def _dsn(cls, value: str) -> str:
        try:
            psycopg.conninfo.conninfo_to_dict(value)
        except psycopg.ProgrammingError:
            # `from None`: libpq's parse error quotes the text around the fault, which can
            # be the password.
            raise ValueError("database_url is not a valid PostgreSQL DSN") from None
        return value

    @field_validator("ui_dist")
    @classmethod
    def _ui_dist(cls, value: Path) -> Path:
        if not (value / "index.html").is_file():
            raise ValueError("ui_dist must be a built admin-ui directory holding index.html")
        return value

    @model_validator(mode="after")
    def _resolve(self) -> AdminAppSettings:
        validate_redis_target(
            self.redis_candidate_list,
            candidates_env=f"{ENV_PREFIX}REDIS_CANDIDATES",
            url_env=f"{ENV_PREFIX}REDIS_URL",
        )
        try:
            operators = parse_operators(self.operators)
            probe_operators(operators)
        except OperatorFormatError as exc:
            raise ValueError(f"{ENV_PREFIX}OPERATORS: {exc}") from None
        self._operators = operators
        return self

    @property
    def redis_candidate_list(self) -> tuple[str, ...]:
        return resolve_redis_candidates(self.redis_candidates, self.redis_url)

    @property
    def operator_list(self) -> tuple[Operator, ...]:
        return self._operators

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return frozenset({f"127.0.0.1:{self.port}", f"localhost:{self.port}"})


def load_admin_settings() -> AdminAppSettings:
    return AdminAppSettings(_env_file=None)
