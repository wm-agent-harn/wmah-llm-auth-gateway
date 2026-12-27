"""What only the admin app's `/api/models` has (#127): the session's CSRF token on every write,
and the list of providers the gateway published, which may not be there yet.

The operations themselves are tested on both surfaces in test_admin_models.py. That a route needs
a session is in test_admin_app_auth.py, with every other route.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from tests.conftest import PROVIDER_NAME, SECOND_PROVIDER_NAME
from tests.integration.admin_app_harness import csrf, sign_in
from tests.integration.model_api_harness import (
    DEFINITION,
    ENTRY,
    NAME,
    OPERATIONS,
    PRICE,
    ok,
)

FILE = {"version": 1, "models": []}


@pytest.fixture
def signed_in(
    models_gateway: TestClient, admin_client: TestClient
) -> tuple[TestClient, dict[str, str]]:
    """The admin app beside that gateway, and the headers of a signed-in operator's write."""
    return admin_client, csrf(sign_in(admin_client))


@pytest.mark.parametrize("path", [path for method, path in OPERATIONS if method == "POST"])
def test_a_write_needs_the_sessions_csrf_token(
    signed_in, raw_redis: Redis, redis_key_prefix: str, path: str
) -> None:
    client, headers = signed_in
    body = {
        "": DEFINITION | {"name": "demo-new"},
        "/edit": DEFINITION | {"revision": 1, "features": []},
        "/stop": NAME,
        "/resume": NAME,
        "/import": FILE,
    }[path]
    if path != "/import":
        ok(client.post("/api/models", json=DEFINITION, headers=headers), 201)
    before = raw_redis.hgetall(f"{redis_key_prefix}:models")

    for refused_headers in ({}, csrf("x" * 43)):
        refused = client.post(f"/api/models{path}", json=body, headers=refused_headers)
        assert (refused.status_code, refused.json()) == (403, {"error": "csrf_token_invalid"})
    assert raw_redis.hgetall(f"{redis_key_prefix}:models") == before
    accepted = client.post(f"/api/models{path}", json=body, headers=headers)
    assert accepted.status_code == (201 if path == "" else 200), accepted.text


def test_reading_and_exporting_need_no_csrf_token_and_are_never_stored(signed_in) -> None:
    client, _headers = signed_in

    for path in ("/api/models", "/api/models/export"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"


def test_until_a_gateway_publishes_its_providers_only_what_needs_one_is_refused(
    signed_in, raw_redis: Redis, redis_key_prefix: str
) -> None:
    client, headers = signed_in
    ok(client.post("/api/models", json=DEFINITION, headers=headers), 201)
    raw_redis.delete(f"{redis_key_prefix}:providers")
    other = DEFINITION | {"name": "demo-large"}

    # An empty list of providers is how the screen can tell.
    listed = ok(client.get("/api/models"))
    assert (listed["providers"], listed["models"]) == ([], [ENTRY | {"served": False}])
    corrected = PRICE | {"input_per_1m": "1.50"}
    edit = DEFINITION | {"price": corrected, "correct_price": True, "revision": 1}
    assert ok(client.post("/api/models/edit", json=edit, headers=headers))["prices"] == [corrected]
    ok(client.post("/api/models/stop", json=NAME, headers=headers))
    for path, body in (("", other), ("/resume", NAME)):
        refused = client.post(f"/api/models{path}", json=body, headers=headers)
        assert (refused.status_code, refused.json()) == (
            422,
            {
                "error": "invalid_model",
                "detail": [
                    {"loc": ["provider"], "msg": "Not a provider the gateway is connected to"}
                ],
            },
        )
    file = ok(client.get("/api/models/export"))
    raw_redis.delete(f"{redis_key_prefix}:models")
    imported = client.post("/api/models/import", content=json.dumps(file), headers=headers)
    assert ok(imported) == {"imported": 1, "not_served": []}

    # The gateway starts; the admin app does not have to.
    raw_redis.hset(f"{redis_key_prefix}:providers", PROVIDER_NAME, "openai-compatible")
    assert ok(client.post("/api/models", json=other, headers=headers), 201)["served"] is True
    assert ok(client.post("/api/models/resume", json=NAME, headers=headers))["served"] is True
    listed = ok(client.get("/api/models"))
    assert listed["providers"] == [PROVIDER_NAME]
    assert [model["served"] for model in listed["models"]] == [True, True]


def test_the_providers_are_the_ones_last_published(
    signed_in, raw_redis: Redis, redis_key_prefix: str
) -> None:
    client, headers = signed_in
    ok(client.post("/api/models", json=DEFINITION, headers=headers), 201)

    raw_redis.hdel(f"{redis_key_prefix}:providers", PROVIDER_NAME)

    listed = ok(client.get("/api/models"))
    assert listed["providers"] == [SECOND_PROVIDER_NAME]
    assert [model["served"] for model in listed["models"]] == [False]
