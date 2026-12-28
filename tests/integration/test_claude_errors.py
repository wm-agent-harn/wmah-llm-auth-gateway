"""What a caller gets when the Messages API refuses, fails or does not answer (#128)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.claude_fake import error
from tests.conftest import SENTINEL_SECOND_PROVIDER_KEY, v1_error
from tests.integration.claude_harness import ClaudeGateway

HELLO = {"messages": [{"role": "user", "content": "hello"}]}
# From the documentation: "Fix a thinking block bound to a different conversation".
BOUND_ELSEWHERE = (
    "messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a "
    "different conversation. Remove the block, or set "
    '`thinking.block_binding.prefix_mismatch_behavior` to "drop_block".'
)


@pytest.mark.parametrize(
    ("status", "body", "told"),
    [
        (
            400,
            error("invalid_request_error", "messages: too many"),
            {"type": "invalid_request_error", "message": "messages: too many"},
        ),
        (
            404,
            error("not_found_error", "model: demo-claude-upstream"),
            {"type": "not_found_error", "message": "model: demo-claude-upstream"},
        ),
        (409, error("conflict_error", "Busy"), {"type": "conflict_error", "message": "Busy"}),
        (
            413,
            error("request_too_large", "Too large"),
            {"type": "request_too_large", "message": "Too large"},
        ),
        (
            429,
            error("rate_limit_error", "Later", error_code="enforced_spend_limit_reached"),
            {
                "type": "rate_limit_error",
                "message": "Later",
                "code": "enforced_spend_limit_reached",
            },
        ),
        (
            500,
            error("api_error", f"Failed with {SENTINEL_SECOND_PROVIDER_KEY}", other=1),
            {"type": "api_error", "message": "Failed with [REDACTED]"},
        ),
        (504, error("timeout_error", "Slow"), {"type": "timeout_error", "message": "Slow"}),
        (
            529,
            error("overloaded_error", "Overloaded"),
            {"type": "overloaded_error", "message": "Overloaded"},
        ),
        (413, b"<html>Too large</html>", None),
        (503, {"message": "busy"}, None),
        (500, {"error": "busy"}, None),
        (500, {"error": {"type": "api_error"}}, None),
    ],
    ids=[
        "400", "404", "409", "413", "429 with a code", "500", "504", "529",
        "no JSON", "no error", "error is no object", "error without a message",
    ],
)  # fmt: skip
def test_a_provider_error_arrives_in_the_v1_envelope(
    claude_gateway: ClaudeGateway,
    status: int,
    body: dict[str, Any] | bytes,
    told: dict[str, str] | None,
) -> None:
    claude_gateway.claude.status, claude_gateway.claude.body = status, body

    response = claude_gateway.post(HELLO)

    assert response.status_code == status
    request_id = response.headers["x-request-id"]
    expected = v1_error("invalid_provider_json", request_id)
    if told is not None:
        expected = {"code": told["type"], "param": None, "correlation_id": request_id} | told
    assert response.json() == {"error": expected}
    outcome = claude_gateway.recorded(response)
    assert outcome["result"] == "provider_error"
    assert outcome["http_status"] == outcome["provider_status_code"] == status
    assert outcome["error_category"] == (told or {}).get("code")


@pytest.mark.parametrize(
    ("status", "error_code", "recorded"),
    [
        (400, "image_dimensions_too_large", "image_dimensions_too_large"),
        (429, "a_9z" * 16, "a_9z" * 16),
        # Not the shape of a name: it still goes to the caller, not into an event.
        (429, "x" * 65, None),
        (429, "Some words", None),
        (429, "", None),
        (429, 7, None),
        # The gateway's own reading of an error stays.
        (402, "enforced_spend_limit_reached", "upstream_auth_error"),
    ],
    ids=["a name", "as long as one can be", "too long", "words", "empty", "number", "own account"],
)
def test_the_providers_error_code_is_recorded_when_it_is_a_name(
    claude_gateway: ClaudeGateway, status: int, error_code: Any, recorded: str | None
) -> None:
    claude_gateway.claude.status = status
    claude_gateway.claude.body = error("rate_limit_error", "Later", error_code=error_code)

    response = claude_gateway.post(HELLO)

    assert claude_gateway.recorded(response)["error_category"] == recorded


@pytest.mark.parametrize("status", [401, 402, 403])
def test_a_refusal_of_the_gateways_own_account_is_not_the_callers(
    claude_gateway: ClaudeGateway, status: int
) -> None:
    claude_gateway.claude.status = status
    claude_gateway.claude.body = error("authentication_error", "the provider's own words")

    response = claude_gateway.post(HELLO)

    assert response.status_code == 502
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("upstream_auth_error", request_id)}
    assert response.headers["x-should-retry"] == "false"
    outcome = claude_gateway.recorded(response)
    assert outcome["error_category"] == "upstream_auth_error"
    assert (outcome["http_status"], outcome["provider_status_code"]) == (502, status)


def test_only_the_bound_block_error_is_reworded(claude_gateway: ClaudeGateway) -> None:
    claude_gateway.claude.status = 400
    claude_gateway.claude.body = error(
        "invalid_request_error", BOUND_ELSEWHERE, error_code="some_code"
    )

    response = claude_gateway.post(HELLO)

    assert response.status_code == 400
    request_id = response.headers["x-request-id"]
    assert response.json() == {"error": v1_error("reasoning_details_rejected", request_id)}
    outcome = claude_gateway.recorded(response)
    assert outcome["error_category"] == "reasoning_details_rejected"
    assert outcome["result"] == "provider_error"
    assert outcome["http_status"] == outcome["provider_status_code"] == 400

    other = "messages.1.content.0: Invalid `signature` in `thinking` block"
    claude_gateway.claude.body = error("invalid_request_error", other)
    response = claude_gateway.post(HELLO)

    assert response.json()["error"]["message"] == other
    assert claude_gateway.recorded(response)["error_category"] is None


@pytest.mark.parametrize("status", [429, 529])
def test_retry_delays_are_forwarded_and_rate_limits_are_not(
    claude_gateway: ClaudeGateway, status: int
) -> None:
    claude_gateway.claude.status = status
    claude_gateway.claude.body = error("rate_limit_error", "Later")
    claude_gateway.claude.headers = [
        ("retry-after", "7"),
        ("anthropic-ratelimit-requests-remaining", "0"),
        ("anthropic-organization-id", "org-demo"),
        ("request-id", "req_demo"),
        ("x-should-retry", "true"),
    ]

    response = claude_gateway.post(HELLO)

    assert response.status_code == status
    assert response.headers["retry-after"] == "7"
    assert set(response.headers) == {
        "content-length", "content-type", "retry-after", "x-request-id",
    }  # fmt: skip


@pytest.mark.parametrize(
    ("trouble", "status", "error_type"),
    [
        ({"delay_seconds": 1.0}, 504, "upstream_timeout"),
        ({"hangs_up": True}, 502, "upstream_network_error"),
        ({"status": 500}, 500, None),
    ],
    ids=["no answer in time", "connection lost", "provider error"],
)
def test_the_gateway_calls_once(
    connect_claude, trouble: dict[str, Any], status: int, error_type: str | None
) -> None:
    gateway = connect_claude(upstream_timeout_seconds=0.3)
    for name, value in trouble.items():
        setattr(gateway.claude, name, value)

    response = gateway.post(HELLO)

    assert response.status_code == status
    if error_type:
        request_id = response.headers["x-request-id"]
        assert response.json() == {"error": v1_error(error_type, request_id)}
        outcome = gateway.recorded(response)
        assert outcome["result"] == outcome["error_category"] == error_type
        assert outcome["provider_status_code"] is None
    assert len(gateway.claude.requests) == 1
