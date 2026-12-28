"""Calls to the real Claude API through the gateway (#128). They cost money and need a key:
docs/operations/secret-boundary-and-e2e.md says how to give it one."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.app import create_app
from llm_auth_gateway.config import ProviderSettings
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE
from tests.conftest import (
    UNUSED_PROVIDER_BASE_URL,
    admin_headers,
    gateway_headers,
    issue_gateway_secret,
    make_settings,
    usage_events,
)

CLAUDE = "anthropic"

Ask = Callable[..., dict[str, Any]]


@pytest.fixture
def ask(redis_url: str, redis_key_prefix: str) -> Iterator[Ask]:
    """Sends a chat completions request to a gateway connected to Claude and returns the answer,
    which has to be a 200 and recorded as one."""
    base_url = os.environ.get("LAG_E2E_ANTHROPIC_BASE_URL")
    api_key = os.environ.get("LAG_E2E_ANTHROPIC_API_KEY")
    model = os.environ.get("LAG_E2E_ANTHROPIC_MODEL")
    if not base_url or not api_key or not model:
        pytest.skip(
            "BLOCKED: set LAG_E2E_ANTHROPIC_BASE_URL, LAG_E2E_ANTHROPIC_API_KEY, and "
            "LAG_E2E_ANTHROPIC_MODEL for calls to the real Claude API"
        )

    settings = make_settings(
        redis_url=redis_url,
        redis_key_prefix=redis_key_prefix,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
        more_providers={
            CLAUDE: ProviderSettings(kind="anthropic", base_url=base_url, api_key=api_key)
        },
        # Thinking takes its time.
        upstream_timeout_seconds=300,
    )
    with TestClient(create_app(settings)) as client:
        added = client.post(
            "/admin/models",
            headers=admin_headers(),
            json={"name": model, "provider": CLAUDE, "provider_model": model},
        )
        assert added.status_code == 201, added.text
        secret = issue_gateway_secret(client)["secret"]

        def send(**body: Any) -> dict[str, Any]:
            response = client.post(
                CHAT_COMPLETIONS_ROUTE,
                headers=gateway_headers(secret),
                json={"model": model} | body,
            )
            assert response.status_code == 200, response.text
            answer = response.json()
            outcome = usage_events(client)[-1]
            assert outcome["correlation_id"] == response.headers["x-request-id"]
            assert (outcome["result"], outcome["provider"]) == ("success", CLAUDE)
            assert outcome["error_category"] is None, "the answer is not a complete one"
            assert outcome["provider_usage"] == answer["usage"]
            return answer

        yield send


def test_real_claude_answers_with_text(ask: Ask) -> None:
    answer = ask(messages=[{"role": "user", "content": "Respond with one short word."}])

    [choice] = answer["choices"]
    assert choice["finish_reason"] == "stop"
    assert choice["message"]["content"].strip()
    assert answer["usage"]["prompt_tokens"] >= 1
    assert answer["usage"]["completion_tokens"] >= 1


def _tool(name: str, description: str, parameter: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {parameter: {"type": "string"}},
                "required": [parameter],
            },
        },
    }


# Made up, and the second needs what the first one answers: Claude cannot know either, nor ask for
# both at once.
TOOLS = [
    _tool("warehouse_of", "The code of the warehouse that keeps a product.", "product"),
    _tool("stock_in", "How many boxes a warehouse has, by its code.", "warehouse_code"),
]
RESULTS = {"warehouse_of": "The code is WH-7731.", "stock_in": "There are 482 boxes."}


def test_real_claude_takes_back_a_conversation_with_tools(ask: Ask) -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Use the tools for every question about stock."}
    ]

    def question(text: str) -> tuple[int, str]:
        """How often Claude called tools for it, and what it said in the end."""
        messages.append({"role": "user", "content": text})
        for called in range(8):
            message = ask(messages=messages, tools=TOOLS)["choices"][0]["message"]
            messages.append(message)
            if "tool_calls" not in message:
                return called, message["content"]
            messages.extend(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": RESULTS[call["function"]["name"]],
                }
                for call in message["tool_calls"]
            )
        raise AssertionError("Claude went on calling tools")

    called, said = question("How many boxes are in the warehouse that keeps blue lamps?")
    assert called >= 2
    assert "482" in said
    _, said = question("And in the one that keeps red lamps? Look it up as well.")
    assert "482" in said
    # Without any, the API had nothing to compare with the conversation it came back in.
    assert any("reasoning_details" in message for message in messages), (
        "this model wrote no thinking, so its way back is not tested: run it again, or with a "
        "model that thinks without being asked to"
    )


def test_real_claude_keeps_to_a_json_schema(ask: Ask) -> None:
    schema = {
        "type": "object",
        "properties": {"color": {"type": "string"}, "warm": {"type": "boolean"}},
        "required": ["color", "warm"],
        "additionalProperties": False,
    }

    answer = ask(
        messages=[{"role": "user", "content": "Name a color and say whether it is a warm one."}],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "color", "schema": schema, "strict": True},
        },
    )

    said = json.loads(answer["choices"][0]["message"]["content"])
    assert said.keys() == {"color", "warm"}
    assert isinstance(said["color"], str) and isinstance(said["warm"], bool)
