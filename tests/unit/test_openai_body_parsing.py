from __future__ import annotations

import asyncio

from llm_auth_gateway.routers.openai import _best_effort_model, _is_json_media_type


class _ExplodingRequest:
    async def body(self) -> bytes:
        raise RuntimeError("client disconnected mid-read")


class _StaticRequest:
    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    async def body(self) -> bytes:
        return self._raw


def test_best_effort_model_swallows_body_read_failures() -> None:
    assert asyncio.run(_best_effort_model(_ExplodingRequest())) is None


def test_best_effort_model_swallows_undecodable_bodies() -> None:
    assert asyncio.run(_best_effort_model(_StaticRequest(b"\xff\xfe{"))) is None


def test_best_effort_model_extracts_model_from_valid_body() -> None:
    raw = b'{"model": "local-model", "messages": []}'
    assert asyncio.run(_best_effort_model(_StaticRequest(raw))) == "local-model"


def test_json_media_type_gate_matches_body_contract() -> None:
    assert _is_json_media_type(None) is True
    assert _is_json_media_type("application/json") is True
    assert _is_json_media_type("application/json; charset=utf-8") is True
    assert _is_json_media_type("application/vnd.api+json") is True
    assert _is_json_media_type("text/plain") is False
    assert _is_json_media_type("text/json") is False
    assert _is_json_media_type("multipart/form-data") is False
