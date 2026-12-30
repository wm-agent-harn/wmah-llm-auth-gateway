from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from urllib.parse import quote

from redis.asyncio import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import WatchError

from llm_auth_gateway.secrets import SecretParts, secret_hmac


SECONDS_PER_DAY = 24 * 60 * 60
DEFAULT_SECRET_TTL_SECONDS = 30 * SECONDS_PER_DAY
# Upper bound on an admin-chosen lifetime (#60). The console path never chooses one.
MAX_SECRET_TTL_DAYS = 365
# How long a reissue may keep the replaced key working (#130), never past the key's own expiry.
REISSUE_GRACE = timedelta(hours=24)
CANONICAL_EMPTY_PROJECT = ""


class SecretStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class DuplicateActiveSecretError(Exception):
    def __init__(self, record: "SecretRecord") -> None:
        self.record = record
        super().__init__("duplicate active secret scope")


class PreviousKeyStillValidError(Exception):
    """`record` was replaced in this scope and still works, so nothing in it can be reissued."""

    def __init__(self, record: "SecretRecord") -> None:
        self.record = record
        super().__init__("a replaced key of this scope still works")


class SecretLifecycleConflictError(Exception):
    def __init__(self, kid: str, status: SecretStatus) -> None:
        self.kid = kid
        self.status = status
        super().__init__(f"secret {kid} is not reissuable from state {status.value}")


class SecretNotFoundError(Exception):
    def __init__(self, kid: str) -> None:
        self.kid = kid
        super().__init__(f"secret {kid} was not found")


@dataclass(frozen=True)
class SecretRecord:
    kid: str
    owner: str
    team: str
    project_key: str
    label: str | None
    secret_hash: str
    status: SecretStatus
    created_at: str
    expires_at: str
    revoked_at: str | None
    superseded_at: str | None
    superseded_by_kid: str | None
    supersedes_kid: str | None
    # The key that replaced this one while it was left working (#130). Not `superseded_by_kid`:
    # any value there blocks a key at once, in every version that has read these records.
    replaced_by_kid: str | None = None

    @property
    def project(self) -> str | None:
        return self.project_key or None

    @property
    def subject_id(self) -> str:
        return self.owner

    @property
    def subject_type(self) -> str:
        return self.team

    @property
    def scope_tuple(self) -> tuple[str, str, str]:
        return (self.owner, self.team, self.project_key)

    @property
    def successor_kid(self) -> str | None:
        """The key that replaced this one, whether or not this one was left working."""
        return self.superseded_by_kid or self.replaced_by_kid

    def grace_until(self, at: datetime) -> str | None:
        """When this key stops working, if it was replaced and still works at `at`."""
        if self.replaced_by_kid and self.effective_status(at=at) is SecretStatus.ACTIVE:
            return self.expires_at
        return None

    def lifetime_seconds(self) -> int:
        """The lifetime this key was issued with, which a reissue carries over by default.

        Not that of a key left working when it was replaced: its expiry was brought forward and
        the one it was issued with is gone. No such key is ever reissued.
        """
        issued = datetime.fromisoformat(self.created_at)
        return int((datetime.fromisoformat(self.expires_at) - issued).total_seconds())

    def effective_status(self, *, at: datetime | None = None) -> SecretStatus:
        now = at or datetime.now(UTC)
        if self.revoked_at:
            return SecretStatus.REVOKED
        if self.superseded_at or self.superseded_by_kid or self.status == SecretStatus.SUPERSEDED:
            return SecretStatus.SUPERSEDED
        if datetime.fromisoformat(self.expires_at) <= now:
            return SecretStatus.EXPIRED
        return SecretStatus.ACTIVE

    @classmethod
    def from_redis(cls, data: dict[str, str]) -> "SecretRecord":
        return cls(
            kid=data["kid"],
            owner=data.get("owner") or data["subject_id"],
            team=data.get("team") or data["subject_type"],
            project_key=canonical_project_key(data.get("project") or data.get("project_key")),
            label=data.get("label") or None,
            secret_hash=data["secret_hash"],
            status=SecretStatus(data["status"]),
            created_at=data["created_at"],
            expires_at=data["expires_at"],
            revoked_at=data.get("revoked_at") or None,
            superseded_at=data.get("superseded_at") or None,
            superseded_by_kid=data.get("superseded_by_kid") or None,
            supersedes_kid=data.get("supersedes_kid") or None,
            replaced_by_kid=data.get("replaced_by_kid") or None,
        )

    def public_dict(self) -> dict[str, str | None]:
        return {
            "kid": self.kid,
            "owner": self.owner,
            "team": self.team,
            "project": self.project,
            "project_key": self.project_key,
            "label": self.label,
            "status": self.effective_status().value,
            "stored_status": self.status.value,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "superseded_at": self.superseded_at,
            "superseded_by_kid": self.superseded_by_kid,
            "supersedes_kid": self.supersedes_kid,
        }


@dataclass(frozen=True)
class ReissueSecretResult:
    old_record: SecretRecord
    new_record: SecretRecord
    # What this reissue wrote, whatever has happened to the old key since. None: blocked at once.
    grace_until: str | None = None


def canonical_project_key(project: str | None) -> str:
    return project if project else CANONICAL_EMPTY_PROJECT


def remaining_days(record: SecretRecord, now: datetime) -> int | None:
    """Days left on a key that is active at `now`, any part of a day counted as a whole one.

    None for every other status. Active means `expires_at > now`, so a value that is not
    None is at least 1. This is the admin app's rule too, so the console and the admin key
    list show the same number for the same key. `now` is a parameter so a caller reporting
    the status as well reads both against one clock.
    """
    if record.effective_status(at=now) is not SecretStatus.ACTIVE:
        return None
    expires_at = datetime.fromisoformat(record.expires_at)
    return max(0, math.ceil((expires_at - now).total_seconds() / SECONDS_PER_DAY))


class RedisVault:
    def __init__(self, redis: Redis, key_prefix: str) -> None:
        self._redis = redis
        self._prefix = key_prefix

    def secret_key(self, kid: str) -> str:
        return f"{self._prefix}:secret:{kid}"

    @property
    def all_secrets_key(self) -> str:
        return f"{self._prefix}:secrets"

    def subject_secrets_key(self, subject_type: str, subject_id: str) -> str:
        return f"{self._prefix}:subject:{_scope_part(subject_type)}:{_scope_part(subject_id)}:secrets"

    def scope_active_key(self, owner: str, team: str, project: str | None = None) -> str:
        project_key = canonical_project_key(project)
        return f"{self._prefix}:scope:{_scope_part(owner)}:{_scope_part(team)}:{_scope_part(project_key)}:active"

    async def create_secret_record(
        self,
        *,
        parts: SecretParts,
        pepper: str,
        owner: str | None = None,
        team: str | None = None,
        project: str | None = None,
        subject_id: str | None = None,
        subject_type: str | None = None,
        label: str | None,
        ttl_seconds: int = DEFAULT_SECRET_TTL_SECONDS,
        check: Callable[[Pipeline], Awaitable[None]] | None = None,
    ) -> SecretRecord:
        """Store a new key, unless its scope already holds an active one.

        `check` reads what the key depends on through the pipeline it is given, watching it,
        and raises to refuse the key. A change to that before the key is stored runs it again.
        """
        owner_value, team_value, project_key = self._resolve_scope(
            owner=owner,
            team=team,
            project=project,
            subject_id=subject_id,
            subject_type=subject_type,
        )
        record = self._new_record(
            parts=parts,
            pepper=pepper,
            owner=owner_value,
            team=team_value,
            project_key=project_key,
            label=label,
            ttl_seconds=ttl_seconds,
        )
        scope_key = self.scope_active_key(owner_value, team_value, project_key)

        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    if check is not None:
                        await check(pipe)
                    await pipe.watch(scope_key)
                    active_kid = await pipe.get(scope_key)
                    if active_kid:
                        active_record = await self.get_secret_record(active_kid)
                        if active_record is not None and active_record.effective_status() == SecretStatus.ACTIVE:
                            raise DuplicateActiveSecretError(active_record)
                    pipe.multi()
                    pipe.hset(self.secret_key(record.kid), mapping=self._record_mapping(record))
                    pipe.sadd(self.all_secrets_key, record.kid)
                    pipe.sadd(self.subject_secrets_key(record.team, record.owner), record.kid)
                    pipe.set(scope_key, record.kid)
                    await pipe.execute()
                    return record
                except WatchError:
                    continue

    async def get_secret_record(self, kid: str) -> SecretRecord | None:
        data = await self._redis.hgetall(self.secret_key(kid))
        if not data:
            return None
        return SecretRecord.from_redis(data)

    async def revoke_secret(self, kid: str) -> SecretRecord | None:
        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    record_key = self.secret_key(kid)
                    await pipe.watch(record_key)
                    data = await pipe.hgetall(record_key)
                    if not data:
                        return None
                    record = SecretRecord.from_redis(data)
                    current_status = record.effective_status()
                    if current_status in {SecretStatus.REVOKED, SecretStatus.SUPERSEDED}:
                        return record

                    scope_key = self.scope_active_key(*record.scope_tuple)
                    await pipe.watch(scope_key)
                    active_kid = await pipe.get(scope_key)
                    revoked_at = datetime.now(UTC).isoformat()
                    pipe.multi()
                    pipe.hset(
                        record_key,
                        mapping={
                            "status": SecretStatus.REVOKED.value,
                            "revoked_at": revoked_at,
                        },
                    )
                    if active_kid == kid:
                        pipe.delete(scope_key)
                    await pipe.execute()
                    return await self.get_secret_record(kid)
                except WatchError:
                    continue

    async def reissue_secret_record(
        self,
        *,
        kid: str,
        parts: SecretParts,
        pepper: str,
        ttl_seconds: int | None = None,
        keep_old_key: bool = False,
    ) -> ReissueSecretResult:
        # None carries the replaced key's lifetime over. A 30-day default here would silently
        # shorten a key that was issued for longer, the moment it is rotated (#60).
        while True:
            now = datetime.now(UTC)
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    record_key = self.secret_key(kid)
                    await pipe.watch(record_key)
                    data = await pipe.hgetall(record_key)
                    if not data:
                        raise SecretNotFoundError(kid)
                    old_record = SecretRecord.from_redis(data)
                    old_status = old_record.effective_status(at=now)
                    if old_status != SecretStatus.ACTIVE:
                        raise SecretLifecycleConflictError(kid, old_status)

                    scope_key = self.scope_active_key(*old_record.scope_tuple)
                    await pipe.watch(scope_key)
                    active_kid = await pipe.get(scope_key)
                    # Whichever key is asked for and however: blocking one of two working keys
                    # would leave the operator believing that both are blocked. The records need
                    # no WATCH, since whatever adds a working key to the scope writes scope_key.
                    for record in await self.list_secret_records_for_subject(
                        team=old_record.team, owner=old_record.owner
                    ):
                        if record.project_key == old_record.project_key and record.grace_until(now):
                            raise PreviousKeyStillValidError(record)
                    if active_kid != old_record.kid:
                        active_record = await self.get_secret_record(active_kid) if active_kid else None
                        if active_record is not None and active_record.effective_status() == SecretStatus.ACTIVE:
                            raise DuplicateActiveSecretError(active_record)
                        raise SecretLifecycleConflictError(kid, SecretStatus.SUPERSEDED)

                    new_record = self._new_record(
                        parts=parts,
                        pepper=pepper,
                        owner=old_record.owner,
                        team=old_record.team,
                        project_key=old_record.project_key,
                        label=old_record.label,
                        ttl_seconds=(
                            old_record.lifetime_seconds() if ttl_seconds is None else ttl_seconds
                        ),
                        supersedes_kid=old_record.kid,
                    )
                    replaced_at = datetime.now(UTC)
                    grace_until = None
                    if keep_old_key:
                        # Every version refuses a key past its expiry, so this one needs nothing
                        # else to stop. min(): the choice never makes a key last longer.
                        own_expiry = datetime.fromisoformat(old_record.expires_at)
                        grace_until = min(replaced_at + REISSUE_GRACE, own_expiry).isoformat()
                        replaced = {"expires_at": grace_until, "replaced_by_kid": new_record.kid}
                    else:
                        replaced = {
                            "status": SecretStatus.SUPERSEDED.value,
                            "superseded_at": replaced_at.isoformat(),
                            "superseded_by_kid": new_record.kid,
                        }

                    pipe.multi()
                    pipe.hset(self.secret_key(new_record.kid), mapping=self._record_mapping(new_record))
                    pipe.sadd(self.all_secrets_key, new_record.kid)
                    pipe.sadd(self.subject_secrets_key(new_record.team, new_record.owner), new_record.kid)
                    pipe.hset(record_key, mapping=replaced)
                    pipe.set(scope_key, new_record.kid)
                    await pipe.execute()
                    updated_old = await self.get_secret_record(old_record.kid)
                    updated_new = await self.get_secret_record(new_record.kid)
                    if updated_old is None or updated_new is None:
                        raise RuntimeError("atomic reissue committed but reread failed")
                    return ReissueSecretResult(
                        old_record=updated_old,
                        new_record=updated_new,
                        grace_until=grace_until,
                    )
                except WatchError:
                    continue

    async def list_secret_records(self, *, exclude: Collection[str] = ()) -> list[SecretRecord]:
        """Every record, except those of the kids in `exclude`, which are not read."""
        kids = sorted((await self._redis.smembers(self.all_secrets_key)).difference(exclude))
        records: list[SecretRecord] = []
        for kid in kids:
            record = await self.get_secret_record(kid)
            if record is not None:
                records.append(record)
        records.sort(key=lambda record: (record.created_at, record.kid))
        return records

    async def list_secret_records_for_subject(
        self, *, team: str, owner: str
    ) -> list[SecretRecord]:
        """One subject's records, read from the per-subject index.

        Lives here rather than as a filter in the caller for two reasons. The index is
        already maintained transactionally alongside every write, so reading it is O(this
        subject's keys) instead of O(every key ever issued — nothing is ever removed from
        the global set). And the ownership predicate belongs in the file that owns the key
        layout: a filter in a router is one deleted line away from listing everyone's keys.

        The owner/team re-check is redundant against a correctly maintained index and is
        kept deliberately, so the isolation property does not depend on the index being
        pristine.
        """
        kids = sorted(await self._redis.smembers(self.subject_secrets_key(team, owner)))
        records: list[SecretRecord] = []
        for kid in kids:
            record = await self.get_secret_record(kid)
            if record is not None and record.owner == owner and record.team == team:
                records.append(record)
        records.sort(key=lambda record: (record.created_at, record.kid))
        return records

    def _resolve_scope(
        self,
        *,
        owner: str | None,
        team: str | None,
        project: str | None,
        subject_id: str | None,
        subject_type: str | None,
    ) -> tuple[str, str, str]:
        owner_value = owner if owner is not None else subject_id
        team_value = team if team is not None else subject_type
        if not owner_value:
            raise ValueError("owner is required")
        if not team_value:
            raise ValueError("team is required")
        return owner_value, team_value, canonical_project_key(project)

    def _new_record(
        self,
        *,
        parts: SecretParts,
        pepper: str,
        owner: str,
        team: str,
        project_key: str,
        label: str | None,
        ttl_seconds: int,
        supersedes_kid: str | None = None,
    ) -> SecretRecord:
        now = datetime.now(UTC)
        return SecretRecord(
            kid=parts.kid,
            owner=owner,
            team=team,
            project_key=project_key,
            label=label,
            secret_hash=secret_hmac(pepper, parts.raw_secret),
            status=SecretStatus.ACTIVE,
            created_at=now.isoformat(),
            expires_at=(now + timedelta(seconds=ttl_seconds)).isoformat(),
            revoked_at=None,
            superseded_at=None,
            superseded_by_kid=None,
            supersedes_kid=supersedes_kid,
        )

    def _record_mapping(self, record: SecretRecord) -> dict[str, str]:
        return {
            "kid": record.kid,
            "owner": record.owner,
            "team": record.team,
            "project": record.project_key,
            "project_key": record.project_key,
            "subject_id": record.owner,
            "subject_type": record.team,
            "label": record.label or "",
            "secret_hash": record.secret_hash,
            "status": record.status.value,
            "created_at": record.created_at,
            "expires_at": record.expires_at,
            "revoked_at": record.revoked_at or "",
            "superseded_at": record.superseded_at or "",
            "superseded_by_kid": record.superseded_by_kid or "",
            "supersedes_kid": record.supersedes_kid or "",
        }


def _scope_part(value: str) -> str:
    return quote(value, safe="")
