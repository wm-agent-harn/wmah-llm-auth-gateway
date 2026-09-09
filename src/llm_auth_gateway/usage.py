from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from redis.asyncio import Redis


CANONICAL_EMPTY_PROJECT = ""


class UsageEventKind(StrEnum):
    PROXY_USAGE = "proxy_usage"
    ADMIN_LIFECYCLE = "admin_lifecycle"
    CONSOLE_LIFECYCLE = "console_lifecycle"


class UsageEventType(StrEnum):
    ATTEMPT = "attempt"
    OUTCOME = "outcome"


UsageEventPhase = UsageEventType


class ConsoleLifecycleAction(StrEnum):
    CREATE = "create"
    RESET = "reset"
    DELETE = "delete"
    OFFBOARD = "offboard"


class AdminLifecycleAction(StrEnum):
    ISSUE = "issue"
    REVOKE = "revoke"
    SUPERSEDE = "supersede"


@dataclass(frozen=True)
class UsageEvent:
    correlation_id: str
    route: str
    kid: str | None = None
    owner: str | None = None
    team: str | None = None
    project: str | None = None
    occurred_at: str = ""
    event_kind: UsageEventKind = UsageEventKind.PROXY_USAGE
    phase: UsageEventPhase | None = None
    event_type: UsageEventType | None = None
    subject_id: str | None = None
    subject_type: str | None = None
    model: str | None = None
    result: str | None = None
    http_status: int | None = None
    error_category: str | None = None
    provider_status_code: int | None = None
    provider_usage: dict[str, object] | None = None
    actor: dict[str, str] | None = None
    action: str | None = None
    status_after: str | None = None
    label: str | None = None
    revoked_at: str | None = None
    superseded_at: str | None = None
    superseded_by_kid: str | None = None
    replaces_kid: str | None = None

    def __post_init__(self) -> None:
        owner = self.owner if self.owner is not None else self.subject_id
        team = self.team if self.team is not None else self.subject_type
        phase = self.phase
        event_type = self.event_type
        if phase is None and event_type is not None:
            phase = UsageEventPhase(event_type.value)
        if event_type is None and phase is not None:
            event_type = UsageEventType(phase.value)

        if self.event_kind == UsageEventKind.PROXY_USAGE and phase is None:
            raise ValueError("proxy usage events require a phase")
        if self.event_kind == UsageEventKind.ADMIN_LIFECYCLE:
            missing_fields = [
                name
                for name, value in {
                    "actor": self.actor,
                    "action": self.action,
                    "status_after": self.status_after,
                }.items()
                if value in (None, "")
            ]
            if missing_fields:
                raise ValueError(
                    "admin lifecycle events require " + ", ".join(sorted(missing_fields))
                )

        if self.event_kind == UsageEventKind.CONSOLE_LIFECYCLE:
            missing_console = [
                name
                for name, value in {"actor": self.actor, "action": self.action}.items()
                if value in (None, "")
            ]
            if missing_console:
                raise ValueError(
                    "console lifecycle events require " + ", ".join(sorted(missing_console))
                )

        object.__setattr__(self, "owner", owner)
        object.__setattr__(self, "team", team)
        object.__setattr__(self, "project", project_or_none(self.project))
        object.__setattr__(self, "subject_id", owner)
        object.__setattr__(self, "subject_type", team)
        object.__setattr__(self, "phase", phase)
        object.__setattr__(self, "event_type", event_type)

    def to_redis_fields(self) -> dict[str, str]:
        occurred_at = self.occurred_at or datetime.now(UTC).isoformat()
        fields: dict[str, str] = {
            "event_kind": self.event_kind.value,
            "correlation_id": self.correlation_id,
            "route": self.route,
            "kid": self.kid or "",
            "owner": self.owner or "",
            "team": self.team or "",
            "project": canonical_project_key(self.project),
            "occurred_at": occurred_at,
            "created_at": occurred_at,
        }
        if self.event_kind == UsageEventKind.PROXY_USAGE and self.phase is not None:
            fields["phase"] = self.phase.value
            fields["event_type"] = self.phase.value

        optional_values: dict[str, object | None] = {
            "model": self.model,
            "result": self.result,
            "http_status": self.http_status,
            "error_category": self.error_category,
            "provider_status_code": self.provider_status_code,
            "provider_usage": self.provider_usage,
            "actor": self.actor,
            "action": self.action,
            "status_after": self.status_after,
            "label": self.label,
            "revoked_at": self.revoked_at,
            "superseded_at": self.superseded_at,
            "superseded_by_kid": self.superseded_by_kid,
            "replaces_kid": self.replaces_kid,
        }
        for key, value in optional_values.items():
            if value is None:
                continue
            if isinstance(value, dict):
                fields[key] = json.dumps(value, sort_keys=True, separators=(",", ":"))
            else:
                fields[key] = str(value)
        return fields


def new_correlation_id() -> str:
    return uuid4().hex


def usage_stream_key(key_prefix: str) -> str:
    return f"{key_prefix}:usage:stream"


class RedisUsageStore:
    def __init__(self, redis: Redis, key_prefix: str) -> None:
        self._redis = redis
        self._stream_key = usage_stream_key(key_prefix)
        self._logger = logging.getLogger("llm_auth_gateway.audit")

    @property
    def stream_key(self) -> str:
        return self._stream_key

    async def append(self, event: UsageEvent) -> str:
        fields = event.to_redis_fields()
        self._logger.info(
            "lag_usage_event",
            extra={
                "lag_event_kind": fields["event_kind"],
                "lag_event_type": fields.get("phase"),
                "lag_action": fields.get("action"),
                "lag_correlation_id": fields["correlation_id"],
                "lag_route": fields["route"],
                "lag_result": fields.get("result"),
                "lag_http_status": fields.get("http_status"),
            },
        )
        return await self._redis.xadd(self._stream_key, fields)

    async def query(
        self,
        *,
        subject_id: str | None = None,
        subject_type: str | None = None,
        event_kind: str | None = None,
        action: str | None = None,
        kid: str | None = None,
        owner: str | None = None,
        team: str | None = None,
        project: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, object | str | int | None]]:
        entries = await self._redis.xrange(self._stream_key)
        target_owner = owner if owner is not None else subject_id
        target_team = team if team is not None else subject_type
        target_project_key = canonical_project_key(project) if project is not None else None

        filtered: list[dict[str, object | str | int | None]] = []
        for entry_id, fields in entries:
            event = _normalize_event(entry_id, fields)
            if event_kind is not None and event["event_kind"] != event_kind:
                continue
            if action is not None and event.get("action") != action:
                continue
            if kid is not None and event.get("kid") != kid:
                continue
            if target_owner is not None and event.get("owner") != target_owner:
                continue
            if target_team is not None and event.get("team") != target_team:
                continue
            if target_project_key is not None and canonical_project_key(event.get("project")) != target_project_key:
                continue
            filtered.append(event)
        return filtered[:limit]


def canonical_project_key(project: str | None) -> str:
    return project if project else CANONICAL_EMPTY_PROJECT


def project_or_none(project: str | None) -> str | None:
    return project if project else None


def _parse_int(value: str | None) -> int | None:
    if value in (None, ""):
        return None
    return int(value)


def _parse_json_dict(value: str | None) -> dict[str, object] | None:
    if value in (None, ""):
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_event(
    entry_id: str,
    fields: dict[str, str],
) -> dict[str, object | str | int | None]:
    event_kind = fields.get("event_kind", UsageEventKind.PROXY_USAGE.value)
    owner = fields.get("owner") or fields.get("subject_id") or None
    team = fields.get("team") or fields.get("subject_type") or None
    project = project_or_none(fields.get("project"))
    occurred_at = fields.get("occurred_at") or fields.get("created_at") or ""
    event: dict[str, object | str | int | None] = {
        "id": entry_id,
        "event_kind": event_kind,
        "occurred_at": occurred_at,
        "created_at": occurred_at,
        "correlation_id": fields.get("correlation_id", ""),
        "route": fields.get("route", ""),
        "kid": fields.get("kid") or None,
        "owner": owner,
        "team": team,
        "project": project,
    }

    if event_kind == UsageEventKind.PROXY_USAGE.value:
        phase = fields.get("phase") or fields.get("event_type")
        if phase is None:
            raise ValueError("proxy usage record is missing phase/event_type")
        event.update(
            {
                "phase": phase,
                "event_type": phase,
                "action": fields.get("action") or None,
                "actor": None,
                "model": fields.get("model") or None,
                "result": fields.get("result") or None,
                "http_status": _parse_int(fields.get("http_status")),
                "error_category": fields.get("error_category") or None,
                "provider_status_code": _parse_int(fields.get("provider_status_code")),
                "provider_usage": _parse_json_dict(fields.get("provider_usage")),
            }
        )
    else:
        event.update(
            {
                "phase": None,
                "event_type": None,
                "actor": _parse_json_dict(fields.get("actor")),
                "action": fields.get("action") or None,
                "status_after": fields.get("status_after") or None,
                "label": fields.get("label") or None,
                "revoked_at": fields.get("revoked_at") or None,
                "superseded_at": fields.get("superseded_at") or None,
                "superseded_by_kid": fields.get("superseded_by_kid") or None,
                "replaces_kid": fields.get("replaces_kid") or None,
            }
        )
    return event
