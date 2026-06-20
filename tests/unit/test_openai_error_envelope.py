from __future__ import annotations

import json

from llm_auth_gateway.routers.openai import _error_response


def test_gateway_error_response_is_top_level_error_envelope() -> None:
    response = _error_response(504, "upstream_timeout", "corr-123")

    assert response.status_code == 504
    assert json.loads(response.body) == {
        "error": {
            "type": "upstream_timeout",
            "message": "request rejected by LLM Auth Gateway",
            "correlation_id": "corr-123",
        }
    }
