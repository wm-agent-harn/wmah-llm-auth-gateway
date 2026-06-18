from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import admin_headers, chat_payload, gateway_headers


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


def test_duplicate_scope_conflicts_but_reissue_supersedes_without_overlap(app_client) -> None:
    client, upstream, _settings = app_client
    original = _issue_secret(
        client,
        owner="alice",
        team="ml-platform",
        project=None,
        label="laptop",
    )

    duplicate_issue = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={
            "owner": "alice",
            "team": "ml-platform",
            "project": "",
            "label": "desktop",
        },
    )
    assert duplicate_issue.status_code == 409, duplicate_issue.text

    reissue = client.post(
        f"/admin/secrets/{original['kid']}/reissue",
        headers=admin_headers(),
        json={
            "owner": "alice",
            "team": "ml-platform",
            "project": "",
            "label": "desktop",
        },
    )
    assert reissue.status_code == 200, reissue.text
    replacement = reissue.json()

    assert replacement["kid"] != original["kid"]
    assert replacement["secret"] != original["secret"]
    assert replacement["owner"] == "alice"
    assert replacement["team"] == "ml-platform"
    assert (replacement.get("project") or "") == ""
    assert replacement["status"] == "active"
    assert replacement["supersedes_kid"] == original["kid"]

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    records = listed.json()["secrets"]
    by_kid = {record["kid"]: record for record in records}
    original_record = by_kid[original["kid"]]
    replacement_record = by_kid[replacement["kid"]]

    assert original_record["status"] == "superseded"
    assert original_record["superseded_at"]
    assert original_record["superseded_by_kid"] == replacement["kid"]
    assert replacement_record["status"] == "active"
    assert replacement_record["supersedes_kid"] == original["kid"]

    active_same_scope = [
        record
        for record in records
        if record["owner"] == "alice"
        and record["team"] == "ml-platform"
        and (record.get("project") or "") == ""
        and record["status"] == "active"
    ]
    assert [record["kid"] for record in active_same_scope] == [replacement["kid"]]

    superseded_call = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(original["secret"]),
        json=chat_payload(),
    )
    assert superseded_call.status_code == 401, superseded_call.text

    replacement_call = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(replacement["secret"]),
        json=chat_payload(),
    )
    assert replacement_call.status_code == 200, replacement_call.text
    assert upstream.state.request_count == 1


def test_different_project_scopes_can_coexist_while_revocation_stays_isolated(app_client) -> None:
    client, upstream, _settings = app_client
    project_a = _issue_secret(
        client,
        owner="alice",
        team="ml-platform",
        project="project-a",
        label="alpha",
    )
    project_b = _issue_secret(
        client,
        owner="alice",
        team="ml-platform",
        project="project-b",
        label="beta",
    )

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    by_kid = {record["kid"]: record for record in listed.json()["secrets"]}
    assert by_kid[project_a["kid"]]["project"] == "project-a"
    assert by_kid[project_b["kid"]]["project"] == "project-b"
    assert by_kid[project_a["kid"]]["status"] == "active"
    assert by_kid[project_b["kid"]]["status"] == "active"

    revoke_response = client.post(
        f"/admin/secrets/{project_a['kid']}/revoke",
        headers=admin_headers(),
    )
    assert revoke_response.status_code == 200, revoke_response.text

    revoked_call = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(project_a["secret"]),
        json=chat_payload(),
    )
    assert revoked_call.status_code == 401, revoked_call.text

    sibling_call = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(project_b["secret"]),
        json=chat_payload(),
    )
    assert sibling_call.status_code == 200, sibling_call.text
    assert upstream.state.request_count == 1
