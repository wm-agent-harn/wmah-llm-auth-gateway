from __future__ import annotations

import asyncio

import httpx
import pytest

from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.provider import OpenAICompatibleProvider


@pytest.mark.parametrize(
    ("configured", "connect"), [(600.0, 5.0), (30.0, 5.0), (2.0, 2.0)], ids=str
)
def test_only_the_connection_is_waited_for_less_than_the_setting(
    configured: float, connect: float
) -> None:
    waited: list[dict[str, float]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        waited.append(request.extensions["timeout"])
        return httpx.Response(200, json={})

    async def main() -> None:
        provider_settings = ProviderSettings(
            base_url="https://provider.example.com/v1", api_key="provider-key-123456"
        )
        provider = OpenAICompatibleProvider(
            Settings(
                providers={"alpha": provider_settings},
                redis_url="redis://localhost:6379/0",
                secret_pepper="pepper-sentinel-value-for-hmac",
                admin_token="admin-token-sentinel-value",
                upstream_timeout_seconds=configured,
                console_allowed_origins="https://testserver",
                redis_key_prefix="lagtest",
            ),
            provider_settings,
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        try:
            await provider.chat_completions(body={}, correlation_id="corr-123")
        finally:
            await provider.aclose()

    asyncio.run(main())

    assert waited == [
        {"connect": connect, "read": configured, "write": configured, "pool": configured}
    ]
