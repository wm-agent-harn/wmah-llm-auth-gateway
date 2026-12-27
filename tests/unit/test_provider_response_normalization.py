from __future__ import annotations

import asyncio

import httpx

from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.openai_errors import ERROR_MESSAGES
from llm_auth_gateway.provider import OpenAICompatibleProvider


def test_provider_non_dict_json_becomes_structured_error() -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"unexpected": True}])

    async def main() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider_settings = ProviderSettings(
            base_url="https://provider.example.com/v1", api_key="provider-key-123456"
        )
        provider = OpenAICompatibleProvider(
            Settings(
                providers={"alpha": provider_settings},
                redis_url="redis://localhost:6379/0",
                secret_pepper="pepper-sentinel-value-for-hmac",
                admin_token="admin-token-sentinel-value",
                upstream_timeout_seconds=2.0,
                console_allowed_origins="https://testserver",
                redis_key_prefix="lagtest",
            ),
            provider_settings,
            client=client,
        )
        try:
            result = await provider.chat_completions(
                body={"model": "gpt-test", "messages": []},
                correlation_id="corr-123",
            )
        finally:
            await provider.aclose()

        assert result.status_code == 200
        # The /v1 envelope (#106), under the request's own correlation id.
        assert result.body == {
            "error": {
                "message": ERROR_MESSAGES["invalid_provider_json"],
                "type": "invalid_provider_json",
                "param": None,
                "code": "invalid_provider_json",
                "correlation_id": "corr-123",
            }
        }
        assert result.usage is None

    asyncio.run(main())
