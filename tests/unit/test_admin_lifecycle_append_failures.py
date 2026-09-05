from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_auth_gateway.config import Settings
from llm_auth_gateway.routers import admin
from llm_auth_gateway.vault import (
    DEFAULT_SECRET_TTL_SECONDS,
    ReissueSecretResult,
    SecretLifecycleConflictError,
    SecretNotFoundError,
    SecretRecord,
    SecretStatus,
)


class FailingUsageStore:
    def __init__(self) -> None:
        self.append_calls = 0

    async def append(self, _event) -> str:
        self.append_calls += 1
        raise RuntimeError("usage stream unavailable")


class InMemoryVault:
    def __init__(self) -> None:
        self.records: dict[str, SecretRecord] = {}

    async def create_secret_record(
        self,
        *,
        parts,
        pepper: str,
        owner: str | None = None,
        team: str | None = None,
        project: str | None = None,
        subject_id: str | None = None,
        subject_type: str | None = None,
        label: str | None,
        ttl_seconds: int = DEFAULT_SECRET_TTL_SECONDS,
    ) -> SecretRecord:
        del pepper
        owner_value = owner if owner is not None else subject_id
        team_value = team if team is not None else subject_type
        if owner_value is None or team_value is None:
            raise ValueError("owner and team are required")
        record = self._new_record(
            kid=parts.kid,
            owner=owner_value,
            team=team_value,
            project=project,
            label=label,
            ttl_seconds=ttl_seconds,
        )
        self.records[record.kid] = record
        return record

    async def list_secret_records(self) -> list[SecretRecord]:
        return sorted(self.records.values(), key=lambda record: (record.created_at, record.kid))

    async def revoke_secret(self, kid: str) -> SecretRecord | None:
        record = self.records.get(kid)
        if record is None:
            return None
        revoked = SecretRecord(
            kid=record.kid,
            owner=record.owner,
            team=record.team,
            project_key=record.project_key,
            label=record.label,
            secret_hash=record.secret_hash,
            status=SecretStatus.REVOKED,
            created_at=record.created_at,
            expires_at=record.expires_at,
            revoked_at=datetime.now(UTC).isoformat(),
            superseded_at=record.superseded_at,
            superseded_by_kid=record.superseded_by_kid,
            supersedes_kid=record.supersedes_kid,
        )
        self.records[kid] = revoked
        return revoked

    async def reissue_secret_record(
        self,
        *,
        kid: str,
        parts,
        pepper: str,
        ttl_seconds: int = DEFAULT_SECRET_TTL_SECONDS,
    ) -> ReissueSecretResult:
        del pepper
        record = self.records.get(kid)
        if record is None:
            raise SecretNotFoundError(kid)
        if record.effective_status() != SecretStatus.ACTIVE:
            raise SecretLifecycleConflictError(kid, record.effective_status())

        superseded_at = datetime.now(UTC).isoformat()
        updated_old = SecretRecord(
            kid=record.kid,
            owner=record.owner,
            team=record.team,
            project_key=record.project_key,
            label=record.label,
            secret_hash=record.secret_hash,
            status=SecretStatus.SUPERSEDED,
            created_at=record.created_at,
            expires_at=record.expires_at,
            revoked_at=record.revoked_at,
            superseded_at=superseded_at,
            superseded_by_kid=parts.kid,
            supersedes_kid=record.supersedes_kid,
        )
        updated_new = self._new_record(
            kid=parts.kid,
            owner=record.owner,
            team=record.team,
            project=record.project,
            label=record.label,
            ttl_seconds=ttl_seconds,
            supersedes_kid=record.kid,
        )
        self.records[record.kid] = updated_old
        self.records[updated_new.kid] = updated_new
        return ReissueSecretResult(old_record=updated_old, new_record=updated_new)

    def _new_record(
        self,
        *,
        kid: str,
        owner: str,
        team: str,
        project: str | None,
        label: str | None,
        ttl_seconds: int,
        supersedes_kid: str | None = None,
    ) -> SecretRecord:
        now = datetime.now(UTC)
        return SecretRecord(
            kid=kid,
            owner=owner,
            team=team,
            project_key=project or "",
            label=label,
            secret_hash="verifier-hash",
            status=SecretStatus.ACTIVE,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl_seconds)).isoformat(),
            revoked_at=None,
            superseded_at=None,
            superseded_by_kid=None,
            supersedes_kid=supersedes_kid,
        )


def _settings() -> Settings:
    return Settings(
        provider_base_url="https://provider.example.com/v1",
        provider_api_key="provider-secret-value",
        redis_url="redis://localhost:6379/0",
        secret_pepper="pepper-sentinel-value-for-hmac",
        admin_token="admin-token-sentinel-value",
        upstream_timeout_seconds=2.0,
        console_allowed_origins="https://testserver",
        redis_key_prefix="lagtest",
    )


def _admin_headers() -> dict[str, str]:
    return {"Authorization": "Bearer admin-token-sentinel-value"}


def _make_client() -> tuple[TestClient, InMemoryVault, FailingUsageStore]:
    app = FastAPI()
    vault = InMemoryVault()
    usage_store = FailingUsageStore()
    app.state.settings = _settings()
    app.state.vault = vault
    app.state.usage_store = usage_store
    app.include_router(admin.router)
    return TestClient(app), vault, usage_store


def test_issue_secret_returns_success_when_admin_lifecycle_append_fails() -> None:
    client, vault, usage_store = _make_client()
    with client:
        response = client.post(
            "/admin/secrets",
            headers=_admin_headers(),
            json={
                "owner": "alice",
                "team": "ml-platform",
                "project": "project-alpha",
                "label": "laptop",
            },
        )

    assert response.status_code == 201, response.text
    issued = response.json()
    assert usage_store.append_calls == 1
    assert issued["kid"] in vault.records
    assert vault.records[issued["kid"]].effective_status() == SecretStatus.ACTIVE


def test_revoke_secret_returns_success_when_admin_lifecycle_append_fails() -> None:
    client, vault, usage_store = _make_client()
    with client:
        issued = client.post(
            "/admin/secrets",
            headers=_admin_headers(),
            json={
                "owner": "alice",
                "team": "ml-platform",
                "project": "project-alpha",
                "label": "laptop",
            },
        ).json()
        usage_store.append_calls = 0
        response = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=_admin_headers())

    assert response.status_code == 200, response.text
    assert usage_store.append_calls == 1
    assert vault.records[issued["kid"]].effective_status() == SecretStatus.REVOKED


def test_reissue_secret_returns_success_when_admin_lifecycle_append_fails() -> None:
    client, vault, usage_store = _make_client()
    with client:
        issued = client.post(
            "/admin/secrets",
            headers=_admin_headers(),
            json={
                "owner": "alice",
                "team": "ml-platform",
                "label": "laptop",
            },
        ).json()
        usage_store.append_calls = 0
        response = client.post(f"/admin/secrets/{issued['kid']}/reissue", headers=_admin_headers())

    assert response.status_code == 200, response.text
    replacement = response.json()
    assert usage_store.append_calls == 2
    assert vault.records[issued["kid"]].effective_status() == SecretStatus.SUPERSEDED
    assert vault.records[replacement["kid"]].effective_status() == SecretStatus.ACTIVE
    assert replacement["supersedes_kid"] == issued["kid"]
