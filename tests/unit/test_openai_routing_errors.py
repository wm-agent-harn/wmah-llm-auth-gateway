"""Routing's own refusals under /v1/* speak the /v1 envelope and carry x-request-id (#106).

An OpenAI SDK pointed at a path the gateway does not serve (/v1/embeddings, a typo) used to get
FastAPI's {"detail": "Not Found"}, a second shape on the one family that promises one. The app
is built and never started: these answers come from routing, which needs no Redis.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_auth_gateway.app import create_app
from llm_auth_gateway.openai_errors import ERROR_MESSAGES
from llm_auth_gateway.routers.openai import OpenAIRequestId
from tests.conftest import (
    SENTINEL_CONSOLE_ORIGIN,
    UNUSED_PROVIDER_BASE_URL,
    UNUSED_REDIS_KEY_PREFIX,
    UNUSED_REDIS_URL,
    make_settings,
)


def _gateway() -> TestClient:
    settings = make_settings(
        redis_url=UNUSED_REDIS_URL,
        redis_key_prefix=UNUSED_REDIS_KEY_PREFIX,
        provider_base_url=UNUSED_PROVIDER_BASE_URL,
    )
    return TestClient(create_app(settings), base_url=SENTINEL_CONSOLE_ORIGIN)


def _assert_v1_error(response, status_code: int, error_type: str) -> None:
    assert response.status_code == status_code
    error = response.json()["error"]
    assert error == {
        "message": ERROR_MESSAGES[error_type],
        "type": error_type,
        "param": None,
        "code": error_type,
        "correlation_id": error["correlation_id"],
    }
    assert error["correlation_id"]
    assert response.headers["x-request-id"] == error["correlation_id"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/does-not-exist"),
        ("POST", "/v1/embeddings"),
        ("GET", "/v1"),
        ("GET", "/v1/"),
    ],
)
def test_an_unregistered_v1_path_is_a_404_in_the_v1_envelope(method: str, path: str) -> None:
    _assert_v1_error(_gateway().request(method, path), 404, "not_found")


def test_a_wrong_method_on_a_v1_endpoint_is_a_405_in_the_v1_envelope_keeping_allow() -> None:
    response = _gateway().get("/v1/chat/completions")

    _assert_v1_error(response, 405, "method_not_allowed")
    assert response.headers["allow"] == "POST"


def test_each_v1_answer_gets_its_own_request_id() -> None:
    client = _gateway()

    first = client.get("/v1/does-not-exist").headers["x-request-id"]
    second = client.get("/v1/does-not-exist").headers["x-request-id"]

    assert first != second


def test_a_client_supplied_request_id_is_not_echoed() -> None:
    response = _gateway().get("/v1/does-not-exist", headers={"X-Request-ID": "client-chosen"})

    assert response.headers["x-request-id"] != "client-chosen"
    assert response.headers["x-request-id"] == response.json()["error"]["correlation_id"]


@pytest.mark.parametrize(
    "path", ["/admin/does-not-exist", "/console/does-not-exist", "/nope", "/v1x"]
)
def test_other_families_keep_fastapis_404_and_get_no_request_id(path: str) -> None:
    response = _gateway().get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
    assert "x-request-id" not in response.headers


def _app_whose_v1_route_raises() -> FastAPI:
    app = FastAPI()

    @app.get("/v1/boom")
    async def boom() -> None:
        raise RuntimeError("unexpected failure with internal detail")

    app.add_middleware(OpenAIRequestId)
    return app


def test_an_unhandled_exception_on_v1_is_a_500_in_the_v1_envelope_without_its_text() -> None:
    client = TestClient(_app_whose_v1_route_raises(), raise_server_exceptions=False)

    response = client.get("/v1/boom")

    _assert_v1_error(response, 500, "internal_error")
    assert "internal detail" not in response.text


def test_the_unhandled_exception_is_still_raised_so_the_server_logs_it() -> None:
    client = TestClient(_app_whose_v1_route_raises())

    with pytest.raises(RuntimeError, match="internal detail"):
        client.get("/v1/boom")
