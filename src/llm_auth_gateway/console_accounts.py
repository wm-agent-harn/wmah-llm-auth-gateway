from __future__ import annotations

import hashlib
import hmac
import re
import secrets as secure_random
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

from redis.asyncio import Redis
from redis.asyncio.client import Pipeline
from redis.exceptions import WatchError


# scrypt cost. Measured on the deploy-class host: n=2**14 -> 42.6 ms, n=2**15 -> 87.6 ms.
# n=2**15 is the chosen point: ~2x the work of 2**14 while keeping the per-request cost of an
# UNAUTHENTICATED endpoint bounded (see HashSlots below and the README security notes).
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
# Required, not optional. OpenSSL's default maxmem is 32 MiB and hashlib.scrypt raises
# `ValueError: memory limit exceeded` for n >= 2**15 without this — i.e. the service would
# fail at first login, not at import. test_console_constants.py pins the invariant.
SCRYPT_MAXMEM_BYTES = 64 * 1024 * 1024
SALT_BYTES = 16

TEMP_PASSWORD_PREFIX = "lag_tp"
TEMP_PASSWORD_BYTES = 24
AUTH_EPOCH_BYTES = 8

USERNAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,31}$")

# Constant-cost path for absent accounts: a login for a username that does not exist must
# still pay for one scrypt, or the two cases are distinguishable by latency even though the
# status and body are identical.
_DUMMY_SALT = b"\x00" * SALT_BYTES
_DUMMY_PASSWORD = "lag_console_dummy_password"


class DuplicateConsoleAccountError(Exception):
    def __init__(self, username: str) -> None:
        self.username = username
        super().__init__("console account already exists")


class ConsoleAccountNotFoundError(Exception):
    def __init__(self, username: str) -> None:
        self.username = username
        super().__init__("console account not found")


class HashSlots:
    """Bounds how many scrypt calls may be in flight at once.

    Without this, an unauthenticated caller rotating usernames buys unlimited
    ~88 ms / 32 MiB hashes: the lockout counter is keyed by username, so rotating it never
    trips. run_in_threadpool alone does not help — anyio's default limiter is 40 threads, so
    the worst case is ~40 concurrent hashes (~1.25 GiB) on a host that also runs Postgres,
    Redis and Grafana.

    Deliberately a plain counter rather than asyncio.Semaphore, and deliberately created in
    the lifespan and held on app.state rather than at module level: the test suite builds
    several apps (and event loops) in one process, and a loop-bound primitive leaks across
    them. Correct without a lock because the event loop is single-threaded and there is no
    await between the check and the decrement.
    """

    def __init__(self, size: int) -> None:
        if size < 1:
            raise ValueError("HashSlots size must be >= 1")
        self._size = size
        self._free = size

    @property
    def size(self) -> int:
        return self._size

    @property
    def free(self) -> int:
        return self._free

    def try_acquire(self) -> bool:
        if self._free <= 0:
            return False
        self._free -= 1
        return True

    def release(self) -> None:
        if self._free < self._size:
            self._free += 1


@dataclass(frozen=True)
class ConsoleAccount:
    username: str
    team: str
    password_hash: str
    password_salt: str
    scrypt_n: int
    scrypt_r: int
    scrypt_p: int
    scrypt_dklen: int
    auth_epoch: str
    created_at: str
    password_changed_at: str

    @classmethod
    def from_redis(cls, data: dict[str, str]) -> "ConsoleAccount":
        return cls(
            username=data["username"],
            team=data["team"],
            password_hash=data["password_hash"],
            password_salt=data["password_salt"],
            scrypt_n=int(data["scrypt_n"]),
            scrypt_r=int(data["scrypt_r"]),
            scrypt_p=int(data["scrypt_p"]),
            scrypt_dklen=int(data["scrypt_dklen"]),
            auth_epoch=data["auth_epoch"],
            created_at=data["created_at"],
            password_changed_at=data["password_changed_at"],
        )

    def public_dict(self) -> dict[str, str]:
        """Everything safe to return over the wire. Never the hash or the salt."""
        return {
            "username": self.username,
            "team": self.team,
            "created_at": self.created_at,
            "password_changed_at": self.password_changed_at,
        }


def generate_temporary_password() -> str:
    return f"{TEMP_PASSWORD_PREFIX}_{secure_random.token_urlsafe(TEMP_PASSWORD_BYTES)}"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def required_maxmem(n: int, r: int) -> int:
    """maxmem large enough for the given cost, never below the configured floor.

    Derived from the *arguments* rather than the module constants on purpose. Verification
    replays whatever parameters the account record stored, so an account minted under a
    higher cost must stay verifiable even if the module constants are later lowered —
    otherwise "raising the cost is non-breaking" would hold only in one direction, and a
    rollback would turn every affected login into a 500 instead of a clean failure.
    """
    return max(SCRYPT_MAXMEM_BYTES, 2 * 128 * n * r)


def _derive(password: str, salt: bytes, *, n: int, r: int, p: int, dklen: int) -> str:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=dklen,
        maxmem=required_maxmem(n, r),
    ).hex()


def hash_password(password: str) -> tuple[str, str]:
    """Return (hash_hex, salt_hex) using the current cost constants."""
    salt = secure_random.token_bytes(SALT_BYTES)
    derived = _derive(password, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_DKLEN)
    return derived, salt.hex()


def check_password(account: ConsoleAccount | None, candidate: str) -> bool:
    """Constant-cost verification. Blocking — always call through run_in_threadpool.

    Verifies against the parameters stored on the record rather than the current constants,
    so raising the cost later stays a non-breaking change. When the account is absent one
    dummy scrypt is still performed, so the absent-user and wrong-password paths cost the
    same wall-clock time.
    """
    if account is None:
        _derive(
            _DUMMY_PASSWORD,
            _DUMMY_SALT,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=SCRYPT_DKLEN,
        )
        return False

    derived = _derive(
        candidate,
        bytes.fromhex(account.password_salt),
        n=account.scrypt_n,
        r=account.scrypt_r,
        p=account.scrypt_p,
        dklen=account.scrypt_dklen,
    )
    return hmac.compare_digest(derived, account.password_hash)


def _key_part(value: str) -> str:
    return quote(value, safe="")


class RedisConsoleAccountStore:
    def __init__(self, redis: Redis, key_prefix: str) -> None:
        self._redis = redis
        self._prefix = key_prefix

    def user_key(self, username: str) -> str:
        return f"{self._prefix}:console:user:{_key_part(username)}"

    @property
    def all_users_key(self) -> str:
        return f"{self._prefix}:console:users"

    def _mapping(self, account: ConsoleAccount) -> dict[str, str]:
        return {
            "username": account.username,
            "team": account.team,
            "password_hash": account.password_hash,
            "password_salt": account.password_salt,
            "scrypt_n": str(account.scrypt_n),
            "scrypt_r": str(account.scrypt_r),
            "scrypt_p": str(account.scrypt_p),
            "scrypt_dklen": str(account.scrypt_dklen),
            "auth_epoch": account.auth_epoch,
            "created_at": account.created_at,
            "password_changed_at": account.password_changed_at,
        }

    def _new_account(
        self, *, username: str, team: str, password_hash: str, password_salt: str
    ) -> ConsoleAccount:
        now = _now()
        return ConsoleAccount(
            username=username,
            team=team,
            password_hash=password_hash,
            password_salt=password_salt,
            scrypt_n=SCRYPT_N,
            scrypt_r=SCRYPT_R,
            scrypt_p=SCRYPT_P,
            scrypt_dklen=SCRYPT_DKLEN,
            auth_epoch=secure_random.token_urlsafe(AUTH_EPOCH_BYTES),
            created_at=now,
            password_changed_at=now,
        )

    async def create(
        self, *, username: str, team: str, password_hash: str, password_salt: str
    ) -> ConsoleAccount:
        """Store a NEW account. The caller must have hashed off the event loop already.

        Hashing is not done here on purpose: scrypt blocks for ~88 ms, so it belongs in a
        worker thread under a HashSlots budget, while this coroutine only does Redis work.
        """
        account = self._new_account(
            username=username,
            team=team,
            password_hash=password_hash,
            password_salt=password_salt,
        )
        user_key = self.user_key(username)

        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(user_key)
                    if await pipe.exists(user_key):
                        raise DuplicateConsoleAccountError(username)
                    pipe.multi()
                    pipe.hset(user_key, mapping=self._mapping(account))
                    pipe.sadd(self.all_users_key, username)
                    await pipe.execute()
                    return account
                except WatchError:
                    continue

    async def get(self, username: str) -> ConsoleAccount | None:
        data = await self._redis.hgetall(self.user_key(username))
        if not data:
            return None
        return ConsoleAccount.from_redis(data)

    async def check_current(self, account: ConsoleAccount, pipe: Pipeline) -> None:
        """Refuse, inside another store's transaction, what a session of `account` asked for
        once that session is no longer good: the account gone, or its auth_epoch replaced.

        Raises `ConsoleAccountNotFoundError`.
        """
        user_key = self.user_key(account.username)
        await pipe.watch(user_key)
        if await pipe.hget(user_key, "auth_epoch") != account.auth_epoch:
            raise ConsoleAccountNotFoundError(account.username)

    async def list(self) -> list[ConsoleAccount]:
        usernames = await self._redis.smembers(self.all_users_key)
        accounts: list[ConsoleAccount] = []
        for username in sorted(usernames):
            account = await self.get(username)
            if account is not None:
                accounts.append(account)
        return accounts

    async def delete(self, username: str) -> bool:
        user_key = self.user_key(username)

        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(user_key)
                    if not await pipe.exists(user_key):
                        await pipe.reset()
                        return False
                    pipe.multi()
                    pipe.delete(user_key)
                    pipe.srem(self.all_users_key, username)
                    await pipe.execute()
                    return True
                except WatchError:
                    continue

    async def set_password(
        self,
        username: str,
        *,
        password_hash: str,
        password_salt: str,
        auth_epoch: str | None = None,
    ) -> ConsoleAccount:
        """Replace the password and re-mint auth_epoch.

        Re-minting the epoch is what lets a password change invalidate sessions that were
        issued under the old one, without keeping a per-user session index. As with create(),
        the caller hashes off the event loop and passes the result in.

        `auth_epoch` is for a change that a session asked for: the one that session was opened
        under. Once the account no longer has it, the session has ended, and the change is
        refused like one of an account that is gone. An admin's reset passes none.

        Raises `ConsoleAccountNotFoundError`.
        """
        user_key = self.user_key(username)
        changed_at = _now()
        new_epoch = secure_random.token_urlsafe(AUTH_EPOCH_BYTES)

        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(user_key)
                    data = await pipe.hgetall(user_key)
                    if not data:
                        raise ConsoleAccountNotFoundError(username)
                    account = ConsoleAccount.from_redis(data)
                    if account.auth_epoch == new_epoch:
                        # Stored by the try before: its connection went away before the answer,
                        # which redis-py also reports as a WatchError.
                        return account
                    if auth_epoch is not None and account.auth_epoch != auth_epoch:
                        raise ConsoleAccountNotFoundError(username)
                    updated = ConsoleAccount(
                        username=account.username,
                        team=account.team,
                        password_hash=password_hash,
                        password_salt=password_salt,
                        scrypt_n=SCRYPT_N,
                        scrypt_r=SCRYPT_R,
                        scrypt_p=SCRYPT_P,
                        scrypt_dklen=SCRYPT_DKLEN,
                        auth_epoch=new_epoch,
                        created_at=account.created_at,
                        password_changed_at=changed_at,
                    )
                    pipe.multi()
                    pipe.hset(user_key, mapping=self._mapping(updated))
                    await pipe.execute()
                    return updated
                except WatchError:
                    continue
