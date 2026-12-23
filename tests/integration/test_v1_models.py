"""GET /v1/models: the names in LAG_MODELS, to a caller holding a valid gateway key (#106).

It is authenticated exactly like the proxy routes and a refusal is recorded like theirs, so it
cannot become an unaudited way to test whether a leaked or revoked key still works. A success
reaches no provider and is not recorded.
"""
from __future__ import annotations

from llm_auth_gateway.routers.openai import MODELS_ROUTE
from tests.conftest import (
    admin_headers,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
    v1_error,
)


def _model(name: str) -> dict[str, object]:
    return {"id": name, "object": "model", "created": 0, "owned_by": "llm-auth-gateway"}


def test_listed_models_are_returned_in_the_openai_list_shape_in_order(
    make_client, capture_upstream
) -> None:
    client, _settings = make_client(provider_base_url=capture_upstream.base_url, models="a b")
    issued = issue_gateway_secret(client)

    response = client.get(MODELS_ROUTE, headers=gateway_headers(issued["secret"]))

    assert response.status_code == 200, response.text
    assert response.json() == {"object": "list", "data": [_model("a"), _model("b")]}
    assert response.headers["x-request-id"]
    assert capture_upstream.state.request_count == 0


def test_an_unset_model_list_is_an_empty_list(app_client) -> None:
    client, upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.get(MODELS_ROUTE, headers=gateway_headers(issued["secret"]))

    assert response.status_code == 200
    assert response.json() == {"object": "list", "data": []}
    assert upstream.state.request_count == 0


def test_a_missing_wrong_or_revoked_key_is_refused_with_the_v1_401(
    make_client, capture_upstream
) -> None:
    client, _settings = make_client(provider_base_url=capture_upstream.base_url, models="a b")
    issued = issue_gateway_secret(client)
    assert client.post(
        f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers()
    ).status_code == 200

    missing = client.get(MODELS_ROUTE)
    wrong = client.get(MODELS_ROUTE, headers={"Authorization": "Bearer not-a-gateway-secret"})
    revoked = client.get(MODELS_ROUTE, headers=gateway_headers(issued["secret"]))

    for response in (missing, wrong, revoked):
        assert response.status_code == 401
        error = response.json()["error"]
        assert error == v1_error("unauthorized", error["correlation_id"])
        assert response.headers["x-request-id"] == error["correlation_id"]
        assert "data" not in response.json()


def test_a_refusal_is_recorded_like_a_proxy_routes_and_a_success_is_not(app_client) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(client)
    revoke = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoke.status_code == 200
    valid = issue_gateway_secret(client, owner="bob")

    refused = client.get(MODELS_ROUTE, headers=gateway_headers(issued["secret"]))
    listed = client.get(MODELS_ROUTE, headers=gateway_headers(valid["secret"]))

    assert [refused.status_code, listed.status_code] == [401, 200]
    events = usage_events(client, action="models")
    assert [(event["event_kind"], event["event_type"]) for event in events] == [
        ("proxy_usage", "attempt"),
        ("proxy_usage", "outcome"),
    ]
    attempt, outcome = events
    for event in events:
        assert event["route"] == MODELS_ROUTE
        assert event["correlation_id"] == refused.headers["x-request-id"]
        assert event["kid"] == issued["kid"]
        assert event["owner"] == "alice"
        assert event["model"] is None
    assert outcome["result"] == "auth_failure"
    assert outcome["http_status"] == 401
    assert outcome["error_category"] == "revoked_secret"
    assert attempt["result"] is None
    # Nothing was filed under the successful call's id.
    listed_id = listed.headers["x-request-id"]
    assert [event for event in usage_events(client) if event["correlation_id"] == listed_id] == []


def test_a_key_with_no_bearer_is_recorded_too(app_client) -> None:
    client, _upstream, _settings = app_client

    response = client.get(MODELS_ROUTE)

    assert response.status_code == 401
    outcomes = [
        event for event in usage_events(client, action="models") if event["event_type"] == "outcome"
    ]
    assert [(event["result"], event["error_category"]) for event in outcomes] == [
        ("auth_failure", "missing_bearer")
    ]
