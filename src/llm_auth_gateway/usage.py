from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from redis.asyncio import Redis
from redis.asyncio.client import Pipeline


CANONICAL_EMPTY_PROJECT = ""
# How many stream entries one read of a usage query takes.
QUERY_BATCH_SIZE = 500


class UsageEventKind(StrEnum):
    PROXY_USAGE = "proxy_usage"
    ADMIN_LIFECYCLE = "admin_lifecycle"
    CONSOLE_LIFECYCLE = "console_lifecycle"
    LEDGER_GAP = "ledger_gap"
    MODEL_LIFECYCLE = "model_lifecycle"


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


class ModelLifecycleAction(StrEnum):
    ADD = "add"
    UPDATE = "update"
    STOP = "stop"
    RESUME = "resume"
    IMPORT = "import"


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
    # ledger_gap only: how many events the stream refused, and when the gap opened.
    lost_event_count: int | None = None
    lost_window_start: str | None = None
    # Only on the outcome of a request handed to a provider, so its presence means "sent there".
    provider: str | None = None
    # model_lifecycle only: {field: [before, after]} for every field that changed.
    changes: dict[str, object] | None = None
    # Only on the supersede of a key left working (#130): when it stops.
    grace_until: str | None = None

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

        if self.event_kind == UsageEventKind.LEDGER_GAP:
            if not self.lost_event_count or self.lost_window_start in (None, ""):
                raise ValueError(
                    "ledger gap events require lost_event_count, lost_window_start"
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

        if self.event_kind == UsageEventKind.MODEL_LIFECYCLE:
            missing_model = [
                name
                for name, value in {
                    "actor": self.actor,
                    "action": self.action,
                    "model": self.model,
                    "changes": self.changes,
                }.items()
                if not value
            ]
            if missing_model:
                raise ValueError(
                    "model lifecycle events require " + ", ".join(sorted(missing_model))
                )

        if self.provider is not None and (
            self.event_kind != UsageEventKind.PROXY_USAGE or phase != UsageEventPhase.OUTCOME
        ):
            raise ValueError("only a proxy outcome names a provider")

        if self.grace_until is not None and (
            self.event_kind != UsageEventKind.ADMIN_LIFECYCLE
            or self.action != AdminLifecycleAction.SUPERSEDE
        ):
            raise ValueError("only a supersede says until when a key works")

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
            "lost_event_count": self.lost_event_count,
            "lost_window_start": self.lost_window_start,
            "provider": self.provider,
            "changes": self.changes,
            "grace_until": self.grace_until,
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
        self._lost_event_count = 0
        self._gap_window_start: str | None = None
        self._gap_lock = asyncio.Lock()

    @property
    def stream_key(self) -> str:
        return self._stream_key

    @property
    def lost_event_count(self) -> int:
        """LIFECYCLE events this process could not append and has not yet reported.

        Not every lost append is counted here, and the difference is deliberate. Only the
        swallowed ones are: `audit.py` keeps a lifecycle failure from failing a request whose
        mutation is already committed (`#1`), so that loss would otherwise be invisible.
        A proxy usage append (`routers/openai.py`) is not wrapped -- its failure reaches the
        client as a failover response -- so it is neither swallowed nor counted, because
        nothing about it is silent.

        In-process on purpose: the append failed because the stream was unreachable, so a
        counter kept in that same stream would be lost by the same fault. The consequence is
        stated rather than hidden -- see `record_loss`.
        """
        return self._lost_event_count

    def record_loss(self, event: UsageEvent) -> int:
        """Count an event the stream refused. Returns the running total.

        Counting is not reporting. The ledger cannot be told about a gap while it is the
        thing that is unreachable, so the report is deferred to the next successful append
        (`_flush_gap_marker`). If this process dies first, the count dies with it and the
        only surviving trace is the structured ERROR log emitted by the caller -- that is the
        residual hole of this design, and it is documented in the stream contract rather than
        left for a reader to discover.
        """
        self._lost_event_count += 1
        if self._gap_window_start is None:
            self._gap_window_start = datetime.now(UTC).isoformat()
        return self._lost_event_count

    async def append(self, event: UsageEvent) -> str:
        entry_id = await self._xadd(event)
        # Only now, with a working stream proven by the line above, can a pending gap be
        # reported. Ordering matters: reporting first would fail for the same reason the
        # lost appends did.
        await self._flush_gap_marker()
        return entry_id

    async def commit(self, pipe: Pipeline, events: Sequence[UsageEvent]) -> None:
        """Queue `events` on the caller's open MULTI and execute it: what it holds and its events
        are stored together, or not at all.

        The exception to committing first and counting a lost event (`audit.py`), for a change
        whose event is the only record of what it replaced (`model_table.py`).
        """
        entries = [event.to_redis_fields() for event in events]
        for fields in entries:
            pipe.xadd(self._stream_key, fields)
        await pipe.execute()
        for fields in entries:
            self._log(fields)
        await self._flush_gap_marker()

    async def _xadd(self, event: UsageEvent) -> str:
        fields = event.to_redis_fields()
        self._log(fields)
        return await self._redis.xadd(self._stream_key, fields)

    def _log(self, fields: dict[str, str]) -> None:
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
                "lag_error_category": fields.get("error_category"),
            },
        )

    async def _flush_gap_marker(self) -> None:
        """Tell the ledger what it missed -- once, and without erasing what it still owes.

        The lock is what makes "once" true, and the moment this runs is exactly the moment
        several requests finish together: Redis coming back lets every queued append succeed
        at once. The count is read before an `await` and settled after it, so without the
        lock each of those appends reports the whole backlog -- N markers each claiming N --
        and a loss recorded while a marker is in flight is erased by a blanket reset, which
        is the silent loss this whole feature exists to end.

        The fast path stays lock-free, so an append with no gap to report never contends.
        """
        if self._lost_event_count == 0:
            return
        async with self._gap_lock:
            reported = self._lost_event_count
            if reported == 0:
                # Another append reported the gap while this one waited for the lock.
                return
            occurred_at = datetime.now(UTC).isoformat()
            marker = UsageEvent(
                event_kind=UsageEventKind.LEDGER_GAP,
                correlation_id=new_correlation_id(),
                # The locus of a ledger gap is the stream itself, not any HTTP route.
                route=self._stream_key,
                action="gap",
                occurred_at=occurred_at,
                lost_event_count=reported,
                lost_window_start=self._gap_window_start,
            )
            try:
                await self._xadd(marker)
            except Exception:
                self._logger.exception(
                    "lag_ledger_gap_marker_append_failed",
                    extra={
                        "lag_lost_event_count": reported,
                        "lag_lost_window_start": self._gap_window_start,
                    },
                )
                return
            # Deduct what was reported rather than zeroing. A loss recorded during the
            # `await` above is not in `reported`, so it is still unreported and has to stay
            # pending; zeroing would drop exactly the events this marker never named.
            self._lost_event_count -= reported
            self._gap_window_start = (
                None
                if self._lost_event_count == 0
                # Leftovers arrived after this marker was built, so its own timestamp bounds
                # their window from below -- wider than the truth by at most one marker
                # write, never narrower.
                else occurred_at
            )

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
        correlation_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, object | str | int | None]]:
        """The newest `limit` events that match every filter given, oldest of them first.

        The stream is read backwards from its end, a batch at a time, until `limit` events
        match or it is exhausted, so the latest events are never the ones cut off (#111).
        """
        target_owner = owner if owner is not None else subject_id
        target_team = team if team is not None else subject_type
        target_project_key = canonical_project_key(project) if project is not None else None

        matched: list[dict[str, object | str | int | None]] = []
        async for entry_id, fields in self._newest_first():
            event = _normalize_event(entry_id, fields)
            if event_kind is not None and event["event_kind"] != event_kind:
                continue
            if correlation_id is not None and event["correlation_id"] != correlation_id:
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
            matched.append(event)
            if len(matched) == limit:
                break
        matched.reverse()
        return matched

    async def _newest_first(self) -> AsyncIterator[tuple[str, dict[str, str]]]:
        end = "+"
        while entries := await self._redis.xrevrange(
            self._stream_key, max=end, count=QUERY_BATCH_SIZE
        ):
            for entry in entries:
                yield entry
            # Exclusive: the next batch starts below the last entry read.
            end = f"({entries[-1][0]}"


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

    if event_kind == UsageEventKind.LEDGER_GAP.value:
        # Its own branch, unlike console_lifecycle: a gap marker carries two fields that no
        # other kind has, so the lifecycle field set below cannot stand in for it.
        event.update(
            {
                "phase": None,
                "event_type": None,
                "action": fields.get("action") or None,
                "lost_event_count": _parse_int(fields.get("lost_event_count")),
                "lost_window_start": fields.get("lost_window_start") or None,
            }
        )
    elif event_kind == UsageEventKind.MODEL_LIFECYCLE.value:
        # Its own branch for the same reason: a model and its changes, and no key.
        event.update(
            {
                "phase": None,
                "event_type": None,
                "actor": _parse_json_dict(fields.get("actor")),
                "action": fields.get("action") or None,
                "model": fields.get("model") or None,
                "changes": _parse_json_dict(fields.get("changes")),
            }
        )
    elif event_kind == UsageEventKind.PROXY_USAGE.value:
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
                "provider": fields.get("provider") or None,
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
                "grace_until": fields.get("grace_until") or None,
            }
        )
    return event
