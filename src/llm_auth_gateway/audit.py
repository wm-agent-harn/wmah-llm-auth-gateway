from __future__ import annotations

import logging
from typing import Literal

from llm_auth_gateway.usage import RedisUsageStore, UsageEvent, UsageEventKind
from llm_auth_gateway.vault import SecretRecord


logger = logging.getLogger("llm_auth_gateway.audit")


async def append_lifecycle_event(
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
