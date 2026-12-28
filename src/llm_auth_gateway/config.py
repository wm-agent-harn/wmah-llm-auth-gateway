from __future__ import annotations

import re
from functools import cached_property
from typing import Annotated, Literal
from urllib.parse import ParseResult, urlparse

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from llm_auth_gateway.model_table import ModelName


def _parse_url(value: str) -> ParseResult | None:
    """`value` split into its parts, or None where urllib refuses it.

    urllib's refusals repeat part of the URL, which can be a password, and pydantic would print
    them as the reason the start was refused.
    """
    try:
        parsed = urlparse(value)
        # Checked by urllib only when read. A password with an unencoded "/" ends the host part
        # early and is what gets read as the port.
        _ = parsed.port
    except ValueError:
        return None
    return parsed


def _validate_redis_url(value: str) -> None:
    parsed = _parse_url(value)
    if parsed is None or parsed.scheme not in {"redis", "rediss"} or not parsed.netloc:
        raise ValueError("redis URL must be an absolute redis(s) URL")


def resolve_redis_candidates(candidates: str, url: str) -> tuple[str, ...]:
    """Ordered, de-duplicated Redis candidates to probe for the master.

    The candidate list (whitespace-separated) wins; otherwise the single URL. Split on
    whitespace, never comma: a redis URL password may legally contain a comma but never
    unencoded whitespace -- the same convention the vault uses for
    WM_RUNTIME_VAULT_REDIS_URL, the value that injects this list. Shared with the admin
    app (#64), which reaches the same Redis.
    """
    raw = candidates.split()
    if not raw and url:
        raw = [url]
    seen: set[str] = set()
    ordered: list[str] = []
    for candidate in raw:
        if candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    return tuple(ordered)


def validate_redis_target(
    candidates: tuple[str, ...], *, candidates_env: str, url_env: str
) -> None:
    if not candidates:
        raise ValueError(
            f"a Redis target is required: set {candidates_env} "
            f"(whitespace-separated redis URLs) or {url_env}"
        )
    for url in candidates:
        _validate_redis_url(url)


def validate_key_prefix(value: str) -> str:
    if any(char.isspace() for char in value) or ":" in value:
        raise ValueError("redis_key_prefix must not contain whitespace or ':'")
    return value


# The <NAME> of LAG_PROVIDERS__<NAME>__..., lowercased by pydantic-settings.
ProviderName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]

# "!" to "~" without the double quote and the backslash.
_PROVIDER_KEY_PATTERN = re.compile(r"[!#-\[\]-~]{16,}")
_MODEL_NAME = TypeAdapter(ModelName)


class ProviderSettings(BaseModel):
    """One provider's URL, the key it is called with and the API it has.

    One frozen object, so that a request cannot take them from different providers.
    """

    # Stated rather than told from the name or the URL: a proxy in front has any URL, and two keys
    # of one provider need two names.
    kind: Literal["openai-compatible", "anthropic"] = "openai-compatible"
    base_url: str
    api_key: str = Field(repr=False)

    model_config = ConfigDict(frozen=True, extra="forbid")

    @field_validator("base_url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parsed = _parse_url(value)
        if parsed is None or parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("base_url must be an absolute http(s) URL")
        return value.rstrip("/")

    @field_validator("api_key")
    @classmethod
    def validate_api_key(cls, value: str) -> str:
        # Every provider's key is masked in every provider's answers by plain text replacement
        # (provider.py), so a short one would damage them: with the key "none", {"level": "none"}
        # reaches the caller as {"level": "[REDACTED]"}. A quote or a backslash is escaped in JSON
        # that an answer holds as text, so a key with one would not be found there.
        if not _PROVIDER_KEY_PATTERN.fullmatch(value):
            raise ValueError(
                "api_key must be at least 16 printable ASCII characters without spaces, \" or \\"
            )
        return value


class Settings(BaseSettings):
    """Environment-only runtime settings.

    Dotenv loading is disabled both in model_config and in load_settings().
    """

    # Any number of providers, each from its own variables: LAG_PROVIDERS__<NAME>__BASE_URL and
    # LAG_PROVIDERS__<NAME>__API_KEY (#127), and LAG_PROVIDERS__<NAME>__KIND for one that is not
    # OpenAI-compatible (#128).
    providers: dict[ProviderName, ProviderSettings] = Field(min_length=1)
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
    # Origins the console's own page is served from, whitespace-separated. Required, and
    # required to be non-empty: the check it feeds refuses every state-changing console
    # request whose Origin is not one of these, so a default would be a guard that switches
    # itself off wherever nobody configured it. The cookie is SameSite=Strict, and that is
    # scoped to scheme + registrable domain -- it does not distinguish port, so a sibling
    # app on the same host is same-site to the console. Comparing Origin exactly, port
    # included, is the part SameSite cannot do.
    console_allowed_origins: str = Field(min_length=1)
    # Model names, whitespace-separated like the origins above, that a start puts into an empty
    # model table while exactly one provider is connected (app.py). It moves a deployment from
    # before the table (#127), whose callers send the provider's own names; models are added in
    # the table otherwise.
    models: str = Field(default="")

    model_config = SettingsConfigDict(
        env_prefix="LAG_",
        env_nested_delimiter="__",
        env_file=None,
        extra="ignore",
        case_sensitive=False,
        # secret_values is worked out once.
        frozen=True,
        # A refused start prints the validation error, which otherwise repeats the inputs: the
        # provider keys, the pepper and the admin token among them.
        hide_input_in_errors=True,
    )

    @cached_property
    def secret_values(self) -> tuple[str, ...]:
        """What must appear in no log line and no answer: every provider's key, the admin token
        and the pepper.

        Longest first: they are masked one after another, and masking one that another begins
        with would leave the rest of that other one readable.
        """
        values = [provider.api_key for provider in self.providers.values()]
        return tuple(sorted([*values, self.admin_token, self.secret_pepper], key=len, reverse=True))

    @model_validator(mode="after")
    def validate_redis_target(self) -> "Settings":
        validate_redis_target(
            self.redis_candidate_list,
            candidates_env="LAG_REDIS_CANDIDATES",
            url_env="LAG_REDIS_URL",
        )
        return self

    @property
    def redis_candidate_list(self) -> tuple[str, ...]:
        """Ordered, de-duplicated Redis candidates the app probes for the master.

        LAG_REDIS_CANDIDATES wins; otherwise the single LAG_REDIS_URL. See
        resolve_redis_candidates.
        """
        return resolve_redis_candidates(self.redis_candidates, self.redis_url)

    @field_validator("console_allowed_origins")
    @classmethod
    def validate_console_origins(cls, value: str) -> str:
        origins = value.split()
        normalized: list[str] = []
        if not origins:
            raise ValueError(
                "console_allowed_origins must name at least one origin "
                "(whitespace-separated, e.g. 'https://console.example:28000')"
            )
        # An origin is refused by its position, not repeated: one with credentials holds a
        # password.
        for position, origin in enumerate(origins, start=1):
            parsed = _parse_url(origin)
            if parsed is None or parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(
                    f"origin {position} is not an absolute http(s) origin"
                )
            # An Origin header carries scheme://host[:port] and nothing else, so anything
            # past the authority would compare equal to no browser value that ever arrives
            # -- a rule that silently refuses everything rather than refusing what it names.
            if parsed.path or parsed.query or parsed.fragment or parsed.username:
                raise ValueError(
                    f"origin {position} must be scheme://host[:port] with no path, query, or "
                    "credentials -- an Origin header never carries them"
                )
            # Store what was inspected, not what was typed. The two come apart in ways that
            # read as harmless and are not: `urlparse("https://h:1?").query` is the empty
            # string, so a trailing `?` clears every check above and stays in the value,
            # where it can equal no Origin a browser ever sends. Case is the same story from
            # the other side -- browsers serialize the host lowercase, so an uppercase entry
            # matches nothing. Both fail closed, which is the quiet kind: the gateway starts,
            # and the console refuses at the first sign-in.
            normalized.append(f"{parsed.scheme}://{parsed.netloc}".lower())
        return " ".join(normalized)

    @property
    def console_allowed_origin_set(self) -> frozenset[str]:
        return frozenset(self.console_allowed_origins.split())

    @field_validator("models")
    @classmethod
    def validate_models(cls, value: str) -> str:
        # Refused by its position, like an origin above: what is no model name may be a secret
        # pasted into the wrong variable.
        for position, name in enumerate(value.split(), start=1):
            try:
                _MODEL_NAME.validate_python(name)
            except ValidationError:
                raise ValueError(
                    f"LAG_MODELS: name {position} must be 1 to 200 printable ASCII characters"
                ) from None
        return value

    @property
    def listed_models(self) -> tuple[str, ...]:
        """LAG_MODELS in the order written, each name once."""
        return tuple(dict.fromkeys(self.models.split()))

    @field_validator("redis_key_prefix")
    @classmethod
    def validate_key_prefix(cls, value: str) -> str:
        return validate_key_prefix(value)


def load_settings() -> Settings:
    return Settings(_env_file=None)
