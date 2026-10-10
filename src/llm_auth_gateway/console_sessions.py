from __future__ import annotations

import hashlib
import re
import secrets as secure_random
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

from redis.asyncio import Redis


SESSION_ID_PREFIX = "lag_cs"
SESSION_ID_BYTES = 32
# The sid arrives from a client cookie, so it is validated before it is ever interpolated
# into a Redis key — the same rule the account store applies to usernames.
SESSION_ID_PATTERN = re.compile(rf"^{SESSION_ID_PREFIX}_[A-Za-z0-9_-]{{22,64}}$")

SESSION_COOKIE_NAME = "lag_console_session"
IP_HASH_LENGTH = 16


def generate_session_id() -> str:
    return f"{SESSION_ID_PREFIX}_{secure_random.token_urlsafe(SESSION_ID_BYTES)}"


def hash_client_ip(client_host: str | None) -> str:
    """Bucket key for the primary lockout counter.

    Derived from `request.client.host` only. `X-Forwarded-For` is deliberately NOT consulted:
    uvicorn terminates TLS directly with no reverse proxy in front, so any forwarded header
    is attacker-controlled and trusting it would let one client mint unlimited fresh counter
    buckets — which defeats the counter entirely.

    Note that in the current deployment ports reach the outside world through an SSH tunnel,
    and sshd opens the connection to uvicorn from its own side. Every external client
    therefore shares one value here, so the primary counter behaves as per-username. The key
    shape is kept for a topology where source addresses are real; the per-IP separation is
    not claimed as a security property today.
    """
    return hashlib.sha256((client_host or "unknown").encode("utf-8")).hexdigest()[:IP_HASH_LENGTH]


def _key_part(value: str) -> str:
    return quote(value, safe="")


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class ConsoleSession:
    username: str
    auth_epoch: str
    created_at: str
    # Only the admin app's sessions carry one (#64). A console session stays the three
    # fields it always was; its CSRF defence is the Origin check, not a token.
    csrf_token: str | None = None


class RedisConsoleSessionStore:
    """Server-side sessions under `{prefix}:{namespace}:session:*`.

    The namespace keeps the admin app's sessions (#64, `"admin"`) apart from the developer
    console's (`"console"`): a console user and an operator may share a name, and neither
    may ever resolve the other's session.
    """

    def __init__(
        self, redis: Redis, key_prefix: str, *, ttl_seconds: int, namespace: str = "console"
    ) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._ttl_seconds = ttl_seconds
        self._namespace = namespace

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    def session_key(self, session_id: str) -> str:
        return f"{self._prefix}:{self._namespace}:session:{_key_part(session_id)}"

    async def create(
        self, *, username: str, auth_epoch: str, csrf_token: str | None = None
    ) -> str:
        """Mint a session. Uses a real Redis EXPIRE, unlike the secret records in vault.py.

        Secret records use a logical TTL because an expired record is still audit evidence
        that /admin/secrets must report. A session has the opposite requirement: it carries
        no audit value, there is no background reaper in this process, and a bug in a
        logical-expiry comparison would fail open. Real EXPIRE fails closed.
        """
        session_id = generate_session_id()
        mapping = {
            "username": username,
            "auth_epoch": auth_epoch,
            "created_at": _now(),
        }
        if csrf_token is not None:
            mapping["csrf_token"] = csrf_token
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hset(self.session_key(session_id), mapping=mapping)
            pipe.expire(self.session_key(session_id), self._ttl_seconds)
            await pipe.execute()
        return session_id

    async def get(self, session_id: str) -> ConsoleSession | None:
        if not SESSION_ID_PATTERN.match(session_id):
            return None
        data = await self._redis.hgetall(self.session_key(session_id))
        if not data:
            return None
        return ConsoleSession(
            username=data["username"],
            auth_epoch=data["auth_epoch"],
            created_at=data["created_at"],
            csrf_token=data.get("csrf_token"),
        )

    async def delete(self, session_id: str) -> None:
        if not SESSION_ID_PATTERN.match(session_id):
            return
        await self._redis.delete(self.session_key(session_id))


class RedisLoginLockout:
    """Two fixed-window failure counters.

    The window is anchored to the first failure (`EXPIRE ... NX`) rather than sliding, so a
    caller who keeps failing cannot extend a lockout indefinitely and AC-11 recovery happens
    at a bounded time.
    """

    def __init__(
        self,
        redis: Redis,
        key_prefix: str,
        *,
        threshold: int,
        global_threshold: int,
        window_seconds: int,
    ) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._threshold = threshold
        self._global_threshold = global_threshold
        self._window_seconds = window_seconds

    def primary_key(self, username: str, ip_hash: str) -> str:
        return f"{self._prefix}:console:lock:ua:{_key_part(username)}:{ip_hash}"

    def secondary_key(self, username: str) -> str:
        return f"{self._prefix}:console:lock:u:{_key_part(username)}"

    async def is_locked(self, username: str, ip_hash: str) -> bool:
        """Checked before any hashing. Callers must NOT register a failure when this is True.

        Counting a locked attempt would let one client push the secondary counter from the
        primary threshold up to the secondary one by itself, which is exactly what the two
        thresholds exist to distinguish.
        """
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.get(self.primary_key(username, ip_hash))
            pipe.get(self.secondary_key(username))
            primary, secondary = await pipe.execute()

        return (int(primary or 0) >= self._threshold) or (
            int(secondary or 0) >= self._global_threshold
        )

    async def register_failure(self, username: str, ip_hash: str) -> None:
        primary = self.primary_key(username, ip_hash)
        secondary = self.secondary_key(username)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(primary)
            pipe.expire(primary, self._window_seconds, nx=True)
            pipe.incr(secondary)
            pipe.expire(secondary, self._window_seconds, nx=True)
            await pipe.execute()

    async def clear_primary(self, username: str, ip_hash: str) -> None:
        """Cleared on successful login. The secondary counter is deliberately left alone:
        resetting it on every success would hand a distributed attacker a fresh budget each
        time the legitimate owner logs in."""
        await self._redis.delete(self.primary_key(username, ip_hash))


class RedisUserLockout:
    """One fixed-window failure counter per username, and nothing else (#64).

    The admin app's only lockout axis. It has no per-address counter because no real
    client address reaches it: the front host forwards with SNAT, so every external caller
    arrives as one address, and a counter keyed on it would be one bucket for the whole
    internet. It has no all-accounts counter for the same reason -- one stranger could lock
    every operator at once. What is left can lock a known operator name, which is inherent
    to locking by name; the recovery path is the bearer `/admin/*` API.

    Same rules as the console's secondary counter: the window is anchored to the first
    failure, a locked attempt is not counted, and a success clears nothing.
    """

    def __init__(
        self,
        redis: Redis,
        key_prefix: str,
        *,
        namespace: str,
        threshold: int,
        window_seconds: int,
    ) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._namespace = namespace
        self._threshold = threshold
        self._window_seconds = window_seconds

    def key(self, username: str) -> str:
        return f"{self._prefix}:{self._namespace}:lock:u:{_key_part(username)}"

    async def is_locked(self, username: str) -> bool:
        """Checked before any hashing. Callers must NOT register a failure when this is True."""
        return int(await self._redis.get(self.key(username)) or 0) >= self._threshold

    async def register_failure(self, username: str) -> None:
        key = self.key(username)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, self._window_seconds, nx=True)
            await pipe.execute()
