from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import admin_headers, chat_payload, gateway_headers, usage_events


def _issue_secret(
    client: TestClient,
    *,
    owner: str,
    team: str,
    project: str | None,
    label: str,
) -> dict[str, object]:
    payload: dict[str, str] = {"owner": owner, "team": team, "label": label}
    if project is not None:
        payload["project"] = project
    response = client.post("/admin/secrets", headers=admin_headers(), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_usage_feed_mix_has_typed_discriminators_scope_snapshots_and_proxy_phases(app_client) -> None:
    client, _upstream, _settings = app_client
    issued = _issue_secret(
        client,
        owner="observed-owner",
        team="observed-team",
        project="project-observe",
        label="observed-label",
    )

    success = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(model="observability-model"),
    )
    assert success.status_code == 200, success.text

    revoke = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoke.status_code == 200, revoke.text

    revoked_call = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(model="observability-model"),
    )
    assert revoked_call.status_code == 401, revoked_call.text

    usage_response = client.get("/admin/usage", headers=admin_headers(), params={"limit": 10})
    assert usage_response.status_code == 200, usage_response.text
    events = usage_response.json()["events"]

    assert [(event["event_kind"], event["action"], event.get("phase")) for event in events] == [
        ("admin_lifecycle", "issue", None),
        ("proxy_usage", "chat_completions", "attempt"),
        ("proxy_usage", "chat_completions", "outcome"),
        ("admin_lifecycle", "revoke", None),
        ("proxy_usage", "chat_completions", "attempt"),
        ("proxy_usage", "chat_completions", "outcome"),
    ]

    issue_event, success_attempt, success_outcome, revoke_event, failure_attempt, failure_outcome = events

    for admin_event, action in ((issue_event, "issue"), (revoke_event, "revoke")):
        assert admin_event["event_kind"] == "admin_lifecycle"
        assert admin_event["action"] == action
        assert admin_event["kid"] == issued["kid"]
        assert admin_event["owner"] == "observed-owner"
        assert admin_event["team"] == "observed-team"
        assert admin_event["project"] == "project-observe"
        assert admin_event["actor"] == {
            "kind": "bootstrap_admin_bearer",
            "id": "bootstrap_admin",
        }

    assert success_attempt["correlation_id"] == success_outcome["correlation_id"]
    assert failure_attempt["correlation_id"] == failure_outcome["correlation_id"]

    for proxy_event in (success_attempt, success_outcome, failure_attempt, failure_outcome):
        assert proxy_event["event_kind"] == "proxy_usage"
        assert proxy_event["action"] == "chat_completions"
        assert proxy_event["route"] == "/v1/chat/completions"
        assert proxy_event["kid"] == issued["kid"]
        assert proxy_event["owner"] == "observed-owner"
        assert proxy_event["team"] == "observed-team"
        assert proxy_event["project"] == "project-observe"
        assert proxy_event["model"] == "observability-model"

    assert success_outcome["result"] == "success"
    assert success_outcome["http_status"] == 200
    assert failure_outcome["result"] == "auth_failure"
    assert failure_outcome["http_status"] == 401
    assert failure_outcome["error_category"] == "revoked_secret"

    chat_events = usage_events(client, action="chat_completions")
    assert [(event["event_kind"], event["phase"]) for event in chat_events] == [
        ("proxy_usage", "attempt"),
        ("proxy_usage", "outcome"),
        ("proxy_usage", "attempt"),
        ("proxy_usage", "outcome"),
    ]

    issue_events = usage_events(client, action="issue")
    assert [(event["event_kind"], event["action"]) for event in issue_events] == [
        ("admin_lifecycle", "issue"),
    ]

    mismatch_events = usage_events(client, event_kind="admin_lifecycle", action="chat_completions")
    assert mismatch_events == []

    unknown_action_events = usage_events(client, action="unknown-action")
    assert unknown_action_events == []