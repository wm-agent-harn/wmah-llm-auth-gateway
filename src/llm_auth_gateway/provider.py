from __future__ import annotations

import email.utils
import re
from dataclasses import dataclass, field
from typing import Any

import httpx

from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.logging import redact_gateway_secrets
from llm_auth_gateway.openai_errors import (
    INVALID_PROVIDER_JSON,
    UPSTREAM_NETWORK_ERROR,
    UPSTREAM_TIMEOUT,
    openai_error_body,
)
from llm_auth_gateway.wire_json import read_json, write_json


CHAT_COMPLETIONS_ROUTE = "/v1/chat/completions"
RESPONSES_ROUTE = "/v1/responses"

# An answer may take minutes, a connection may not; openai-python waits as long for its own. httpx
# applies it to the TCP connection and to the TLS handshake, each by itself.
CONNECT_TIMEOUT_SECONDS = 5.0

# The only upstream response headers the client receives (#106): the two delays an OpenAI SDK
# waits before retrying a 408/409/429/5xx. Nothing else is passed on -- not x-ratelimit-*,
# which describes the shared provider account rather than the caller's gateway key.
RETRY_AFTER_HEADER = "retry-after"
RETRY_AFTER_MS_HEADER = "retry-after-ms"
# delay-seconds (RFC 9110 §10.2.3) and the millisecond form: a non-negative integer, ASCII
# digits only.
_DELAY_DIGITS = re.compile(r"[0-9]+")
# IMF-fixdate, the HTTP-date form a sender must generate (RFC 9110 §5.6.7).
_IMF_FIXDATE = re.compile(
    r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun), [0-9]{2} "
    r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [0-9]{4} "
    r"[0-9]{2}:[0-9]{2}:[0-9]{2} GMT"
)


@dataclass(frozen=True)
class ProviderResult:
    status_code: int
    body: dict[str, Any]
    usage: dict[str, Any] | None
    # Upstream headers to pass on to the client: forwarded_retry_headers(), nothing else.
    headers: dict[str, str] = field(default_factory=dict)


class ProviderFailure(Exception):
    def __init__(self, category: str, status_code: int) -> None:
        self.category = category
        self.status_code = status_code
        super().__init__(category)


def sanitize_provider_json(value: Any, *, settings: Settings) -> Any:
    secrets = settings.secret_values
    if isinstance(value, str):
        return redact_gateway_secrets(value, secrets=secrets)
    if isinstance(value, list):
        return [sanitize_provider_json(item, settings=settings) for item in value]
    if isinstance(value, dict):
        return {
            redact_gateway_secrets(str(key), secrets=secrets): sanitize_provider_json(
                item, settings=settings
            )
            for key, item in value.items()
        }
    return value


def _is_http_date(value: str) -> bool:
    if not _IMF_FIXDATE.fullmatch(value):
        return False
    try:
        email.utils.parsedate_to_datetime(value)
    except ValueError:
        # Shaped like a date, but not one (e.g. 31 Feb).
        return False
    return True


def forwarded_retry_headers(headers: httpx.Headers) -> dict[str, str]:
    """The upstream retry delays, each only when well formed; anything else is dropped.

    httpx joins repeated headers with ", ", so two values arrive as one and are refused.
    """
    forwarded: dict[str, str] = {}
    retry_after = headers.get(RETRY_AFTER_HEADER)
    if retry_after is not None and (
        _DELAY_DIGITS.fullmatch(retry_after) or _is_http_date(retry_after)
    ):
        forwarded[RETRY_AFTER_HEADER] = retry_after
    retry_after_ms = headers.get(RETRY_AFTER_MS_HEADER)
    if retry_after_ms is not None and _DELAY_DIGITS.fullmatch(retry_after_ms):
        forwarded[RETRY_AFTER_MS_HEADER] = retry_after_ms
    return forwarded


def is_streaming_requested(body: dict[str, Any]) -> bool:
    return body.get("stream") is True


def provider_url(provider_base_url: str, route: str) -> str:
    base = provider_base_url.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}{route.removeprefix('/v1')}"
    return f"{base}{route}"


def chat_completions_url(provider_base_url: str) -> str:
    return provider_url(provider_base_url, CHAT_COMPLETIONS_ROUTE)


def build_provider_headers(*, provider_api_key: str, correlation_id: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {provider_api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Request-ID": correlation_id,
    }


class OpenAICompatibleProvider:
    def __init__(
        self,
        settings: Settings,
        provider_settings: ProviderSettings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._provider_settings = provider_settings
        self._client = client or httpx.AsyncClient(headers={})
        self._client.headers.clear()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def chat_completions(
        self,
        *,
        body: dict[str, Any],
        correlation_id: str,
    ) -> ProviderResult:
        return await self.proxy_json(
            route=CHAT_COMPLETIONS_ROUTE,
            body=body,
            correlation_id=correlation_id,
        )

    async def proxy_json(
        self,
        *,
        route: str,
        body: dict[str, Any],
        correlation_id: str,
    ) -> ProviderResult:
        timeout = self._settings.upstream_timeout_seconds
        try:
            response = await self._client.post(
                provider_url(self._provider_settings.base_url, route),
                content=write_json(body),
                headers=build_provider_headers(
                    provider_api_key=self._provider_settings.api_key,
                    correlation_id=correlation_id,
                ),
                timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT_SECONDS, timeout)),
            )
        except httpx.ConnectTimeout as exc:
            raise ProviderFailure(UPSTREAM_NETWORK_ERROR, 502) from exc
        except httpx.TimeoutException as exc:
            raise ProviderFailure(UPSTREAM_TIMEOUT, 504) from exc
        except httpx.RequestError as exc:
            raise ProviderFailure(UPSTREAM_NETWORK_ERROR, 502) from exc

        try:
            response_body = sanitize_provider_json(
                read_json(response.content), settings=self._settings
            )
        except (ValueError, RecursionError):
            # The latter from sanitize_provider_json, which gives up at a nesting read_json reads.
            response_body = openai_error_body(INVALID_PROVIDER_JSON, correlation_id)

        if not isinstance(response_body, dict):
            response_body = openai_error_body(INVALID_PROVIDER_JSON, correlation_id)

        usage = response_body.get("usage")
        if not isinstance(usage, dict):
            usage = None
        return ProviderResult(
            status_code=response.status_code,
            body=response_body,
            usage=usage,
            headers=forwarded_retry_headers(response.headers),
        )
