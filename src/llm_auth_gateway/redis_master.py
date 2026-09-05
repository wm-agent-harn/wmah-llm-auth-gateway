"""Master-aware Redis facade for a standalone (non-Sentinel) HA pair.

The gateway is a long-running process, so a single fixed Redis URL breaks the moment
the deployment fails over: the URL now points at a read-only replica and every write
(`vault.py` WATCH/MULTI/EXEC, `usage.py` xadd, the console stores) fails with ReadOnlyError
until an operator repoints it by hand. External clients connect to this pair standalone
(no reachable Sentinel), so the application must find the master itself.

This module owns exactly that: probe the candidate URLs with ROLE, connect to the one
master (fail closed on zero or many), and expose a thin facade the five stores hold instead
of a raw client. On failover the app calls ``reselect()`` (wired to the ReadOnly/Connection
exception handlers in ``app.py``) which swaps the underlying connection under every store at
once — no store code and no store references change.

The probe intentionally mirrors the pattern already proven in the sibling repos
(``wmah-key-vault`` ``open_vault_redis_client`` and ``wmah-data`` ``lag_usage_sink``); it is
vendored rather than imported because the workspace forbids cross-repo code imports (the
contract between repos is env/CLI/HTTP/schema only).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

import redis.asyncio as redis

_LOGGER = logging.getLogger("llm_auth_gateway.audit")

_ROLE_MASTER = "master"
DEFAULT_PROBE_TIMEOUT_SECONDS = 5.0

# Returns a redis.asyncio.Redis in production; typed loosely because the facade is fully
# duck-typed (it delegates via __getattr__) and tests inject lightweight fakes.
RedisClientFactory = Callable[[str], Any]


class NoRedisMasterError(RuntimeError):
    """Raised when the candidate set does not yield exactly one Redis master."""


def default_redis_client_factory(url: str) -> "redis.Redis":
    return redis.from_url(url, decode_responses=True)


def _mask(url: str) -> str:
    """Render a redis URL for logs/errors with credentials stripped (host:port kept)."""
    try:
        parts = urlsplit(url)
    except Exception:
        return "<redis-candidate>"
    host = parts.hostname or ""
    netloc = f"{host}:{parts.port}" if parts.port is not None else host
    if parts.username is not None or parts.password is not None:
        netloc = f"***@{netloc}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _dedup(candidates: "tuple[str, ...] | list[str]") -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for item in candidates:
        url = item.strip()
        if url and url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


async def _probe_role(client: Any) -> str:
    reply = await client.execute_command("ROLE")
    if isinstance(reply, (list, tuple)) and reply:
        head = reply[0]
        if isinstance(head, bytes):
            return head.decode("utf-8", "replace").strip().lower()
        return str(head).strip().lower()
    return "unknown"


async def _safe_aclose(client: Any) -> None:
    aclose = getattr(client, "aclose", None)
    if aclose is None:
        return
    try:
        result = aclose()
        if asyncio.iscoroutine(result):
            await result
    except Exception as exc:
        # Closing a discarded probe/old client must never mask the selection outcome;
        # log at debug so recurring close failures stay visible without affecting it.
        _LOGGER.debug("redis_master_client_close_failed", exc_info=exc)


async def select_master_client(
    candidates: "tuple[str, ...] | list[str]",
    factory: RedisClientFactory,
    *,
    probe_timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
) -> "tuple[redis.Redis, str]":
    """Return ``(client, url)`` for the single master among the candidates.

    A single candidate is returned unprobed — byte-identical to the pre-#16 single-URL
    behavior, and a dev/single-node Redis need not answer ROLE. Two or more candidates are
    probed; exactly one master is required. Zero or many masters fail closed (a replica is
    never used), and every non-selected probe client is closed before returning.
    """
    urls = _dedup(candidates)
    if not urls:
        raise NoRedisMasterError("at least one redis candidate is required")
    if len(urls) == 1:
        return factory(urls[0]), urls[0]

    opened: list[tuple[str, Any]] = []
    masters: list[tuple[str, Any]] = []
    # Written by index rather than appended, so the order stays candidate order however the
    # probes finish. The error message below is the only view an operator gets of a failed
    # sweep, and reading it against the configured URL list is what makes it usable.
    probed: list[tuple[int, str, Any]] = []
    outcomes: list[str] = [""] * len(urls)
    try:
        for index, url in enumerate(urls):
            try:
                client = factory(url)
            except Exception as exc:
                outcomes[index] = f"{_mask(url)}={type(exc).__name__}"
                continue
            opened.append((url, client))
            probed.append((index, url, client))

        # Probed together, not one after another. Each probe carries its own timeout, so a
        # sequential sweep bounds the wait at N x timeout -- and reaches it whenever a
        # candidate is a blackhole, where a partition or a dropping firewall answers neither
        # way. Ordinary failover never gets near it: the old master's process is down and
        # refuses the connection at once. Concurrency bounds the sweep at one timeout window
        # regardless of which candidate is unreachable.
        results = await asyncio.gather(
            *(
                asyncio.wait_for(_probe_role(client), timeout=probe_timeout_seconds)
                for _, _, client in probed
            ),
            return_exceptions=True,
        )
        for (index, url, _client), result in zip(probed, results, strict=True):
            if isinstance(result, BaseException):
                outcomes[index] = f"{_mask(url)}={type(result).__name__}"
                continue
            outcomes[index] = f"{_mask(url)}=role:{result}"
        # Selection is a second pass so that "exactly one master" is decided over the whole
        # sweep rather than by whichever probe answered first.
        for (index, url, client), result in zip(probed, results, strict=True):
            if not isinstance(result, BaseException) and result == _ROLE_MASTER:
                masters.append((url, client))
        if len(masters) != 1:
            raise NoRedisMasterError(
                f"expected exactly 1 Redis master among {len(urls)} candidate(s), "
                f"found {len(masters)} ({', '.join(outcomes)})"
            )
        return masters[0][1], masters[0][0]
    finally:
        selected = masters[0][1] if len(masters) == 1 else None
        for _, client in opened:
            if client is not selected:
                await _safe_aclose(client)


class MasterAwareRedis:
    """Facade over the current master's client that re-resolves on failover.

    The five gateway stores each keep a reference to this object (not the raw client), so a
    ``reselect()`` swaps the underlying connection under all of them at once. Every attribute
    that is not defined here is delegated to the live client, making it a drop-in for
    ``redis.asyncio.Redis`` at every call site (``pipeline``, ``hgetall``, ``xadd``, ...).
    """

    def __init__(
        self,
        candidates: "tuple[str, ...] | list[str]",
        *,
        factory: RedisClientFactory | None = None,
        probe_timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS,
    ) -> None:
        self._candidates = _dedup(candidates)
        if not self._candidates:
            raise NoRedisMasterError("at least one redis candidate is required")
        self._factory = factory or default_redis_client_factory
        self._probe_timeout_seconds = probe_timeout_seconds
        self._client: Any = None
        self._master_url: str | None = None
        self._lock = asyncio.Lock()

    @property
    def master_url(self) -> str | None:
        return self._master_url

    async def start(self) -> None:
        """Resolve the master once at startup. Fails closed (no master -> raise)."""
        async with self._lock:
            await self._resolve_locked()

    async def reselect(self) -> None:
        """Re-probe the candidates and swap to the current master if it moved.

        Serialized by a lock so a burst of failing requests triggers one probe sweep rather
        than a stampede. A failure to find a master propagates to the caller (the exception
        handler swallows it and the next failing request retries).
        """
        async with self._lock:
            await self._resolve_locked()

    async def _resolve_locked(self) -> None:
        client, url = await select_master_client(
            self._candidates,
            self._factory,
            probe_timeout_seconds=self._probe_timeout_seconds,
        )
        previous = self._client
        self._client = client
        self._master_url = url
        if previous is not None and previous is not client:
            await _safe_aclose(previous)
        if len(self._candidates) > 1:
            _LOGGER.info("redis_master_selected", extra={"lag_redis_master": _mask(url)})

    async def aclose(self) -> None:
        async with self._lock:
            if self._client is not None:
                await _safe_aclose(self._client)
                self._client = None

    def __getattr__(self, name: str) -> Any:
        # Only reached for names not set on the instance. Reject private/dunder names so an
        # attribute lookup before ``_client`` exists cannot recurse, and give a clear error
        # when the facade is used before start().
        if name.startswith("_"):
            raise AttributeError(name)
        client = self.__dict__.get("_client")
        if client is None:
            raise RuntimeError("MasterAwareRedis.start() must be awaited before use")
        return getattr(client, name)
