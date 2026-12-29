from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from llm_auth_gateway import admin_ops
from llm_auth_gateway.auth import AdminAuthFailure, verify_admin_bearer
from llm_auth_gateway.config import Settings
from llm_auth_gateway.dependencies import get_settings, get_usage_store, get_vault
from llm_auth_gateway.schemas import (
    SecretCreateRequest,
    SecretIssueResponse,
    SecretListResponse,
    SecretMetadataResponse,
    SecretReissueRequest,
    SecretReissueResponse,
    UsageEventKind,
    UsageListResponse,
)
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import (
    SECONDS_PER_DAY,
    DuplicateActiveSecretError,
    PreviousKeyStillValidError,
    RedisVault,
    SecretLifecycleConflictError,
    SecretNotFoundError,
    SecretRecord,
)


BOOTSTRAP_ADMIN_ACTOR = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}
router = APIRouter(prefix="/admin", tags=["admin"])


def _error_response(status_code: int, error: str, **extra: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": error, **extra})


def _requested_ttl_seconds(ttl_days: int | None) -> int | None:
    # None means the caller did not ask: issue falls back to the default, reissue carries the
    # replaced key's lifetime over (`RedisVault.reissue_secret_record`).
    return None if ttl_days is None else ttl_days * SECONDS_PER_DAY


def _secret_metadata(record: SecretRecord) -> dict[str, Any]:
    now = datetime.now(UTC)
    return {
        "kid": record.kid,
        "owner": record.owner,
        "team": record.team,
        "project": record.project,
        "label": record.label,
        "status": record.effective_status(at=now).value,
        "created_at": record.created_at,
        "expires_at": record.expires_at,
        "revoked_at": record.revoked_at,
        "superseded_at": record.superseded_at,
        "superseded_by_kid": record.successor_kid,
        "supersedes_kid": record.supersedes_kid,
        "grace_until": record.grace_until(now),
    }


def _secret_issue_response(record: SecretRecord, secret: str) -> dict[str, Any]:
    payload = _secret_metadata(record)
    payload["secret"] = secret
    return payload


def require_admin(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    try:
        verify_admin_bearer(headers=request.headers, settings=settings)
    except AdminAuthFailure as exc:
        raise _error_response(status.HTTP_401_UNAUTHORIZED, "unauthorized") from exc
    return BOOTSTRAP_ADMIN_ACTOR


@router.post(
    "/secrets",
    response_model=SecretIssueResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_secret(
    payload: SecretCreateRequest,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    try:
        record, raw_secret = await admin_ops.issue_secret(
            vault=vault,
            usage_store=usage_store,
            pepper=settings.secret_pepper,
            actor=admin_actor,
            route="/admin/secrets",
            owner=payload.owner,
            team=payload.team,
            project=payload.project,
            label=payload.label,
            ttl_seconds=_requested_ttl_seconds(payload.ttl_days),
        )
    except DuplicateActiveSecretError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "active_secret_exists") from exc
    return _secret_issue_response(record, raw_secret)


@router.get(
    "/secrets",
    response_model=SecretListResponse,
)
async def list_secrets(
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    vault: Annotated[RedisVault, Depends(get_vault)],
) -> dict[str, object]:
    records = await vault.list_secret_records()
    return {"secrets": [_secret_metadata(record) for record in records]}


@router.post(
    "/secrets/{kid}/revoke",
    response_model=SecretMetadataResponse,
)
async def revoke_secret(
    kid: str,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> dict[str, Any]:
    record = await admin_ops.revoke_secret(
        vault=vault,
        usage_store=usage_store,
        actor=admin_actor,
        route=f"/admin/secrets/{kid}/revoke",
        kid=kid,
    )
    if record is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "secret_not_found")
    return _secret_metadata(record)


@router.post(
    "/secrets/{kid}/reissue",
    response_model=SecretReissueResponse,
)
async def reissue_secret(
    kid: str,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    settings: Annotated[Settings, Depends(get_settings)],
    payload: SecretReissueRequest | None = None,
) -> dict[str, Any]:
    try:
        result, raw_secret = await admin_ops.reissue_secret(
            vault=vault,
            usage_store=usage_store,
            pepper=settings.secret_pepper,
            actor=admin_actor,
            route=f"/admin/secrets/{kid}/reissue",
            kid=kid,
            ttl_seconds=_requested_ttl_seconds(payload.ttl_days if payload is not None else None),
            keep_old_key=payload is not None and payload.keep_old_key,
        )
    except SecretNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "secret_not_found") from exc
    except SecretLifecycleConflictError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, f"{exc.status.value}_secret") from exc
    except PreviousKeyStillValidError as exc:
        raise _error_response(
            status.HTTP_409_CONFLICT,
            "previous_key_still_valid",
            kid=exc.record.kid,
            # Not grace_until(), which is None once the key stops, even right after the refusal.
            grace_until=exc.record.expires_at,
        ) from exc
    except DuplicateActiveSecretError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "active_secret_exists") from exc
    return {
        **_secret_issue_response(result.new_record, raw_secret),
        "replaced_key": _secret_metadata(result.old_record),
    }


@router.get(
    "/usage",
    response_model=UsageListResponse,
)
async def list_usage(
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    event_kind: Annotated[UsageEventKind | None, Query()] = None,
    action: Annotated[str | None, Query(min_length=1)] = None,
    kid: Annotated[str | None, Query(min_length=1)] = None,
    owner: Annotated[str | None, Query(min_length=1)] = None,
    team: Annotated[str | None, Query(min_length=1)] = None,
    project: Annotated[str | None, Query()] = None,
    correlation_id: Annotated[str | None, Query(min_length=1)] = None,
) -> dict[str, object]:
    events = await usage_store.query(
        limit=limit,
        event_kind=event_kind,
        action=action,
        kid=kid,
        owner=owner,
        team=team,
        project=project,
        correlation_id=correlation_id,
    )
    return {"events": events}
