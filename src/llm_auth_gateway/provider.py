from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from llm_auth_gateway.config import Settings
from llm_auth_gateway.logging import redact_text


CHAT_COMPLETIONS_ROUTE = "/v1/chat/completions"
RESPONSES_ROUTE = "/v1/responses"


@dataclass(frozen=True)
class ProviderResult:
    status_code: int
    body: dict[str, Any]
    usage: dict[str, Any] | None


class ProviderFailure(Exception):
    def __init__(self, category: str, status_code: int) -> None:
        self.category = category
        self.status_code = status_code
        super().__init__(category)


def sanitize_provider_json(value: Any, *, settings: Settings) -> Any:
    secrets = [
        settings.provider_api_key,
        settings.admin_token,
        settings.secret_pepper,
    ]
    if isinstance(value, str):
        return redact_text(value, secrets=secrets)
    if isinstance(value, list):
        return [sanitize_provider_json(item, settings=settings) for item in value]
    if isinstance(value, dict):
        return {
            str(key): sanitize_provider_json(item, settings=settings)
            for key, item in value.items()
        }
    return value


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
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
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
        try:
            response = await self._client.post(
                provider_url(self._settings.provider_base_url, route),
                json=body,
                headers=build_provider_headers(
                    provider_api_key=self._settings.provider_api_key,
                    correlation_id=correlation_id,
                ),
                timeout=httpx.Timeout(self._settings.upstream_timeout_seconds),
            )
        except httpx.TimeoutException as exc:
            raise ProviderFailure("upstream_timeout", 504) from exc
        except httpx.RequestError as exc:
            raise ProviderFailure("upstream_network_error", 502) from exc

        try:
            response_body = sanitize_provider_json(response.json(), settings=self._settings)
        except ValueError:
            response_body = {"error": {"type": "invalid_provider_json"}}

        if not isinstance(response_body, dict):
            response_body = {"error": {"type": "invalid_provider_json"}}

        usage = response_body.get("usage")
        if not isinstance(usage, dict):
            usage = None
        return ProviderResult(
            status_code=response.status_code,
            body=response_body,
            usage=usage,
        )
