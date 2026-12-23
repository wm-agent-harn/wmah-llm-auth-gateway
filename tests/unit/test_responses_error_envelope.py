from __future__ import annotations

import json

from llm_auth_gateway.openai_errors import ERROR_MESSAGES
from llm_auth_gateway.routers.openai import RESPONSES_ROUTE, _error_response


def test_responses_route_gateway_error_response_is_the_openai_error_envelope() -> None:
    assert RESPONSES_ROUTE == "/v1/responses"

    response = _error_response(504, "upstream_timeout", "corr-456")

    assert response.status_code == 504
    assert json.loads(response.body) == {
        "error": {
            "message": ERROR_MESSAGES["upstream_timeout"],
            "type": "upstream_timeout",
            "param": None,
            "code": "upstream_timeout",
            "correlation_id": "corr-456",
        }
    }
