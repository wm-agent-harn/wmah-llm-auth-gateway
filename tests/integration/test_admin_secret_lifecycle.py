from __future__ import annotations

from tests.conftest import admin_headers, issue_gateway_secret


def test_admin_can_issue_list_and_revoke_secret_with_scope_metadata_without_leaking_verifier(
    app_client,
) -> None:
    client, _upstream, _settings = app_client

    issue_response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={
            "owner": "alice",
            "team": "ml-platform",
            "project": "project-alpha",
            "label": "laptop",
        },
    )
    assert issue_response.status_code == 201, issue_response.text
    issued = issue_response.json()
    raw_secret = issued["secret"]
    kid = issued["kid"]

    assert raw_secret.startswith("lag_sk_")
    assert issued["owner"] == "alice"
    assert issued["team"] == "ml-platform"
    assert issued["project"] == "project-alpha"
    assert issued["label"] == "laptop"
    assert issued["status"] == "active"
    assert issued["created_at"]
    assert issued["expires_at"]
    assert issued["revoked_at"] is None
    assert issued["superseded_at"] is None
    assert issued["superseded_by_kid"] is None
    assert issued["supersedes_kid"] is None
    assert "secret_hash" not in issue_response.text
    assert "secret_verifier" not in issue_response.text

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    assert raw_secret not in listed.text
    assert "secret_hash" not in listed.text
    assert "secret_verifier" not in listed.text

    listed_records = {record["kid"]: record for record in listed.json()["secrets"]}
    listed_record = listed_records[kid]
    assert listed_record["owner"] == "alice"
    assert listed_record["team"] == "ml-platform"
    assert listed_record["project"] == "project-alpha"
    assert listed_record["label"] == "laptop"
    assert listed_record["status"] == "active"
    assert listed_record["expires_at"] == issued["expires_at"]
    assert listed_record["revoked_at"] is None
    assert listed_record["superseded_at"] is None
    assert listed_record["superseded_by_kid"] is None
    assert listed_record["supersedes_kid"] is None
    assert "secret" not in listed_record

    revoked = client.post(f"/admin/secrets/{kid}/revoke", headers=admin_headers())
    assert revoked.status_code == 200, revoked.text
    revoked_record = revoked.json()
    assert revoked_record["owner"] == "alice"
    assert revoked_record["team"] == "ml-platform"
    assert revoked_record["project"] == "project-alpha"
    assert revoked_record["label"] == "laptop"
    assert revoked_record["status"] == "revoked"
    assert revoked_record["revoked_at"]
    assert revoked_record["superseded_at"] is None
    assert revoked_record["superseded_by_kid"] is None
    assert revoked_record["supersedes_kid"] is None
    assert raw_secret not in revoked.text
    assert "secret_hash" not in revoked.text
    assert "secret_verifier" not in revoked.text

    relisted = client.get("/admin/secrets", headers=admin_headers())
    assert relisted.status_code == 200, relisted.text
    relisted_record = {record["kid"]: record for record in relisted.json()["secrets"]}[kid]
    assert relisted_record["status"] == "revoked"
    assert relisted_record["revoked_at"] == revoked_record["revoked_at"]


def _fail_admin_lifecycle_append(client, monkeypatch) -> None:
    async def failing_append(_event) -> str:
        raise RuntimeError("usage stream unavailable")

    monkeypatch.setattr(client.app.state.usage_store, "append", failing_append)


def test_issue_secret_returns_success_when_admin_lifecycle_append_fails(
    app_client,
    monkeypatch,
) -> None:
    client, _upstream, _settings = app_client
    _fail_admin_lifecycle_append(client, monkeypatch)

    issue_response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json={
            "owner": "alice",
            "team": "ml-platform",
            "project": "project-alpha",
            "label": "laptop",
        },
    )

    assert issue_response.status_code == 201, issue_response.text
    issued = issue_response.json()
    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text
    assert {record["kid"] for record in listed.json()["secrets"]} == {issued["kid"]}


def test_revoke_secret_returns_success_when_admin_lifecycle_append_fails(
    app_client,
    monkeypatch,
) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(
        client,
        owner="alice",
        team="ml-platform",
        project="project-alpha",
        label="laptop",
    )
    _fail_admin_lifecycle_append(client, monkeypatch)

    revoked = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())

    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["status"] == "revoked"
    relisted = client.get("/admin/secrets", headers=admin_headers())
    assert relisted.status_code == 200, relisted.text
    relisted_record = {record["kid"]: record for record in relisted.json()["secrets"]}[issued["kid"]]
    assert relisted_record["status"] == "revoked"


def test_reissue_secret_returns_success_when_admin_lifecycle_append_fails(
    app_client,
    monkeypatch,
) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(
        client,
        owner="alice",
        team="ml-platform",
        project=None,
        label="laptop",
    )
    _fail_admin_lifecycle_append(client, monkeypatch)

    reissue = client.post(f"/admin/secrets/{issued['kid']}/reissue", headers=admin_headers())

    assert reissue.status_code == 200, reissue.text
    replacement = reissue.json()
    assert replacement["supersedes_kid"] == issued["kid"]
    relisted = client.get("/admin/secrets", headers=admin_headers())
    assert relisted.status_code == 200, relisted.text
    records_by_kid = {record["kid"]: record for record in relisted.json()["secrets"]}
    assert records_by_kid[issued["kid"]]["status"] == "superseded"
    assert records_by_kid[replacement["kid"]]["status"] == "active"
