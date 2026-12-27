"""Which upstream response headers reach the client (#106): two retry delays, well formed only.

An OpenAI SDK retries a 408/409/429/5xx and waits what `retry-after-ms` or `retry-after` says.
The gateway passes those two on, and nothing else -- not `x-ratelimit-*`, which describes the
shared provider account rather than the caller's key, and not anything else the provider
sends. A value that is not a delay is dropped rather than repaired.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.provider import OpenAICompatibleProvider, forwarded_retry_headers


def _forwarded(*pairs: tuple[str, str]) -> dict[str, str]:
    return forwarded_retry_headers(httpx.Headers(list(pairs)))


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("retry-after", "7"),
        ("retry-after", "0"),
        ("Retry-After", "120"),
        ("retry-after", "Wed, 21 Oct 2026 07:28:00 GMT"),
        ("retry-after-ms", "1500"),
        ("RETRY-AFTER-MS", "0"),
    ],
)
def test_a_well_formed_retry_delay_is_passed_on_as_sent_under_its_lower_case_name(
    name: str, value: str
) -> None:
    assert _forwarded((name, value)) == {name.lower(): value}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("retry-after", "-1"),
        ("retry-after", "1.5"),
        ("retry-after", "7s"),
        ("retry-after", "soon"),
        ("retry-after", ""),
        ("retry-after", "+7"),
        ("retry-after", "1e3"),
        # Not IMF-fixdate (RFC 850 / asctime / numeric zone), and a date that does not exist.
        ("retry-after", "Wednesday, 21-Oct-26 07:28:00 GMT"),
        ("retry-after", "Wed Oct 21 07:28:00 2026"),
        ("retry-after", "Wed, 21 Oct 2026 07:28:00 +0000"),
        ("retry-after", "Sat, 31 Feb 2026 07:28:00 GMT"),
        ("retry-after-ms", "1500.5"),
        ("retry-after-ms", "-5"),
        ("retry-after-ms", "Wed, 21 Oct 2026 07:28:00 GMT"),
        ("retry-after-ms", "inf"),
    ],
)
def test_a_malformed_retry_delay_is_dropped(name: str, value: str) -> None:
    assert _forwarded((name, value)) == {}


def test_a_repeated_retry_header_is_dropped_rather_than_one_value_picked() -> None:
    # httpx joins repeats with ", "; neither value is the delay, so neither goes on.
    assert _forwarded(("retry-after", "7"), ("retry-after", "9")) == {}


def test_the_two_retry_headers_are_judged_separately() -> None:
    assert _forwarded(("retry-after", "7"), ("retry-after-ms", "nope")) == {"retry-after": "7"}
    assert _forwarded(("retry-after", "nope"), ("retry-after-ms", "250")) == {
        "retry-after-ms": "250"
    }


def test_no_other_upstream_header_is_passed_on() -> None:
    upstream = [
        ("retry-after", "7"),
        ("x-ratelimit-limit-requests", "100"),
        ("x-ratelimit-remaining-requests", "0"),
        ("x-ratelimit-reset-requests", "1s"),
        ("x-request-id", "upstream-request-id"),
        ("openai-organization", "upstream-org"),
        ("openai-processing-ms", "12"),
        ("set-cookie", "session=upstream"),
        ("server", "upstream-server"),
        ("apim-request-id", "upstream-apim"),
    ]

    assert _forwarded(*upstream) == {"retry-after": "7"}


def test_provider_result_carries_the_forwarded_headers_on_any_status() -> None:
    sent = [("retry-after", "7"), ("x-ratelimit-remaining-requests", "0")]

    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"type": "rate_limit"}}, headers=sent)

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

        assert result.status_code == 429
        assert result.headers == {"retry-after": "7"}

    asyncio.run(main())
