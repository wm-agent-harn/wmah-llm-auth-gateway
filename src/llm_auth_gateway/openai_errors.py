"""The error contract of the /v1/* (OpenAI-compatible) route family (#106).

Every error the gateway itself answers on /v1/* has the OpenAI shape -- ``type``, ``code``
(the same value), ``param`` (always null) and ``message`` -- plus the gateway's
``correlation_id``, which the response also carries as the ``x-request-id`` header. The OpenAI
SDKs put ``error.message`` into the exception text (openai-python 3.x: ``Error code: 400 -
<message>``; earlier versions put the whole error body), so the message is what a developer
sees first: one English sentence per
category, saying why the request failed and what to do next.

A message never carries anything taken from the request, a secret, an upstream body or
exception text: every entry below is a fixed string. ``unauthorized`` is one sentence for every
reason a key is refused -- missing, malformed, unknown, revoked, superseded, expired, wrong
secret -- so the answer is no oracle for a key's state. The reason is recorded in the usage
ledger (``error_category``), which only an operator reads. ``model_not_found`` is one sentence
in the same way, whether the name is unknown, stopped or at a provider that is not connected.

The failover 503 (failover.py) keeps its own message, which the /admin/* and /console/*
renderings share; it carries the same fields here otherwise.
"""
from __future__ import annotations

from typing import Any, Final


REQUEST_ID_HEADER: Final = "x-request-id"
# "false" tells an OpenAI SDK not to retry, whatever the status code.
SHOULD_RETRY_HEADER: Final = "x-should-retry"

UNAUTHORIZED: Final = "unauthorized"
STREAMING_UNSUPPORTED: Final = "streaming_unsupported"
INVALID_REQUEST_BODY: Final = "invalid_request_body"
UPSTREAM_TIMEOUT: Final = "upstream_timeout"
UPSTREAM_NETWORK_ERROR: Final = "upstream_network_error"
UPSTREAM_AUTH_ERROR: Final = "upstream_auth_error"
INVALID_PROVIDER_JSON: Final = "invalid_provider_json"
NOT_FOUND: Final = "not_found"
MODEL_NOT_FOUND: Final = "model_not_found"
METHOD_NOT_ALLOWED: Final = "method_not_allowed"
INTERNAL_ERROR: Final = "internal_error"

ERROR_MESSAGES: Final[dict[str, str]] = {
    UNAUTHORIZED: (
        "The gateway API key is missing or not accepted: send a valid key as "
        "'Authorization: Bearer <key>', or issue a new one in the developer console."
    ),
    STREAMING_UNSUPPORTED: (
        "Streaming is not supported by this gateway: send the request with \"stream\": false, "
        "and with LangChain's ChatOpenAI set disable_streaming=True."
    ),
    INVALID_REQUEST_BODY: (
        "The request body is not a JSON object the gateway can read: send a UTF-8 encoded JSON "
        "object with 'Content-Type: application/json', without NaN, Infinity, numbers out of "
        "range or thousands of nested levels."
    ),
    UPSTREAM_TIMEOUT: (
        "The model provider did not answer within the gateway's upstream timeout: retry the "
        "request after a short wait."
    ),
    UPSTREAM_NETWORK_ERROR: (
        "The gateway could not reach the model provider: retry the request after a short wait."
    ),
    UPSTREAM_AUTH_ERROR: (
        "The model provider refused the gateway's own credentials, access or billing, which is "
        "not a problem with your gateway API key: report the x-request-id of this answer to the "
        "gateway operator."
    ),
    INVALID_PROVIDER_JSON: (
        "The model provider answered with something other than a JSON object the gateway can "
        "read: retry the request, and report its x-request-id to the gateway operator if this "
        "persists."
    ),
    NOT_FOUND: (
        "No endpoint exists at this path: the gateway serves only POST /v1/chat/completions, "
        "POST /v1/responses and GET /v1/models."
    ),
    MODEL_NOT_FOUND: (
        "The request's \"model\" is missing or is not a model this gateway serves: set it to one "
        "of the names that GET /v1/models lists."
    ),
    METHOD_NOT_ALLOWED: (
        "This endpoint does not accept this HTTP method: use a method listed in the Allow "
        "response header."
    ),
    INTERNAL_ERROR: (
        "The gateway failed while handling this request: retry it, and report its "
        "x-request-id to the gateway operator if this persists."
    ),
}


def openai_error_body(error_type: str, correlation_id: str) -> dict[str, Any]:
    """The /v1/* error body for `error_type`, one of ERROR_MESSAGES' keys."""
    return {
        "error": {
            "message": ERROR_MESSAGES[error_type],
            "type": error_type,
            "param": None,
            "code": error_type,
            "correlation_id": correlation_id,
        }
    }
