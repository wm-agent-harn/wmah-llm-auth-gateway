"""What the tests of the model API share (#127): a gateway with two providers and an empty model
table, a model to put in it, and the operations either surface has.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from redis import Redis

from llm_auth_gateway.config import ProviderSettings
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_SECOND_PROVIDER_KEY,
)

# Never called: nothing here sends a request to a provider.
PROVIDER_URL = "https://provider-url-sentinel.example.com/v1"
SECOND_PROVIDER_URL = "https://second-provider-url-sentinel.example.com/v1"
FEATURES = ["tools", "json_schema", "vision", "reasoning"]
PRICE = {
    "effective_from": "2001-01-01",
    "currency": "USD",
    "input_per_1m": "1.00",
    "cached_input_per_1m": "0.10",
    "output_per_1m": "4.00",
}
DEFINITION = {
    "name": "demo-small",
    "provider": PROVIDER_NAME,
    "provider_model": "demo-small-eu",
    "max_output_tokens": 8000,
    "features": ["tools"],
    "price": PRICE,
}
ENTRY = {name: value for name, value in DEFINITION.items() if name != "price"} | {
    "prices": [PRICE],
    "offered": True,
    "revision": 1,
    "served": True,
}
NAME = {"name": "demo-small"}
# Every operation, as a path below /admin/models or /api/models.
OPERATIONS = [
    ("GET", ""),
    ("POST", ""),
    ("POST", "/edit"),
    ("POST", "/stop"),
    ("POST", "/resume"),
    ("GET", "/export"),
    ("POST", "/import"),
]


def ok(response: Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


@pytest.fixture
def raw_redis(redis_url: str) -> Iterator[Redis]:
    client = Redis.from_url(redis_url, decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def models_gateway(make_client) -> TestClient:
    """A gateway with two providers and no model."""
    client, _settings = make_client(
        provider_base_url=PROVIDER_URL,
        more_providers={
            SECOND_PROVIDER_NAME: ProviderSettings(
                base_url=SECOND_PROVIDER_URL, api_key=SENTINEL_SECOND_PROVIDER_KEY
            )
        },
        suite_models=(),
    )
    return client
