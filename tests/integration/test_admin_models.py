"""The model table over HTTP (#127): `/admin/models` with the bearer token on the gateway and
`/api/models` with a session in the admin app. Every case that takes `api` runs against both.

What only the admin app has -- the session, the CSRF token, the provider list it reads from
Redis -- is in test_admin_app_models.py; the rules of the table are in test_model_store.py and
tests/unit/test_model_table.py.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Response
from redis import Redis

from llm_auth_gateway.routers import admin_models
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_PROVIDER_KEY,
    SENTINEL_SECOND_PROVIDER_KEY,
    admin_headers,
    usage_events,
)
from tests.integration.admin_app_harness import csrf, sign_in
from tests.integration.model_api_harness import (
    DEFINITION,
    ENTRY,
    FEATURES,
    NAME,
    OPERATIONS,
    PRICE,
    ok,
)


@dataclass(frozen=True)
class Api:
    """One of the two surfaces, and what differs between them."""

    client: TestClient
    base: str
    headers: dict[str, str]
    actor: dict[str, str]
    wrapped: bool
    gateway: TestClient

    def get(self, path: str = "") -> Response:
        return self.client.get(f"{self.base}{path}", headers=self.headers)

    def post(self, path: str, body: Any) -> Response:
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.client.post(f"{self.base}{path}", content=content, headers=self.headers)

    def refusal(self, response: Response) -> tuple[int, dict[str, Any]]:
        """The status and the error object, out of this surface's own envelope."""
        body = response.json()
        if self.wrapped:
            assert set(body) == {"detail"}, body
            body = body["detail"]
        return response.status_code, body


@pytest.fixture(params=["bearer", "admin app"])
def api(request: pytest.FixtureRequest, models_gateway: TestClient) -> Api:
    if request.param == "bearer":
        return Api(
            client=models_gateway,
            base="/admin/models",
            headers=admin_headers(),
            actor={"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"},
            wrapped=True,
            gateway=models_gateway,
        )
    client, _settings = request.getfixturevalue("make_admin_client")()
    return Api(
        client=client,
        base="/api/models",
        headers=csrf(sign_in(client)),
        actor={"kind": "admin_ui", "id": "alice"},
        wrapped=False,
        gateway=models_gateway,
    )


# What every log record has; anything else on one came with `extra`.
STANDARD_RECORD_FIELDS = vars(logging.makeLogRecord({})).keys() | {"message", "asctime"}


def _store(raw_redis: Redis, prefix: str, name: str = "demo-small", **changes: Any) -> None:
    """Put an entry in the table by hand."""
    entry = {field: value for field, value in ENTRY.items() if field != "served"}
    raw_redis.hset(f"{prefix}:models", name, json.dumps(entry | {"name": name} | changes))


def _stored(raw_redis: Redis, prefix: str) -> tuple[dict[bytes, bytes], int]:
    """The table as it is stored, undecoded, and how many events there are."""
    table = raw_redis.execute_command("HGETALL", f"{prefix}:models", NEVER_DECODE=True)
    return table, raw_redis.xlen(f"{prefix}:usage:stream")


# --- the operations -----------------------------------------------------------------------------


def test_an_empty_table_still_lists_the_providers_and_features_a_model_can_have(api: Api) -> None:
    assert ok(api.get()) == {
        "providers": [PROVIDER_NAME, SECOND_PROVIDER_NAME],
        "features": FEATURES,
        "models": [],
        "unreadable": [],
    }


def test_each_operation_answers_with_the_model_as_it_now_is_and_records_who_asked(
    api: Api,
) -> None:
    moved = {
        "name": "demo-small", "provider": SECOND_PROVIDER_NAME, "provider_model": "demo-small-us"
    }
    edited = ENTRY | moved | {"max_output_tokens": None, "features": None}

    assert ok(api.post("", DEFINITION), 201) == ENTRY
    # What an edit leaves out is cleared; without a price, the prices stay.
    assert ok(api.post("/edit", moved | {"revision": 1})) == edited | {"revision": 2}
    stopped = edited | {"offered": False, "served": False, "revision": 3}
    assert ok(api.post("/stop", NAME)) == stopped
    assert ok(api.get())["models"] == [stopped]
    assert ok(api.post("/resume", NAME)) == edited | {"revision": 4}
    assert ok(api.get())["models"] == [edited | {"revision": 4}]

    events = usage_events(api.gateway, event_kind="model_lifecycle")
    assert [(event["action"], event["route"]) for event in events] == [
        ("add", api.base),
        ("update", f"{api.base}/edit"),
        ("stop", f"{api.base}/stop"),
        ("resume", f"{api.base}/resume"),
    ]
    assert [event["actor"] for event in events] == [api.actor] * 4
    assert {event["model"] for event in events} == {"demo-small"}


def test_a_name_no_path_could_carry_works_everywhere(api: Api) -> None:
    name = "team/demo:small?x=1#%2F"

    ok(api.post("", DEFINITION | {"name": name}), 201)
    ok(api.post("/edit", DEFINITION | {"name": name, "revision": 1, "features": []}))
    ok(api.post("/stop", {"name": name}))
    assert ok(api.post("/resume", {"name": name}))["name"] == name

    routes = {event["route"] for event in usage_events(api.gateway, event_kind="model_lifecycle")}
    assert routes == {api.base, f"{api.base}/edit", f"{api.base}/stop", f"{api.base}/resume"}


def test_a_model_whose_provider_is_gone_is_listed_unserved_and_can_be_repriced(
    api: Api, raw_redis: Redis, redis_key_prefix: str
) -> None:
    _store(raw_redis, redis_key_prefix, provider="gone")
    corrected = PRICE | {"input_per_1m": "1.50"}

    assert ok(api.get())["models"] == [ENTRY | {"provider": "gone", "served": False}]
    edit = DEFINITION | {
        "provider": "gone", "price": corrected, "correct_price": True, "revision": 1
    }
    entry = ok(api.post("/edit", edit))
    assert (entry["prices"], entry["offered"], entry["served"]) == ([corrected], True, False)
    ok(api.post("/stop", NAME))
    status, body = api.refusal(api.post("/resume", NAME))
    assert (status, body["error"]) == (422, "invalid_model")
    assert [problem["loc"] for problem in body["detail"]] == [["provider"]]


# --- the refusals -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "body", "refusal"),
    [
        ("", DEFINITION, (409, "model_exists")),
        ("/edit", DEFINITION | {"revision": 1, "name": "demo-none"}, (404, "model_not_found")),
        ("/stop", {"name": "demo-none"}, (404, "model_not_found")),
        ("/resume", {"name": "demo-none"}, (404, "model_not_found")),
        ("/edit", DEFINITION | {"revision": 2}, (409, "model_changed")),
        (
            "/edit",
            DEFINITION | {"revision": 1, "price": PRICE | {"input_per_1m": "1.50"}},
            (409, "price_already_applied"),
        ),
        ("/import", {"version": 1, "models": []}, (409, "model_table_not_empty")),
        ("", DEFINITION | {"name": "broken"}, (409, "model_unreadable")),
        ("/edit", DEFINITION | {"name": "broken", "revision": 1}, (409, "model_unreadable")),
        ("/stop", {"name": "broken"}, (409, "model_unreadable")),
        ("/resume", {"name": "broken"}, (409, "model_unreadable")),
    ],
)
def test_a_refused_write_says_why_and_changes_nothing(
    api: Api, raw_redis: Redis, redis_key_prefix: str, path: str, body: Any, refusal: tuple[int, str]
) -> None:
    _store(raw_redis, redis_key_prefix)
    raw_redis.hset(f"{redis_key_prefix}:models", "broken", b"\xff\xfe{")
    before = _stored(raw_redis, redis_key_prefix)

    status, error = refusal
    assert api.refusal(api.post(path, body)) == (status, {"error": error})
    assert _stored(raw_redis, redis_key_prefix) == before


@pytest.mark.parametrize("broken", [b"{", b"\xff\xfe{"])
def test_an_unreadable_entry_is_named_in_the_list_and_blocks_the_export(
    api: Api, raw_redis: Redis, redis_key_prefix: str, broken: bytes
) -> None:
    _store(raw_redis, redis_key_prefix)
    raw_redis.hset(f"{redis_key_prefix}:models", "broken", broken)

    listed = ok(api.get())
    assert (listed["models"], listed["unreadable"]) == ([ENTRY], ["broken"])
    assert api.refusal(api.get("/export")) == (409, {"error": "model_unreadable"})


def _with_price(**changes: Any) -> dict[str, Any]:
    return DEFINITION | {"price": PRICE | changes}


@pytest.mark.parametrize(
    ("path", "body", "locs"),
    [
        ("", DEFINITION | {"provider": "gone_7731"}, [["provider"]]),
        ("", DEFINITION | {"name": "has space 7731"}, [["name"]]),
        # Only stop, bring back and import change it.
        ("", DEFINITION | {"offered": "7731"}, [["offered"]]),
        ("/edit", DEFINITION | {"offered": "7731", "revision": 1}, [["offered"]]),
        ("/edit", DEFINITION, [["revision"]]),
        ("/edit", DEFINITION | {"provider": "gone_7731", "revision": 1}, [["provider"]]),
        (
            "/edit",
            _with_price(currency="7731", input_per_1m="-7731") | {"revision": 1},
            [["price", "currency"], ["price", "input_per_1m"]],
        ),
        ("/stop", {"name": 7731}, [["name"]]),
        ("/stop", NAME | {"revision": "7731"}, [["revision"]]),
        ("/resume", {}, [["name"]]),
        ("/import", {"version": 1, "models": [{"name": "7731 "}]}, [
            ["models", 0, "name"], ["models", 0, "provider"], ["models", 0, "provider_model"],
            ["models", 0, "offered"],
        ]),
        *((path, body, [[]]) for path in ("", "/edit", "/stop", "/resume", "/import")
          for body in (b"", b"not json 7731", b'"7731"', b"\xff7731")),
    ],
)
def test_an_invalid_body_is_answered_with_where_and_what_and_never_the_value(
    api: Api,
    raw_redis: Redis,
    redis_key_prefix: str,
    path: str,
    body: Any,
    locs: list[list[str | int]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    if path not in ("", "/import"):
        _store(raw_redis, redis_key_prefix)
    before = _stored(raw_redis, redis_key_prefix)
    caplog.set_level("DEBUG")
    caplog.clear()

    response = api.post(path, body)

    status, error = api.refusal(response)
    assert (status, set(error), error["error"]) == (422, {"error", "detail"}, "invalid_model")
    assert sorted(problem["loc"] for problem in error["detail"]) == sorted(locs)
    assert all(set(problem) == {"loc", "msg"} for problem in error["detail"])
    # In every value long enough to be recognised.
    assert "7731" not in response.text
    assert caplog.records
    for record in caplog.records:
        # Its text with any traceback, and its `extra`: its times could hold the digits by chance.
        assert "7731" not in logging.Formatter().format(record)
        extra = vars(record).keys() - STANDARD_RECORD_FIELDS
        assert "7731" not in str({name: vars(record)[name] for name in extra})
    assert _stored(raw_redis, redis_key_prefix) == before


# --- export and import --------------------------------------------------------------------------


def test_the_export_is_a_download_that_an_empty_table_takes_back(
    api: Api, raw_redis: Redis, redis_key_prefix: str
) -> None:
    _store(raw_redis, redis_key_prefix)
    _store(raw_redis, redis_key_prefix, "demo-gone", provider="gone", prices=[])
    # Stopped, so that it is not served has nothing to do with its provider.
    _store(raw_redis, redis_key_prefix, "demo-stopped", provider="gone", offered=False)

    export = api.get("/export")

    file = ok(export)
    assert export.headers["content-type"] == "application/json"
    assert export.headers["content-disposition"] == 'attachment; filename="lag-models.json"'
    assert file["version"] == 1
    assert [model["name"] for model in file["models"]] == [
        "demo-gone", "demo-small", "demo-stopped"
    ]
    assert file["models"][1] == {
        field: value for field, value in ENTRY.items() if field not in ("revision", "served")
    }

    listed = ok(api.get())["models"]
    raw_redis.delete(f"{redis_key_prefix}:models")
    assert ok(api.post("/import", export.content)) == {"imported": 3, "not_served": ["demo-gone"]}
    assert ok(api.get())["models"] == listed
    assert api.get("/export").content == export.content

    events = usage_events(api.gateway, action="import")
    assert [(event["model"], event["route"]) for event in events] == [
        (model["name"], f"{api.base}/import") for model in file["models"]
    ]
    assert [event["actor"] for event in events] == [api.actor] * 3
    assert len({event["correlation_id"] for event in events}) == 1


# --- what must not be in an answer --------------------------------------------------------------


def test_no_answer_and_no_log_names_a_providers_key_or_url(
    api: Api, raw_redis: Redis, redis_key_prefix: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")

    answers = [
        api.post("", DEFINITION),
        api.post("", DEFINITION),
        api.post("", DEFINITION | {"name": "demo-large", "provider": "gone"}),
        api.post("/edit", DEFINITION | {"provider": SECOND_PROVIDER_NAME, "revision": 1}),
        api.post("/stop", NAME),
        api.post("/resume", NAME),
        api.get(),
        api.get("/export"),
    ]
    raw_redis.delete(f"{redis_key_prefix}:models")
    answers.append(api.post("/import", answers[-1].content))

    assert [answer.status_code for answer in answers] == [
        201, 409, 422, 200, 200, 200, 200, 200, 200
    ]
    seen = "\n".join(
        [
            *(f"{answer.headers}{answer.text}" for answer in answers),
            *(str(record.__dict__) for record in caplog.records),
        ]
    )
    # The answers do name both providers, so what follows is not true of any text.
    assert PROVIDER_NAME in seen and SECOND_PROVIDER_NAME in seen
    for secret in (SENTINEL_PROVIDER_KEY, SENTINEL_SECOND_PROVIDER_KEY, "url-sentinel"):
        assert secret not in seen


# --- the bearer surface alone -------------------------------------------------------------------


def test_every_bearer_route_is_below_admin_models_and_listed_here() -> None:
    # So a route added later is in the test of the token below.
    served = {
        (method, route.path)
        for route in admin_models.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }

    assert served == {(method, f"/admin/models{path}") for method, path in OPERATIONS}


@pytest.mark.parametrize("headers", [{}, admin_headers("not-the-admin-token")])
@pytest.mark.parametrize(("method", "path"), OPERATIONS)
def test_a_bearer_route_needs_the_token_before_it_reads_the_body(
    models_gateway: TestClient, method: str, path: str, headers: dict[str, str]
) -> None:
    response = models_gateway.request(
        method, f"/admin/models{path}", content=b"{not json", headers=headers
    )

    assert (response.status_code, response.json()) == (401, {"detail": {"error": "unauthorized"}})


def test_the_bearer_api_goes_by_the_gateways_own_providers(
    models_gateway: TestClient, raw_redis: Redis, redis_key_prefix: str
) -> None:
    # Published by another gateway, or lost with Redis.
    raw_redis.delete(f"{redis_key_prefix}:providers")
    raw_redis.hset(f"{redis_key_prefix}:providers", "gone", "openai-compatible")

    added = models_gateway.post("/admin/models", headers=admin_headers(), json=DEFINITION)

    assert ok(added, 201)["served"] is True
    listed = ok(models_gateway.get("/admin/models", headers=admin_headers()))
    assert listed["providers"] == [PROVIDER_NAME, SECOND_PROVIDER_NAME]
