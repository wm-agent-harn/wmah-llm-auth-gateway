"""The failover 503 says it is temporary, in each route family's own envelope (issue #35).

No Redis here: these pin the rendering itself. `tests/integration/
test_redis_failover_error_contract.py` proves the app-level handlers actually reach it.
"""
from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import Request

from llm_auth_gateway.failover import (
    FAILOVER_ERROR_CODE,
    RETRY_AFTER_SECONDS,
    TEMPORARY_CONDITION,
    failover_response,
)
from llm_auth_gateway.openai_errors import UPSTREAM_TIMEOUT
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE, _error_response


DETAIL_ENVELOPE_PATHS = ["/admin/secrets", "/admin/console/accounts", "/console/keys", "/console"]


def _request(path: str, *, correlation_id: str | None = None) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "query_string": b"",
        "state": {},
    }
    request = Request(scope)
    if correlation_id is not None:
        request.state.correlation_id = correlation_id
    return request


def _body(path: str, *, correlation_id: str | None = None) -> dict[str, Any]:
    response = failover_response(_request(path, correlation_id=correlation_id))
    assert response.status_code == 503
    return json.loads(response.body)


@pytest.mark.parametrize("path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
def test_proxy_routes_keep_the_nested_openai_error_envelope(path: str) -> None:
    # AC-2. A client that has only ever parsed `error.type` off this gateway must still find
    # a string there when Redis moves; a flat {"error": "redis_unavailable"} would put a
    # string where the object was.
    error = _body(path, correlation_id="corr-fixed")["error"]

    assert isinstance(error, dict)
    assert error["type"] == FAILOVER_ERROR_CODE
    assert error["correlation_id"] == "corr-fixed"


@pytest.mark.parametrize("path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
def test_proxy_failover_envelope_is_a_superset_of_the_router_envelope(path: str) -> None:
    # The oracle is the production form-A builder, not a copy of its keys here: if
    # routers/openai.py grows a field, this fails until the failover rendering grows it too.
    # Any category the builder knows will do; the keys are the same for all of them.
    router_keys = set(
        json.loads(_error_response(503, UPSTREAM_TIMEOUT, "corr-fixed").body)["error"]
    )

    assert router_keys <= set(_body(path, correlation_id="corr-fixed")["error"])


@pytest.mark.parametrize("path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE, MODELS_ROUTE])
def test_proxy_failover_envelope_carries_the_openai_code_and_param(path: str) -> None:
    # #106: an OpenAI SDK reads `code` and `param` off every /v1 error; the failover 503 is
    # one of them. /v1/models touches Redis to authenticate, so it can fail over too.
    error = _body(path, correlation_id="corr-fixed")["error"]

    assert error["code"] == error["type"] == FAILOVER_ERROR_CODE
    assert error["param"] is None


@pytest.mark.parametrize("path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
def test_proxy_failover_mints_a_correlation_id_when_the_request_carries_none(path: str) -> None:
    # The field is part of form A, so it may never be absent - a request that failed before
    # the endpoint stamped one still gets an id rather than a null.
    correlation_id = _body(path)["error"]["correlation_id"]

    assert isinstance(correlation_id, str) and correlation_id


@pytest.mark.parametrize("path", DETAIL_ENVELOPE_PATHS)
def test_admin_and_console_routes_keep_the_detail_envelope(path: str) -> None:
    # AC-3. Every other error these families raise is an HTTPException(detail={"error": ...}),
    # which FastAPI renders under "detail". The failover 503 nests identically.
    body = _body(path)

    assert set(body) == {"detail"}
    assert body["detail"]["error"] == FAILOVER_ERROR_CODE


def test_route_outside_both_families_keeps_the_flat_top_level_shape() -> None:
    body = _body("/healthz")

    assert body["error"] == FAILOVER_ERROR_CODE


def test_prefix_match_does_not_leak_across_route_families() -> None:
    # "/adminfoo" is not inside the "/admin" family; a bare startswith would say it is.
    assert set(_body("/adminfoo")) != {"detail"}


@pytest.mark.parametrize(
    "path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE, *DETAIL_ENVELOPE_PATHS, "/healthz"]
)
def test_every_family_states_the_condition_is_temporary(path: str) -> None:
    # AC-1 / RFC 9110 15.6: the body must say whether the condition is temporary or
    # permanent. Both failure modes answer 503, so the status code cannot carry this.
    body = _body(path)
    detail = body.get("detail") or body.get("error")
    payload = detail if isinstance(detail, dict) else body

    assert payload["condition"] == TEMPORARY_CONDITION
    assert payload["retry_after_seconds"] == RETRY_AFTER_SECONDS
    assert "temporary" in payload["message"]


@pytest.mark.parametrize(
    "path", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE, *DETAIL_ENVELOPE_PATHS, "/healthz"]
)
def test_retry_after_header_is_integer_delay_seconds(path: str) -> None:
    # AC-4. RFC 9110 10.2.3 allows an HTTP-date or delay-seconds; delay-seconds is a
    # non-negative integer, so a float or a date string would be off-contract.
    header = failover_response(_request(path)).headers["retry-after"]

    assert header.isdigit()
    assert int(header) == RETRY_AFTER_SECONDS
