"""The /v1/* error envelope and its message table (#106).

The OpenAI SDKs parse `error.{message,type,param,code}` and put `message` into the exception
text, so the message is what a developer reads first. These pin the shape, that every category
the gateway answers has its own sentence, and that the sentence is a fixed string -- of the
request it repeats a field's name at most, and one sentence covers every reason a key is refused.
"""
from __future__ import annotations

import json

import pytest
from fastapi.routing import APIRoute

from llm_auth_gateway.openai_errors import (
    ERROR_MESSAGES,
    MODEL_NOT_FOUND,
    NOT_FOUND,
    REASONING_DETAILS_REJECTED,
    STREAMING_UNSUPPORTED,
    UNAUTHORIZED,
    UNSUPPORTED_PARAMETER,
    UPSTREAM_AUTH_ERROR,
    field_name,
    openai_error_body,
)
from llm_auth_gateway.routers.openai import MODELS_ROUTE, _error_response, router


# Every category the gateway itself answers on /v1/*, read off the code paths: auth, streaming,
# body parsing, the two provider failures, the provider refusing the gateway's credentials, a
# non-JSON provider answer, routing's 404 and 405, a model that is not served, an exception
# nothing handled, and the three refusals of a request that a provider's own API has no way to
# take (#128). The failover 503 keeps failover.py's own message.
V1_ERROR_TYPES = [
    "unauthorized",
    "streaming_unsupported",
    "invalid_request_body",
    "upstream_timeout",
    "upstream_network_error",
    "upstream_auth_error",
    "invalid_provider_json",
    "not_found",
    "method_not_allowed",
    "model_not_found",
    "internal_error",
    "unsupported_parameter",
    "reasoning_details_rejected",
    "responses_unsupported",
]
OLD_UNIFORM_MESSAGE = "request rejected by LLM Auth Gateway"


def test_gateway_error_response_is_the_openai_error_envelope_with_the_correlation_id() -> None:
    response = _error_response(504, "upstream_timeout", "corr-123")

    assert response.status_code == 504
    assert json.loads(response.body) == {
        "error": {
            "message": ERROR_MESSAGES["upstream_timeout"],
            "type": "upstream_timeout",
            "param": None,
            "code": "upstream_timeout",
            "correlation_id": "corr-123",
        }
    }


def test_every_v1_error_category_has_its_own_message_and_none_is_the_old_uniform_one() -> None:
    assert sorted(ERROR_MESSAGES) == sorted(V1_ERROR_TYPES)
    assert len(set(ERROR_MESSAGES.values())) == len(ERROR_MESSAGES)
    assert OLD_UNIFORM_MESSAGE not in ERROR_MESSAGES.values()


@pytest.mark.parametrize("error_type", V1_ERROR_TYPES)
def test_each_message_is_one_plain_english_sentence_with_a_reason_and_a_next_step(
    error_type: str,
) -> None:
    message = ERROR_MESSAGES[error_type]

    assert message.isascii()
    assert message.endswith(".")
    assert ". " not in message
    # The reason, then what to do: every sentence is split by one colon-space into the two.
    reason, _, next_step = message.partition(": ")
    assert reason and next_step


@pytest.mark.parametrize("error_type", [t for t in V1_ERROR_TYPES if t != UNSUPPORTED_PARAMETER])
def test_code_equals_type_and_param_is_null_unless_a_place_is_given(error_type: str) -> None:
    error = json.loads(_error_response(400, error_type, "corr-1").body)["error"]

    assert error["type"] == error["code"] == error_type
    assert error["param"] is None
    assert error["message"] == ERROR_MESSAGES[error_type]


def test_an_unsupported_parameter_is_named_and_its_value_is_not() -> None:
    # openai-python shows only the message, so the name has to be in there too.
    refused = {
        name: openai_error_body(
            UNSUPPORTED_PARAMETER, "corr-1", param=field_name(name), advice="leave it out"
        )["error"]
        for name in ("seed", "x" * 64, "x" * 65, "", "a b", "seed\n", "s\u00e9ed", '"} {param}')
    }

    named = {name: error["param"] for name, error in refused.items()}
    assert named == dict.fromkeys(refused, "unknown field") | {"seed": "seed", "x" * 64: "x" * 64}
    assert refused["seed"] == {
        "message": 'This model does not accept the request\'s "seed" as sent: leave it out.',
        "type": "unsupported_parameter",
        "param": "seed",
        "code": "unsupported_parameter",
        "correlation_id": "corr-1",
    }


def test_refused_reasoning_details_can_say_where_they_are() -> None:
    error = openai_error_body(REASONING_DETAILS_REJECTED, "corr-1", param="messages[2]")["error"]

    assert error["param"] == "messages[2]"
    assert error["message"] == ERROR_MESSAGES[REASONING_DETAILS_REJECTED]


def test_the_streaming_message_says_to_send_stream_false_and_names_the_langchain_switch() -> None:
    message = ERROR_MESSAGES[STREAMING_UNSUPPORTED]

    assert "not supported" in message
    assert '"stream": false' in message
    assert "disable_streaming=True" in message


def test_the_unauthorized_message_names_no_key_state() -> None:
    # One sentence for every refusal (missing, malformed, unknown, revoked, superseded,
    # expired, wrong secret): naming any one of them would make the answer an oracle for it.
    message = ERROR_MESSAGES[UNAUTHORIZED].lower()

    for state in ("expired", "revoked", "superseded", "malformed", "unknown", "format"):
        assert state not in message


def test_the_upstream_auth_message_clears_the_callers_key_and_asks_for_the_request_id() -> None:
    message = ERROR_MESSAGES[UPSTREAM_AUTH_ERROR]

    assert "the gateway's own credentials" in message
    assert "not a problem with your gateway API key" in message
    assert "x-request-id" in message and "gateway operator" in message


def test_the_not_found_message_names_every_endpoint_the_v1_router_serves() -> None:
    served = {
        f"{method} {route.path}"
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    assert served
    for endpoint in served:
        assert endpoint in ERROR_MESSAGES[NOT_FOUND]


def test_the_model_not_found_message_names_the_field_and_where_the_names_are_listed() -> None:
    message = ERROR_MESSAGES[MODEL_NOT_FOUND]

    assert '"model"' in message
    assert f"GET {MODELS_ROUTE}" in message
    # One sentence for every cause: a caller is not told that a name exists but is stopped, or
    # that its provider is not connected.
    for cause in ("stopped", "provider", "connected", "unknown"):
        assert cause not in message.lower()
