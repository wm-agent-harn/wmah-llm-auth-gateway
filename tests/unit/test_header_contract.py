from __future__ import annotations

from llm_auth_gateway.provider import build_provider_headers


def test_provider_header_builder_emits_only_gateway_generated_headers() -> None:
    headers = build_provider_headers(
        provider_api_key="provider-secret",
        correlation_id="correlation-123",
    )

    assert headers == {
        "Authorization": "Bearer provider-secret",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Request-ID": "correlation-123",
    }
