from __future__ import annotations

from llm_auth_gateway.provider import is_streaming_requested


def test_stream_true_is_unsupported_before_forwarding() -> None:
    assert is_streaming_requested({"stream": True})
    assert not is_streaming_requested({"stream": False})
    assert not is_streaming_requested({})
