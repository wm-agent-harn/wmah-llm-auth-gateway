from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from llm_auth_gateway.auth import AdminAuthFailure, verify_admin_bearer
from llm_auth_gateway.config import Settings
from llm_auth_gateway.dependencies import get_settings, get_usage_store, get_vault
from llm_auth_gateway.schemas import (
    SecretCreateRequest,
    SecretIssueResponse,
    SecretListResponse,
    SecretMetadataResponse,
    UsageListResponse,
)
from llm_auth_gateway.secrets import generate_gateway_secret
from llm_auth_gateway.usage import RedisUsageStore, UsageEvent, UsageEventKind, new_correlation_id
from llm_auth_gateway.vault import (
    DEFAULT_SECRET_TTL_SECONDS,
    DuplicateActiveSecretError,
    RedisVault,
    ReissueSecretResult,
    SecretLifecycleConflictError,
    SecretNotFoundError,
    SecretRecord,
)


BOOTSTRAP_ADMIN_ACTOR = {"kind": "bootstrap_admin_bearer", "id": "bootstrap_admin"}
logger = logging.getLogger("llm_auth_gateway.audit")
router = APIRouter(prefix="/admin", tags=["admin"])


def _error_response(status_code: int, error: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": error})


def _secret_ttl_seconds() -> int:
    return DEFAULT_SECRET_TTL_SECONDS


def _secret_metadata(record: SecretRecord) -> dict[str, Any]:
    return {
        "kid": record.kid,
        "owner": record.owner,
        "team": record.team,
        "project": record.project,
        "label": record.label,
        "status": record.effective_status().value,
        "created_at": record.created_at,
        "expires_at": record.expires_at,
        "revoked_at": record.revoked_at,
        "superseded_at": record.superseded_at,
        "superseded_by_kid": record.superseded_by_kid,
        "supersedes_kid": record.supersedes_kid,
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


async def _append_admin_lifecycle_event(
    usage_store: RedisUsageStore,
    *,
    actor: dict[str, str],
    action: Literal["issue", "revoke", "supersede"],
    route: str,
    correlation_id: str,
    record: SecretRecord,
    replaces_kid: str | None = None,
) -> None:
    event = UsageEvent(
        event_kind=UsageEventKind.ADMIN_LIFECYCLE,
        correlation_id=correlation_id,
        route=route,
        kid=record.kid,
        owner=record.owner,
        team=record.team,
        project=record.project,
        actor=actor,
        action=action,
        status_after=record.effective_status().value,
        label=record.label,
        revoked_at=record.revoked_at,
        superseded_at=record.superseded_at,
        superseded_by_kid=record.superseded_by_kid,
        replaces_kid=replaces_kid,
    )
    try:
        await usage_store.append(event)
    except Exception:
        logger.exception(
            "lag_admin_lifecycle_event_append_failed",
            extra={
                "lag_event_kind": event.event_kind.value,
                "lag_action": event.action,
                "lag_correlation_id": event.correlation_id,
                "lag_route": event.route,
                "lag_kid": event.kid,
            },
        )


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
    parts = generate_gateway_secret()
    try:
        record = await vault.create_secret_record(
            parts=parts,
            pepper=settings.secret_pepper,
            owner=payload.owner,
            team=payload.team,
            project=payload.project,
            label=payload.label,
            ttl_seconds=_secret_ttl_seconds(),
        )
    except DuplicateActiveSecretError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "active_secret_exists") from exc

    await _append_admin_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="issue",
        route="/admin/secrets",
        correlation_id=new_correlation_id(),
        record=record,
    )
    return _secret_issue_response(record, parts.raw_secret)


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
    record = await vault.revoke_secret(kid)
    if record is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "secret_not_found")
    await _append_admin_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="revoke",
        route=f"/admin/secrets/{kid}/revoke",
        correlation_id=new_correlation_id(),
        record=record,
    )
    return _secret_metadata(record)


@router.post(
    "/secrets/{kid}/reissue",
    response_model=SecretIssueResponse,
)
async def reissue_secret(
    kid: str,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    parts = generate_gateway_secret()
    try:
        result: ReissueSecretResult = await vault.reissue_secret_record(
            kid=kid,
            parts=parts,
            pepper=settings.secret_pepper,
            ttl_seconds=_secret_ttl_seconds(),
        )
    except SecretNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "secret_not_found") from exc
    except SecretLifecycleConflictError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, f"{exc.status.value}_secret") from exc
    except DuplicateActiveSecretError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "active_secret_exists") from exc

    correlation_id = new_correlation_id()
    await _append_admin_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="supersede",
        route=f"/admin/secrets/{kid}/reissue",
        correlation_id=correlation_id,
        record=result.old_record,
    )
    await _append_admin_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="issue",
        route=f"/admin/secrets/{kid}/reissue",
        correlation_id=correlation_id,
        record=result.new_record,
        replaces_kid=result.old_record.kid,
    )
    return _secret_issue_response(result.new_record, parts.raw_secret)


@router.get(
    "/usage",
    response_model=UsageListResponse,
)
async def list_usage(
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    event_kind: Annotated[Literal["proxy_usage", "admin_lifecycle"] | None, Query()] = None,
    action: Annotated[str | None, Query(min_length=1)] = None,
    kid: Annotated[str | None, Query(min_length=1)] = None,
    owner: Annotated[str | None, Query(min_length=1)] = None,
    team: Annotated[str | None, Query(min_length=1)] = None,
    project: Annotated[str | None, Query()] = None,
) -> dict[str, object]:
    events = await usage_store.query(
        limit=limit,
        event_kind=event_kind,
        action=action,
        kid=kid,
        owner=owner,
        team=team,
        project=project,
    )
    return {"events": events}
