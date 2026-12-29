from __future__ import annotations

import logging
from typing import Literal

from llm_auth_gateway.usage import RedisUsageStore, UsageEvent, UsageEventKind
from llm_auth_gateway.vault import SecretRecord, SecretStatus


logger = logging.getLogger("llm_auth_gateway.audit")


async def _append_or_log(usage_store: RedisUsageStore, event: UsageEvent, log_event: str) -> None:
    """Append, or record the loss and let the caller's mutation stand.

    Both emitters share this so the failure policy has one home: the mutation is already
    committed by the time an event is written, and failing the request here would strand it
    (`#1`). What the ledger loses instead is tracked in `#54`.
    """
    try:
        await usage_store.append(event)
    except Exception:
        # Counted before it is logged, so the ledger's own account of the gap does not depend
        # on anyone reading the log (#54 option B).
        lost = usage_store.record_loss(event)
        logger.exception(
            log_event,
            extra={
                "lag_lost_event_count": lost,
                "lag_event_kind": event.event_kind.value,
                "lag_action": event.action,
                "lag_correlation_id": event.correlation_id,
                "lag_route": event.route,
                "lag_kid": event.kid,
                "lag_owner": event.owner,
            },
        )


async def append_lifecycle_event(
    usage_store: RedisUsageStore,
    *,
    actor: dict[str, str],
    action: Literal["issue", "revoke", "supersede"],
    route: str,
    correlation_id: str,
    record: SecretRecord,
    replaces_kid: str | None = None,
    grace_until: str | None = None,
) -> None:
    # A replaced key left working (#130) is recorded as replaced: no event follows when it stops,
    # so a reader who takes a key's last event for its state would count it as active for good.
    status_after = (
        SecretStatus.SUPERSEDED if action == "supersede" else record.effective_status()
    )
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
        status_after=status_after.value,
        label=record.label,
        revoked_at=record.revoked_at,
        superseded_at=record.superseded_at,
        superseded_by_kid=record.successor_kid,
        replaces_kid=replaces_kid,
        grace_until=grace_until,
    )
    await _append_or_log(usage_store, event, "lag_admin_lifecycle_event_append_failed")


async def append_console_lifecycle_event(
    usage_store: RedisUsageStore,
    *,
    actor: dict[str, str],
    action: Literal["create", "reset", "delete", "offboard"],
    route: str,
    correlation_id: str,
    username: str,
    team: str | None,
) -> None:
    """Record a console ACCOUNT event, which is not a key event.

    Its own `event_kind` rather than a widened `admin_lifecycle`: an account has no key, so
    an account event carries neither a `SecretRecord` nor a `status_after`, and making those
    optional would cost the key events the invariant that every one of them names a key
    state. Downstream absorbs a third kind unchanged -- the sink promotes `event_kind` as a
    plain string and keeps the whole entry in `raw` (`wmah-data` `V003__lag_audit_schema`).

    `owner` carries the username because that is already what a key issued from this account
    records (`console.py` passes `owner=account.username`), so a single `owner` filter
    answers for the account and for the keys it held.
    """
    event = UsageEvent(
        event_kind=UsageEventKind.CONSOLE_LIFECYCLE,
        correlation_id=correlation_id,
        route=route,
        owner=username,
        team=team,
        actor=actor,
        action=action,
    )
    await _append_or_log(usage_store, event, "lag_console_lifecycle_event_append_failed")
