from __future__ import annotations

import json

import pytest

from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.logging import redact_text
from llm_auth_gateway.provider import sanitize_provider_json
from tests.conftest import SENTINEL_ADMIN_TOKEN, SENTINEL_PEPPER, SENTINEL_PROVIDER_KEY

# What a model may write that has the shape of a credential and is none (#126). The log rules
# match every one of these; an answer has to arrive as the model wrote it.
CREDENTIAL_SHAPED_ANSWERS = [
    "def login(user: str, password: str) -> bool:",
    'password = os.environ["DB_PASSWORD"]',
    "Set-Cookie: theme=dark; Path=/",
    "curl -H 'Authorization: Bearer YOUR_TOKEN'",
    "Bearer YOUR_TOKEN",
]
# The same inside a string that is itself JSON, as tool-call arguments and JSON answers are.
CREDENTIAL_SHAPED_JSON = [
    '{"password": null}',
    '{"new_password": true, "user": "a"}',
    '{"password": "example"}',
    '{"type": "object", "properties": {"password": {"type": "string"}}}',
    '{"header": "Cookie: a=1", "n": 1}',
]


def _settings(**more_keys: str) -> Settings:
    return Settings(
        providers={
            name: ProviderSettings(base_url="http://upstream.invalid", api_key=api_key)
            for name, api_key in {"alpha": SENTINEL_PROVIDER_KEY, **more_keys}.items()
        },
        redis_url="redis://localhost:6379/0",
        secret_pepper=SENTINEL_PEPPER,
        admin_token=SENTINEL_ADMIN_TOKEN,
        upstream_timeout_seconds=1.0,
        console_allowed_origins="https://testserver",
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
    assert output[0]["summary"][0]["text"] == "thinking about [REDACTED]"

    assert output[1]["content"][0]["text"] == "leaked [REDACTED]"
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


@pytest.mark.parametrize("text", CREDENTIAL_SHAPED_ANSWERS + CREDENTIAL_SHAPED_JSON)
def test_sanitize_provider_json_leaves_credential_shaped_answers_as_written(text: str) -> None:
    # The contrast is the point: this text is masked in a log line and only there.
    assert redact_text(text) != text

    body = {
        "choices": [
            {
                "message": {
                    "content": text,
                    "tool_calls": [{"function": {"name": "run", "arguments": text}}],
                }
            }
        ],
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
            {"type": "function_call", "name": "run", "arguments": text},
        ],
    }

    assert sanitize_provider_json(body, settings=_settings()) == body


def test_sanitize_provider_json_still_masks_values_the_gateway_minted() -> None:
    arguments = json.dumps(
        {
            "key": "lag_sk_0123abcd_SecretPart-1",
            "session": "lag_cs_SessionPart-2",
            "password": "lag_tp_PasswordPart-3",
        }
    )

    sanitized = sanitize_provider_json({"arguments": arguments}, settings=_settings())

    assert json.loads(sanitized["arguments"]) == {
        "key": "lag_sk_[REDACTED]",
        "session": "lag_cs_[REDACTED]",
        "password": "lag_tp_[REDACTED]",
    }


def test_sanitize_provider_json_masks_a_key_that_begins_with_another_providers_key() -> None:
    longer = f"{SENTINEL_PROVIDER_KEY}-and-more"

    sanitized = sanitize_provider_json(
        {"text": f"{longer} {SENTINEL_PROVIDER_KEY}"}, settings=_settings(beta=longer)
    )

    assert sanitized == {"text": "[REDACTED] [REDACTED]"}


def test_sanitize_provider_json_masks_a_key_used_as_an_object_name() -> None:
    sanitized = sanitize_provider_json(
        {"echo": {SENTINEL_PROVIDER_KEY: 1}}, settings=_settings()
    )

    assert sanitized == {"echo": {"[REDACTED]": 1}}
