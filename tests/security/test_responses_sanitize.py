from __future__ import annotations

import json

from llm_auth_gateway.config import Settings
from llm_auth_gateway.provider import sanitize_provider_json
from tests.conftest import SENTINEL_ADMIN_TOKEN, SENTINEL_PEPPER, SENTINEL_PROVIDER_KEY


def _settings() -> Settings:
    return Settings(
        provider_base_url="http://upstream.invalid",
        provider_api_key=SENTINEL_PROVIDER_KEY,
        redis_url="redis://localhost:6379/0",
        secret_pepper=SENTINEL_PEPPER,
        admin_token=SENTINEL_ADMIN_TOKEN,
        upstream_timeout_seconds=1.0,
        redis_key_prefix="lagtest",
    )


def _responses_fixture() -> dict[str, object]:
    return {
        "id": "resp_123",
        "object": "response",
        "model": "placeholder-model",
        "output": [
            {
                "type": "reasoning",
                "summary": [
                    {"type": "summary_text", "text": f"thinking about {SENTINEL_PROVIDER_KEY}"}
                ],
            },
            {
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "output_text",
                        "text": f"leaked {SENTINEL_ADMIN_TOKEN}",
                        "annotations": [],
                    }
                ],
            },
            {
                "type": "function_call",
                "name": "run",
                "arguments": json.dumps({"cmd": SENTINEL_PEPPER}),
                "call_id": "call_1",
            },
        ],
        "usage": {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
    }


def test_sanitize_provider_json_redacts_secrets_across_responses_shaped_payload() -> None:
    settings = _settings()
    fixture = _responses_fixture()

    sanitized = sanitize_provider_json(fixture, settings=settings)

    dumped = json.dumps(sanitized)
    assert SENTINEL_PROVIDER_KEY not in dumped
    assert SENTINEL_ADMIN_TOKEN not in dumped
    assert SENTINEL_PEPPER not in dumped

    output = sanitized["output"]
    reasoning_text = output[0]["summary"][0]["text"]
    assert "[REDACTED]" in reasoning_text
    assert reasoning_text == "thinking about [REDACTED]"

    message_text = output[1]["content"][0]["text"]
    assert "[REDACTED]" in message_text
    assert message_text == "leaked [REDACTED]"
    assert output[1]["content"][0]["annotations"] == []

    arguments = output[2]["arguments"]
    assert isinstance(arguments, str)
    assert "[REDACTED]" in arguments
    assert SENTINEL_PEPPER not in arguments

    assert sanitized["id"] == "resp_123"
    assert sanitized["object"] == "response"
    assert sanitized["model"] == "placeholder-model"
    assert sanitized["usage"] == {"input_tokens": 3, "output_tokens": 5, "total_tokens": 8}
    assert output[0]["type"] == "reasoning"
    assert output[1]["type"] == "message"
    assert output[1]["role"] == "assistant"
    assert output[2]["type"] == "function_call"
    assert output[2]["name"] == "run"
    assert output[2]["call_id"] == "call_1"
