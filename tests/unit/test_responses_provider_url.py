from __future__ import annotations

from llm_auth_gateway.provider import (
    CHAT_COMPLETIONS_ROUTE,
    RESPONSES_ROUTE,
    chat_completions_url,
    provider_url,
)


def test_provider_url_passthrough_branch_appends_responses_route() -> None:
    base = "https://resource-name.openai.azure.com/openai"
    assert provider_url(base, RESPONSES_ROUTE) == (
        "https://resource-name.openai.azure.com/openai/v1/responses"
    )


def test_provider_url_prefix_strip_branch_avoids_double_v1_for_responses() -> None:
    base = "https://provider.example.com/v1"
    assert provider_url(base, RESPONSES_ROUTE) == "https://provider.example.com/v1/responses"


def test_provider_url_passthrough_branch_appends_chat_completions_route() -> None:
    base = "https://resource-name.openai.azure.com/openai"
    assert provider_url(base, CHAT_COMPLETIONS_ROUTE) == f"{base}{CHAT_COMPLETIONS_ROUTE}"


def test_provider_url_prefix_strip_branch_avoids_double_v1_for_chat_completions() -> None:
    base = "https://provider.example.com/v1"
    assert provider_url(base, CHAT_COMPLETIONS_ROUTE) == f"https://provider.example.com{CHAT_COMPLETIONS_ROUTE}"


def test_chat_completions_url_wraps_provider_url_for_passthrough_base() -> None:
    base = "https://resource-name.openai.azure.com/openai"
    assert chat_completions_url(base) == provider_url(base, CHAT_COMPLETIONS_ROUTE)


def test_chat_completions_url_wraps_provider_url_for_prefix_strip_base() -> None:
    base = "https://provider.example.com/v1"
    assert chat_completions_url(base) == provider_url(base, CHAT_COMPLETIONS_ROUTE)
