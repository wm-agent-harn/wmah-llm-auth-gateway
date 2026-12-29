"""The admin app's HTTP surface (#64).

Request path, outermost first:

  _SecurityHeaders  every response refuses framing; /api and /auth responses are no-store
                    (security_headers.py, shared with the gateway console)
  _HostAllowlist    Host must be this app's own loopback address -- what nginx rewrites to
  _SessionGate      every /api and /auth route needs a live session, and every state-changing
                    one that session's CSRF token -- except sign-in itself
  routes            the shared admin operations, as {kind: admin_ui, id: <operator>} on the
                    app's own paths

No decision here uses the client address. The front host forwards with SNAT, so every
external caller arrives as one address; the app is also started without proxy-header
trust (`main.py`), so a forwarded header cannot stand in for one either.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import secrets
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast
from zoneinfo import ZoneInfo

import psycopg
import redis.asyncio as redis
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ReadOnlyError
from starlette.concurrency import run_in_threadpool
from starlette.types import ASGIApp, Receive, Scope, Send

from llm_auth_gateway import admin_ops
from llm_auth_gateway.admin_app.audit_pg import (
    EVENT_COLUMNS,
    JSON_EVENT_COLUMNS,
    SEARCH_DEFAULT_LIMIT,
    SEARCH_MAX_LIMIT,
    SUMMARY_COLUMNS,
    AuditCursor,
    AuditReader,
    AuditSearch,
    TIMESERIES_TOP_DEFAULT,
    TIMESERIES_TOP_MAX,
    BucketLimitError,
    HistogramBucket,
    PeriodOutOfRangeError,
    SummaryGroup,
    TimeseriesGroup,
    UsageBucket,
    resolve_time_zone,
)
from llm_auth_gateway.admin_app.csv_export import (
    CSV_MEDIA_TYPE,
    UTF8_BOM,
    attachment,
    csv_text,
    export_filename,
)
from llm_auth_gateway.admin_app.operators import (
    Operator,
    find_operator,
    verify_password,
)
from llm_auth_gateway.admin_app.settings import AdminAppSettings
from llm_auth_gateway.console_accounts import (
    ConsoleAccountNotFoundError,
    DuplicateConsoleAccountError,
    HashSlots,
    RedisConsoleAccountStore,
    generate_temporary_password,
    hash_password,
)
from llm_auth_gateway.console_sessions import (
    ConsoleSession,
    RedisConsoleSessionStore,
    RedisUserLockout,
)
from llm_auth_gateway.logging import configure_logging
from llm_auth_gateway.model_table import ModelTableError, Price, RedisModelStore
from llm_auth_gateway.redis_master import (
    MasterAwareRedis,
    NoRedisMasterError,
    default_redis_client_factory,
)
from llm_auth_gateway.schemas import (
    CONSOLE_USERNAME_PATTERN,
    SecretReissueRequest,
)
from llm_auth_gateway.security_headers import (
    HeaderRule,
    SecurityHeaders,
    every_path,
    route_path,
    under,
)
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import (
    MAX_SECRET_TTL_DAYS,
    SECONDS_PER_DAY,
    DuplicateActiveSecretError,
    PreviousKeyStillValidError,
    RedisVault,
    SecretLifecycleConflictError,
    SecretNotFoundError,
    SecretRecord,
    remaining_days,
)

ADMIN_ACTOR_KIND = "admin_ui"
# `__Host-`: Secure, Path=/ and no Domain, so a subdomain cannot plant or overwrite it. It
# does nothing against the sibling HTTPS ports on this host (RFC 6265 §8.5) -- that is what
# the server-side session is for: it can be ended at once.
SESSION_COOKIE_NAME = "__Host-lag_admin_session"
SESSION_NAMESPACE = "admin"
CSRF_HEADER_NAME = "x-csrf-token"
CSRF_TOKEN_BYTES = 32
API_PREFIX = "/api"
AUTH_PREFIX = "/auth"
LOGIN_PATH = f"{AUTH_PREFIX}/login"
SESSION_PATH = f"{AUTH_PREFIX}/session"
LOGOUT_PATH = f"{AUTH_PREFIX}/logout"
JSON_MEDIA_TYPE = "application/json"
# Logged in place of a sign-in name that is not an operator's. What arrives in that field
# can be a password typed one box early, and log extras are not redacted (logging.py).
UNKNOWN_OPERATOR = "unknown"
# How many chart reads (/api/usage/timeseries, /api/usage/latency, /api/audit/histogram) may be
# running against PostgreSQL at once, all operators together. Each holds a connection to the
# database wmah-data shares, for up to audit_pg.PG_STATEMENT_TIMEOUT_SECONDS. One admin-ui
# screen sends at most three at once -- the usage screen its trend, its per-key trend and, by
# model, the response times; the audit screen one histogram -- and the UI does not abort a read
# a newer one replaced, which keeps its slot until it ends. Eight is two such screens at once,
# with room for two reads more.
CHART_READS_MAX = 8
# How long a chart read past the cap waits for a slot before it is refused with 503
# audit_reads_busy. A chart read normally ends in milliseconds: one that finds every slot
# taken for a whole second is queued behind reads the database is already slow on.
CHART_READ_WAIT_SECONDS = 1.0
# How many CSV exports (/api/audit/export, /api/usage/summary/export) may be running at once,
# all operators together -- a cap of their own, apart from the chart reads'. An export holds its
# slot until its whole file is sent, reading chunk after chunk of the database wmah-data shares
# while a slow client may take minutes over it.
CSV_EXPORTS_MAX = 2
# How long an export past the cap waits for a slot before it is refused with 503
# audit_reads_busy, as a chart read past its own cap is.
CSV_EXPORT_WAIT_SECONDS = 1.0
# How long the key list waits for its last-used times (AuditReader.last_used). The keys are
# Redis's; the times come from the audit database, and a slow or unreachable one must not hold
# the list. Past this the list is answered without them (last_used_available false).
LAST_USED_WAIT_SECONDS = 2.0
# The audit database failing this app, rather than this app's SQL being wrong. On any of these
# the key list goes out without last use and an audit read is 503 audit_database_unavailable:
# the database cannot be reached (OperationalError), or it answers but this app's role may not
# read lag_audit (InsufficientPrivilege, 42501) or the table is not there (UndefinedTable,
# 42P01). Those two are ProgrammingErrors, but each is a deployment fault, as an outage is.
# Every other ProgrammingError -- a syntax error, a column the table lacks -- is a bug in our
# SQL and stays a 500.
AUDIT_DATABASE_UNUSABLE: tuple[type[psycopg.Error], ...] = (
    psycopg.OperationalError,
    psycopg.errors.InsufficientPrivilege,
    psycopg.errors.UndefinedTable,
)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOGGER = logging.getLogger("llm_auth_gateway.audit")


def _error(status: int, code: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": code, **extra}, status_code=status)


class ApiError(Exception):
    def __init__(self, status: int, code: str, **extra: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.extra = extra


class ExportEndedEarly(Exception):
    """A CSV export's database read failed after its response had started. Raised, not handled,
    so the server cuts the connection: ending the response cleanly would hand the operator a
    shorter file that looks whole."""


# --- middleware -------------------------------------------------------------------------


def _governed(path: str) -> bool:
    return any(under(path, prefix) for prefix in (API_PREFIX, AUTH_PREFIX))


class _SecurityHeaders(SecurityHeaders):
    """Framing is refused on every response, the static UI included. Anything under /api or
    /auth -- raw keys and temporary passwords among it -- is also never stored.

    The gateway console's no-store middleware is the same implementation with its own rule
    (security_headers.py, #87)."""

    rules = (
        HeaderRule("content-security-policy", "frame-ancestors 'none'", every_path),
        HeaderRule("x-frame-options", "DENY", every_path),
        HeaderRule("cache-control", "no-store", _governed),
    )


class _HostAllowlist:
    """Answer only to this app's own loopback address, the Host nginx rewrites every request to.

    A page that rebinds a name to 127.0.0.1 still sends its own name as Host, and a request
    that reached the port some other way names something else. host:port is compared, not
    the hostname alone: nothing legitimate arrives with another port.
    """

    def __init__(self, app: ASGIApp, *, allowed_hosts: frozenset[str]) -> None:
        self.app = app
        self._allowed = allowed_hosts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        hosts = [value for name, value in scope["headers"] if name == b"host"]
        if len(hosts) != 1 or hosts[0].decode("latin-1").strip().lower() not in self._allowed:
            _LOGGER.warning("lag_admin_host_rejected", extra={"lag_route": scope.get("path")})
            await _error(400, "host_not_allowed")(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _SessionGate:
    """One choke point for sign-in state and CSRF on every /api and /auth route.

    A middleware rather than a per-route dependency, so a route added later is covered
    without opting in, and so a request without a session is refused before FastAPI reads
    its body. The operator is re-read from the settings on every request: the session only
    proves it was opened, and an operator removed from the list -- or whose entry changed --
    must lose it at the next restart even though the record is still in Redis.

    It judges the path routing will match: scope["path"] with scope["root_path"] taken off
    (security_headers.route_path). Judged on the raw path, a root_path in front of it --
    uvicorn --root-path puts it there, and routing takes it off -- would let a sessionless
    request through to the route (#87). main.py starts the app with no root_path; this keeps
    the gate and the route in step if one is ever set.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = route_path(scope) if scope["type"] == "http" else ""
        if not _governed(path) or path == LOGIN_PATH:
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        state = request.app.state
        try:
            refusal = await _check_session(request, state.sessions, state.settings)
        except (ReadOnlyError, RedisConnectionError):
            await _reselect(state)
            refusal = _error(503, "redis_unavailable")
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)


async def _check_session(
    request: Request, sessions: RedisConsoleSessionStore, settings: AdminAppSettings
) -> JSONResponse | None:
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    session = await sessions.get(session_id) if session_id else None
    if session is None or session_id is None:
        return _error(401, "unauthenticated")
    operator = find_operator(settings.operator_list, session.username)
    if operator is None or operator.auth_epoch != session.auth_epoch:
        await sessions.delete(session_id)
        _LOGGER.warning("lag_admin_session_retired", extra={"lag_admin_user": session.username})
        return _error(401, "unauthenticated")
    if request.method not in _SAFE_METHODS and not _csrf_matches(
        session, request.headers.get(CSRF_HEADER_NAME)
    ):
        _LOGGER.warning(
            "lag_admin_csrf_rejected",
            extra={"lag_admin_user": session.username, "lag_route": request.url.path},
        )
        return _error(403, "csrf_token_invalid")
    # The name the session was opened under; the check above made it a current operator.
    request.state.admin_operator = session.username
    request.state.admin_session_id = session_id
    request.state.admin_csrf_token = session.csrf_token
    return None


def _csrf_matches(session: ConsoleSession, presented: str | None) -> bool:
    if not session.csrf_token or not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), session.csrf_token.encode("utf-8"))


async def _reselect(state: Any) -> None:
    try:
        await state.redis.reselect()
    except NoRedisMasterError:
        # No master reachable yet; the next failing request retries.
        _LOGGER.warning(
            "redis_master_reselect_failed", extra={"lag_redis_reselect_reason": "admin"}
        )


# --- request bodies -------------------------------------------------------------------------


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class KeyIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: str = Field(min_length=1, max_length=200)
    team: str = Field(min_length=1, max_length=200)
    project: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=200)
    ttl_days: int | None = Field(default=None, ge=1, le=MAX_SECRET_TTL_DAYS, strict=True)


class AccountCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=CONSOLE_USERNAME_PATTERN)
    team: str = Field(min_length=1, max_length=200)


# --- the app --------------------------------------------------------------------------------


def create_app(settings: AdminAppSettings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        configure_logging(
            secrets=[
                settings.secret_pepper,
                settings.database_url,
                *settings.redis_candidate_list,
            ]
        )
        redis_client = MasterAwareRedis(
            settings.redis_candidate_list, factory=default_redis_client_factory
        )
        try:
            await redis_client.start()
            store_redis = cast("redis.Redis", redis_client)
            prefix = settings.redis_key_prefix
            app.state.settings = settings
            app.state.redis = redis_client
            app.state.vault = RedisVault(store_redis, prefix)
            app.state.accounts = RedisConsoleAccountStore(store_redis, prefix)
            app.state.usage_store = RedisUsageStore(store_redis, prefix)
            app.state.model_store = RedisModelStore(store_redis, prefix, app.state.usage_store)
            app.state.sessions = RedisConsoleSessionStore(
                store_redis,
                prefix,
                ttl_seconds=settings.session_ttl_seconds,
                namespace=SESSION_NAMESPACE,
            )
            app.state.lockout = RedisUserLockout(
                store_redis,
                prefix,
                namespace=SESSION_NAMESPACE,
                threshold=settings.lockout_threshold,
                window_seconds=settings.lockout_window_seconds,
            )
            # Built here, not at module level: a loop-bound primitive would leak between the
            # apps a test process builds (the same reason as the gateway's).
            app.state.hash_slots = HashSlots(settings.hash_slots)
            app.state.chart_read_slots = asyncio.Semaphore(CHART_READS_MAX)
            app.state.export_slots = asyncio.Semaphore(CSV_EXPORTS_MAX)
            app.state.audit = AuditReader(settings.database_url)
            yield
        finally:
            await redis_client.aclose()

    app = FastAPI(
        title="LAG admin",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        exception_handlers={
            RequestValidationError: _validation_error,
            ApiError: _api_error,
            ModelTableError: _model_refused,
            ReadOnlyError: _redis_unavailable,
            RedisConnectionError: _redis_unavailable,
            **{error: _audit_database_unavailable for error in AUDIT_DATABASE_UNUSABLE},
            # A subclass of OperationalError. Starlette picks a handler by walking the
            # exception's MRO, so this one, the more specific, wins over OperationalError's.
            psycopg.errors.QueryCanceled: _audit_query_timeout,
        },
    )
    # Starlette runs the last-added middleware first, so this list reads innermost-first.
    app.add_middleware(_SessionGate)
    app.add_middleware(_HostAllowlist, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(_SecurityHeaders)

    _add_auth_routes(app)
    _add_key_routes(app)
    _add_account_routes(app)
    _add_model_routes(app)
    _add_audit_routes(app)
    app.mount("/", StaticFiles(directory=settings.ui_dist, html=True), name="ui")
    return app


def _actor(request: Request) -> dict[str, str]:
    return {"kind": ADMIN_ACTOR_KIND, "id": request.state.admin_operator}


# --- auth -----------------------------------------------------------------------------------


def _log_login(result: str, operator: Operator | None) -> None:
    _LOGGER.info(
        "lag_admin_login",
        extra={
            "lag_admin_login_result": result,
            "lag_admin_user": operator.user if operator is not None else UNKNOWN_OPERATOR,
        },
    )


def _session_body(username: str, csrf_token: str | None) -> dict[str, Any]:
    return {"username": username, "csrf_token": csrf_token}


def _set_session_cookie(response: Response, value: str, *, max_age: int) -> None:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        value,
        max_age=max_age,
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )


def _add_auth_routes(app: FastAPI) -> None:
    @app.post(LOGIN_PATH)
    async def login(request: Request) -> JSONResponse:
        """The normative order. Reordering it changes what a caller can learn or spend.

        1. JSON only -- not a CORS-safelisted type, so a cross-site page cannot send a
           sign-in without a preflight this app never answers, and cannot drive the lockout
           from an operator's browser. 2. Parse. 3. Lockout, before any hashing: a locked
           attempt takes no slot and is not counted. 4. Slot, then verify -- for a name that
           is not an operator too, against a dummy entry. 5. A failure is counted for every
           name alike, so the lockout does not say which names exist.
        """
        state = request.app.state
        content_type = request.headers.get("content-type", "")
        if content_type.split(";", 1)[0].strip().lower() != JSON_MEDIA_TYPE:
            return _error(415, "json_required")
        try:
            payload = LoginRequest.model_validate_json(await request.body())
        except ValidationError:
            return _error(422, "invalid_request")

        operator = find_operator(state.settings.operator_list, payload.username)
        lockout: RedisUserLockout = state.lockout
        if await lockout.is_locked(payload.username):
            _log_login("locked", operator)
            return _error(429, "locked")

        slots: HashSlots = state.hash_slots
        if not slots.try_acquire():
            _log_login("busy", operator)
            return _error(503, "busy")
        try:
            verified = await run_in_threadpool(verify_password, operator, payload.password)
        finally:
            slots.release()

        if not verified or operator is None:
            await lockout.register_failure(payload.username)
            _log_login("failure", operator)
            return _error(401, "invalid_credentials")

        csrf_token = secrets.token_urlsafe(CSRF_TOKEN_BYTES)
        sessions: RedisConsoleSessionStore = state.sessions
        session_id = await sessions.create(
            username=operator.user, auth_epoch=operator.auth_epoch, csrf_token=csrf_token
        )
        _log_login("success", operator)
        response = JSONResponse(_session_body(operator.user, csrf_token))
        _set_session_cookie(response, session_id, max_age=sessions.ttl_seconds)
        return response

    @app.get(SESSION_PATH)
    async def current_session(request: Request) -> dict[str, Any]:
        return _session_body(request.state.admin_operator, request.state.admin_csrf_token)

    @app.post(LOGOUT_PATH)
    async def logout(request: Request) -> Response:
        await request.app.state.sessions.delete(request.state.admin_session_id)
        response = Response(status_code=204)
        _set_session_cookie(response, "", max_age=0)
        return response


# --- keys -----------------------------------------------------------------------------------


def _key(record: SecretRecord, now: datetime) -> dict[str, Any]:
    return {
        "kid": record.kid,
        "owner": record.owner,
        "team": record.team,
        "project": record.project,
        "label": record.label,
        "status": record.effective_status(at=now).value,
        "created_at": record.created_at,
        "expires_at": record.expires_at,
        # The vault's rule, which the console's key list reads too: one number per key.
        "remaining_days": remaining_days(record, now),
        "revoked_at": record.revoked_at,
        "superseded_at": record.superseded_at,
        "superseded_by_kid": record.successor_kid,
        "supersedes_kid": record.supersedes_kid,
        "grace_until": record.grace_until(now),
    }


def _ttl_seconds(ttl_days: int | None) -> int | None:
    return None if ttl_days is None else ttl_days * SECONDS_PER_DAY


async def _last_used(request: Request, kids: list[str]) -> tuple[dict[str, datetime], bool]:
    """The listed keys' last-used times, and whether they could be read at all.

    Waited for at most LAST_USED_WAIT_SECONDS; then the read is cancelled (psycopg asks the
    server to cancel the statement) and the list goes out with no time at all rather than an
    error -- as it does when the database is unusable (AUDIT_DATABASE_UNUSABLE). A time that
    could not be read is not "never used", which is what the flag tells the UI."""
    try:
        async with asyncio.timeout(LAST_USED_WAIT_SECONDS):
            return await request.app.state.audit.last_used(kids), True
    except (TimeoutError, *AUDIT_DATABASE_UNUSABLE) as exc:
        _LOGGER.warning(
            "lag_admin_last_used_unavailable", extra={"lag_error_class": type(exc).__name__}
        )
        return {}, False


def _add_key_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/keys")
    async def list_keys(
        request: Request,
        owner: Annotated[str | None, Query(min_length=1)] = None,
        team: Annotated[str | None, Query(min_length=1)] = None,
        status: Annotated[
            Literal["active", "revoked", "expired", "superseded"] | None, Query()
        ] = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        records = await request.app.state.vault.list_secret_records()
        keys = [
            _key(record, now)
            for record in records
            if (owner is None or record.owner == owner)
            and (team is None or record.team == team)
            and (status is None or record.effective_status(at=now).value == status)
        ]
        keys.sort(key=lambda key: key["created_at"], reverse=True)
        last_used, available = await _last_used(request, [key["kid"] for key in keys])
        for key in keys:
            at = last_used.get(key["kid"])
            key["last_used_at"] = None if at is None else at.isoformat()
        return {"keys": keys, "last_used_available": available}

    @app.post(f"{API_PREFIX}/keys", status_code=201)
    async def issue_key(request: Request, payload: KeyIssueRequest) -> dict[str, Any]:
        state = request.app.state
        try:
            record, raw_secret = await admin_ops.issue_secret(
                vault=state.vault,
                usage_store=state.usage_store,
                pepper=state.settings.secret_pepper,
                actor=_actor(request),
                route=f"{API_PREFIX}/keys",
                owner=payload.owner,
                team=payload.team,
                project=payload.project,
                label=payload.label,
                ttl_seconds=_ttl_seconds(payload.ttl_days),
            )
        except DuplicateActiveSecretError:
            raise ApiError(409, "active_secret_exists") from None
        return {**_key(record, datetime.now(UTC)), "secret": raw_secret}

    @app.post(f"{API_PREFIX}/keys/{{kid}}/reissue")
    async def reissue_key(
        request: Request, kid: str, payload: SecretReissueRequest | None = None
    ) -> dict[str, Any]:
        state = request.app.state
        try:
            result, raw_secret = await admin_ops.reissue_secret(
                vault=state.vault,
                usage_store=state.usage_store,
                pepper=state.settings.secret_pepper,
                actor=_actor(request),
                route=f"{API_PREFIX}/keys/{kid}/reissue",
                kid=kid,
                ttl_seconds=_ttl_seconds(payload.ttl_days if payload is not None else None),
                keep_old_key=payload is not None and payload.keep_old_key,
            )
        except SecretNotFoundError:
            raise ApiError(404, "key_not_found") from None
        except SecretLifecycleConflictError as exc:
            raise ApiError(409, f"{exc.status.value}_key") from None
        except PreviousKeyStillValidError as exc:
            raise ApiError(
                409,
                "previous_key_still_valid",
                kid=exc.record.kid,
                # Not grace_until(): it is None once the key stops, even right after the refusal.
                grace_until=exc.record.expires_at,
            ) from None
        except DuplicateActiveSecretError:
            raise ApiError(409, "active_secret_exists") from None
        now = datetime.now(UTC)
        return {
            **_key(result.new_record, now),
            "secret": raw_secret,
            "replaced_key": _key(result.old_record, now),
        }

    @app.post(f"{API_PREFIX}/keys/{{kid}}/revoke")
    async def revoke_key(request: Request, kid: str) -> dict[str, Any]:
        state = request.app.state
        record = await admin_ops.revoke_secret(
            vault=state.vault,
            usage_store=state.usage_store,
            actor=_actor(request),
            route=f"{API_PREFIX}/keys/{kid}/revoke",
            kid=kid,
        )
        if record is None:
            raise ApiError(404, "key_not_found")
        return _key(record, datetime.now(UTC))


# --- console accounts ---------------------------------------------------------------------


async def _hash_under_slot(slots: HashSlots, password: str) -> tuple[str, str]:
    """scrypt off the event loop, and only while a slot is free -- the same bound the gateway
    puts on its own hashing. The slot covers the CPU work only."""
    if not slots.try_acquire():
        raise ApiError(503, "busy")
    try:
        return await run_in_threadpool(hash_password, password)
    finally:
        slots.release()


def _add_account_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/accounts")
    async def list_accounts(request: Request) -> dict[str, Any]:
        accounts = await request.app.state.accounts.list()
        return {"accounts": [account.public_dict() for account in accounts]}

    @app.post(f"{API_PREFIX}/accounts", status_code=201)
    async def create_account(request: Request, payload: AccountCreateRequest) -> dict[str, Any]:
        state = request.app.state
        temporary_password = generate_temporary_password()
        password_hash, password_salt = await _hash_under_slot(
            state.hash_slots, temporary_password
        )
        try:
            account = await admin_ops.create_console_account(
                accounts=state.accounts,
                usage_store=state.usage_store,
                actor=_actor(request),
                route=f"{API_PREFIX}/accounts",
                username=payload.username,
                team=payload.team,
                password_hash=password_hash,
                password_salt=password_salt,
            )
        except DuplicateConsoleAccountError:
            raise ApiError(409, "account_exists") from None
        return {**account.public_dict(), "temporary_password": temporary_password}

    @app.post(f"{API_PREFIX}/accounts/{{username}}/reset")
    async def reset_password(request: Request, username: str) -> dict[str, Any]:
        state = request.app.state
        if await state.accounts.get(username) is None:
            raise ApiError(404, "account_not_found")
        temporary_password = generate_temporary_password()
        password_hash, password_salt = await _hash_under_slot(
            state.hash_slots, temporary_password
        )
        try:
            account = await admin_ops.reset_console_password(
                accounts=state.accounts,
                usage_store=state.usage_store,
                actor=_actor(request),
                route=f"{API_PREFIX}/accounts/{username}/reset",
                username=username,
                password_hash=password_hash,
                password_salt=password_salt,
            )
        except ConsoleAccountNotFoundError:
            raise ApiError(404, "account_not_found") from None
        return {**account.public_dict(), "temporary_password": temporary_password}

    @app.delete(f"{API_PREFIX}/accounts/{{username}}", status_code=204)
    async def delete_account(request: Request, username: str) -> Response:
        state = request.app.state
        deleted = await admin_ops.delete_console_account(
            accounts=state.accounts,
            usage_store=state.usage_store,
            actor=_actor(request),
            route=f"{API_PREFIX}/accounts/{username}",
            username=username,
        )
        if not deleted:
            raise ApiError(404, "account_not_found")
        return Response(status_code=204)

    @app.post(f"{API_PREFIX}/accounts/{{username}}/offboard")
    async def offboard_account(request: Request, username: str) -> JSONResponse:
        state = request.app.state
        try:
            result = await admin_ops.offboard_console_account(
                accounts=state.accounts,
                vault=state.vault,
                usage_store=state.usage_store,
                actor=_actor(request),
                route=f"{API_PREFIX}/accounts/{username}/offboard",
                username=username,
            )
        except ConsoleAccountNotFoundError:
            raise ApiError(404, "account_not_found") from None
        except admin_ops.OffboardIncompleteError as exc:
            # Names what went and what did not; `account_deleted` says whether to retry or
            # to finish the named keys by hand.
            return _error(
                500,
                "offboard_incomplete",
                revoked_kids=exc.revoked,
                remaining_kids=exc.remaining,
                account_deleted=exc.account_deleted,
            )
        return JSONResponse(
            {
                "username": result.username,
                "team": result.team,
                "revoked_kids": result.revoked_kids,
            }
        )


# --- models ---------------------------------------------------------------------------------


async def _change_models(
    request: Request, operation: Callable[..., Awaitable[dict[str, object]]], route: str
) -> dict[str, Any]:
    """Run one of admin_ops' operations that change the model table, as the operator."""
    state = request.app.state
    return await operation(
        model_store=state.model_store,
        # Empty until the gateway has started once. Until then no model can be added, brought back
        # or moved to another provider; everything else works.
        connected=await state.model_store.connected_providers(),
        actor=_actor(request),
        route=route,
        body=await request.body(),
    )


def _add_model_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/models")
    async def list_models(request: Request) -> dict[str, Any]:
        model_store = request.app.state.model_store
        return await admin_ops.list_models(
            model_store=model_store, connected=await model_store.connected_providers()
        )

    @app.post(f"{API_PREFIX}/models", status_code=201)
    async def add_model(request: Request) -> dict[str, Any]:
        return await _change_models(request, admin_ops.add_model, f"{API_PREFIX}/models")

    @app.post(f"{API_PREFIX}/models/edit")
    async def edit_model(request: Request) -> dict[str, Any]:
        return await _change_models(request, admin_ops.edit_model, f"{API_PREFIX}/models/edit")

    @app.post(f"{API_PREFIX}/models/stop")
    async def stop_model(request: Request) -> dict[str, Any]:
        return await _change_models(request, admin_ops.stop_model, f"{API_PREFIX}/models/stop")

    @app.post(f"{API_PREFIX}/models/resume")
    async def resume_model(request: Request) -> dict[str, Any]:
        return await _change_models(request, admin_ops.resume_model, f"{API_PREFIX}/models/resume")

    @app.get(f"{API_PREFIX}/models/export")
    async def export_models(request: Request) -> JSONResponse:
        return JSONResponse(
            await request.app.state.model_store.export(), headers=admin_ops.MODEL_EXPORT_HEADERS
        )

    @app.post(f"{API_PREFIX}/models/import")
    async def import_models(request: Request) -> dict[str, Any]:
        return await _change_models(request, admin_ops.import_models, f"{API_PREFIX}/models/import")


# --- audit (PostgreSQL) -------------------------------------------------------------------


def _period(since: datetime, until: datetime) -> tuple[datetime, datetime]:
    if since.tzinfo is None or until.tzinfo is None:
        raise ApiError(400, "period_needs_utc_offset")
    if since >= until:
        raise ApiError(400, "period_empty")
    return since, until


def _time_zone(name: str) -> ZoneInfo:
    try:
        return resolve_time_zone(name)
    except ValueError:
        raise ApiError(400, "invalid_timezone") from None


@asynccontextmanager
async def _read_slot(
    request: Request, slots: asyncio.Semaphore, wait_seconds: float
) -> AsyncIterator[None]:
    """One of `slots` for the length of a read, waited for at most `wait_seconds`; past that
    the read is refused with 503 audit_reads_busy before it opens a connection."""
    try:
        async with asyncio.timeout(wait_seconds):
            await slots.acquire()
    except TimeoutError:
        _LOGGER.warning("lag_admin_audit_reads_busy", extra={"lag_route": request.url.path})
        raise ApiError(503, "audit_reads_busy") from None
    try:
        yield
    finally:
        slots.release()


def _chart_read_slot(request: Request) -> AbstractAsyncContextManager[None]:
    """One of the CHART_READS_MAX slots for the length of a chart read."""
    return _read_slot(request, request.app.state.chart_read_slots, CHART_READ_WAIT_SECONDS)


def _export_slot(request: Request) -> AbstractAsyncContextManager[None]:
    """One of the CSV_EXPORTS_MAX slots for the length of a CSV export -- the chart reads' slots
    are not touched."""
    return _read_slot(request, request.app.state.export_slots, CSV_EXPORT_WAIT_SECONDS)


def _export_name(kind: str, since: datetime, until: datetime) -> str:
    try:
        return export_filename(kind, since, until)
    except OverflowError:
        # An end with no UTC instant a datetime holds: no ledger row is that old or that late.
        raise ApiError(400, "period_out_of_range") from None


async def _audit_csv(
    request: Request, chunks: AsyncIterator[list[dict[str, Any]]]
) -> AsyncGenerator[str, None]:
    """An audit export's file, piece by piece, under one export slot for the whole of it: the
    byte-order mark, the header and the first chunk, then one piece per chunk.

    A database failure after the first piece -- the response has started, its 200 is sent --
    ends the response early: it is logged and raised on (ExportEndedEarly), so the connection
    is cut instead of closed as if the file were whole. An incomplete download is the only sign
    of it the operator gets."""
    async with _export_slot(request):
        first = await anext(chunks)
        yield UTF8_BOM + csv_text(
            EVENT_COLUMNS, first, header=True, json_columns=JSON_EVENT_COLUMNS
        )
        try:
            async for rows in chunks:
                yield csv_text(EVENT_COLUMNS, rows, header=False, json_columns=JSON_EVENT_COLUMNS)
        except AUDIT_DATABASE_UNUSABLE as exc:
            _LOGGER.warning(
                "lag_admin_export_ended_early",
                extra={"lag_route": request.url.path, "lag_error_class": type(exc).__name__},
            )
            # From None: the database's own message stays out of the server's error log.
            raise ExportEndedEarly from None


async def _started(stream: AsyncGenerator[str, None]) -> AsyncGenerator[str, None]:
    """`stream` with its first piece already made -- its slot taken and its first chunk read,
    so a refusal or a failure there is still a JSON error with its own status -- then the rest
    of it as the response asks for it."""
    first = await anext(stream)

    async def resumed() -> AsyncGenerator[str, None]:
        yield first
        async for piece in stream:
            yield piece

    return resumed()


async def _prices(request: Request) -> dict[str, list[Price]]:
    """The prices of every model that has one. Read for each summary, so that a price filled in
    or corrected shows in the amounts at once; an entry that cannot be read has none."""
    table = await request.app.state.model_store.table()
    return {entry.name: entry.prices for entry in table.models if entry.prices}


def _no_nul(*values: str | None) -> None:
    # PostgreSQL text cannot hold U+0000: refused here rather than met as a driver error.
    if any("\x00" in value for value in values if value is not None):
        raise ApiError(400, "invalid_filter")


# An IANA zone name: the longest in the tz database is 32 characters.
TimeZoneQuery = Annotated[str, Query(min_length=1, max_length=64)]
FilterQuery = Annotated[str | None, Query(min_length=1, max_length=200)]
KindQuery = Annotated[str | None, Query(min_length=1, max_length=64)]


def _add_audit_routes(app: FastAPI) -> None:
    @app.get(f"{API_PREFIX}/audit")
    async def audit_search(
        request: Request,
        since: datetime,
        until: datetime,
        limit: Annotated[int, Query(ge=1, le=SEARCH_MAX_LIMIT)] = SEARCH_DEFAULT_LIMIT,
        event_kind: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
        action: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
        kid: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        owner: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        team: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        actor_kind: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
        actor_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        correlation_id: FilterQuery = None,
        cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    ) -> dict[str, Any]:
        since, until = _period(since, until)
        filters = (event_kind, action, kid, owner, team, actor_kind, actor_id, correlation_id)
        if any("\x00" in value for value in filters if value is not None):
            raise ApiError(400, "invalid_filter")
        try:
            position = AuditCursor.decode(cursor) if cursor is not None else None
        except ValueError:
            raise ApiError(400, "invalid_cursor") from None
        return await request.app.state.audit.search(
            AuditSearch(
                since=since,
                until=until,
                limit=limit,
                event_kind=event_kind,
                action=action,
                kid=kid,
                owner=owner,
                team=team,
                actor_kind=actor_kind,
                actor_id=actor_id,
                correlation_id=correlation_id,
                cursor=position,
            )
        )

    @app.get(f"{API_PREFIX}/audit/export")
    async def audit_export(
        request: Request,
        since: datetime,
        until: datetime,
        event_kind: KindQuery = None,
        action: KindQuery = None,
        kid: FilterQuery = None,
        owner: FilterQuery = None,
        team: FilterQuery = None,
        actor_kind: KindQuery = None,
        actor_id: FilterQuery = None,
        correlation_id: FilterQuery = None,
    ) -> StreamingResponse:
        """Every event /api/audit pages through for the same period and filters, as one CSV
        file, read EXPORT_CHUNK_ROWS at a time (AuditReader.export_chunks)."""
        since, until = _period(since, until)
        filters = {
            "event_kind": event_kind,
            "action": action,
            "kid": kid,
            "owner": owner,
            "team": team,
            "actor_kind": actor_kind,
            "actor_id": actor_id,
            "correlation_id": correlation_id,
        }
        _no_nul(*filters.values())
        filename = _export_name("audit", since, until)
        chunks = request.app.state.audit.export_chunks(
            AuditSearch(since=since, until=until, **filters)
        )
        return StreamingResponse(
            await _started(_audit_csv(request, chunks)),
            media_type=CSV_MEDIA_TYPE,
            headers={"content-disposition": attachment(filename)},
        )

    @app.get(f"{API_PREFIX}/audit/histogram")
    async def audit_histogram(
        request: Request,
        since: datetime,
        until: datetime,
        bucket: HistogramBucket,
        tz: TimeZoneQuery,
        event_kind: KindQuery = None,
        action: KindQuery = None,
        kid: FilterQuery = None,
        owner: FilterQuery = None,
        team: FilterQuery = None,
        actor_kind: KindQuery = None,
        actor_id: FilterQuery = None,
        correlation_id: FilterQuery = None,
    ) -> dict[str, Any]:
        """Events per bucket of the period, under the same filters as /api/audit."""
        since, until = _period(since, until)
        zone = _time_zone(tz)
        filters = {
            "event_kind": event_kind,
            "action": action,
            "kid": kid,
            "owner": owner,
            "team": team,
            "actor_kind": actor_kind,
            "actor_id": actor_id,
            "correlation_id": correlation_id,
        }
        _no_nul(*filters.values())
        try:
            async with _chart_read_slot(request):
                return await request.app.state.audit.histogram(
                    bucket=bucket, since=since, until=until, zone=zone, filters=filters
                )
        except BucketLimitError:
            raise ApiError(400, "period_too_long_for_bucket") from None
        except PeriodOutOfRangeError:
            raise ApiError(400, "period_out_of_range") from None
        except psycopg.errors.InvalidParameterValue:
            # A zone this host's tz database has and PostgreSQL's lacks. Caught here only:
            # the SQLSTATE (22023) is broad, and anywhere else it is a bug, so a 500.
            raise ApiError(400, "invalid_timezone") from None

    @app.get(f"{API_PREFIX}/usage/timeseries")
    async def usage_timeseries(
        request: Request,
        since: datetime,
        until: datetime,
        bucket: UsageBucket,
        tz: TimeZoneQuery,
        kid: FilterQuery = None,
        owner: FilterQuery = None,
        group_by: TimeseriesGroup | None = None,
        top: Annotated[int, Query(ge=1, le=TIMESERIES_TOP_MAX)] = TIMESERIES_TOP_DEFAULT,
    ) -> dict[str, Any]:
        """Proxy outcomes per bucket of the period: requests, successes, tokens -- or, with
        group_by=kid, one series per leading key and one for the rest."""
        since, until = _period(since, until)
        zone = _time_zone(tz)
        _no_nul(kid, owner)
        try:
            async with _chart_read_slot(request):
                return await request.app.state.audit.timeseries(
                    bucket=bucket,
                    since=since,
                    until=until,
                    zone=zone,
                    kid=kid,
                    owner=owner,
                    group_by=group_by,
                    top=top,
                )
        except BucketLimitError:
            raise ApiError(400, "period_too_long_for_bucket") from None
        except PeriodOutOfRangeError:
            raise ApiError(400, "period_out_of_range") from None
        except psycopg.errors.InvalidParameterValue:
            # A zone this host's tz database has and PostgreSQL's lacks. Caught here only:
            # the SQLSTATE (22023) is broad, and anywhere else it is a bug, so a 500.
            raise ApiError(400, "invalid_timezone") from None

    @app.get(f"{API_PREFIX}/usage/summary")
    async def usage_summary(
        request: Request,
        since: datetime,
        until: datetime,
        by: SummaryGroup = "kid",
    ) -> dict[str, Any]:
        since, until = _period(since, until)
        return await request.app.state.audit.summary(
            by=by, since=since, until=until, prices=await _prices(request)
        )

    @app.get(f"{API_PREFIX}/usage/latency")
    async def usage_latency(request: Request, since: datetime, until: datetime) -> dict[str, Any]:
        """How long each model took to answer over the period. Apart from the summary, whose
        rows are then there without it, and under a chart read's slot: it is the slowest read
        the usage screen sends."""
        since, until = _period(since, until)
        async with _chart_read_slot(request):
            return await request.app.state.audit.latency(since=since, until=until)

    @app.get(f"{API_PREFIX}/usage/summary/export")
    async def usage_summary_export(
        request: Request,
        since: datetime,
        until: datetime,
        by: SummaryGroup = "kid",
    ) -> Response:
        """Every row of /api/usage/summary for the same period and grouping, the ones it folds
        too, as one CSV file. One statement: there is one row per group.

        An amount has a column per currency, empty in a row that has none in it: a 0 there
        would say that it was free."""
        since, until = _period(since, until)
        filename = _export_name(f"usage-by-{by}", since, until)
        async with _export_slot(request):
            groups, total = await request.app.state.audit.summary_rows(
                by=by, since=since, until=until, limit=None, prices=await _prices(request)
            )
        currencies = {f"cost_{currency}": currency for currency in total.cost.amounts()}
        rows = [
            {"key": group.key, **group.counts()}
            | {name: group.cost.amounts().get(of) for name, of in currencies.items()}
            for group in groups
        ]
        return Response(
            UTF8_BOM + csv_text((*SUMMARY_COLUMNS, *currencies), rows, header=True),
            media_type=CSV_MEDIA_TYPE,
            headers={"content-disposition": attachment(filename)},
        )


# --- error handlers -------------------------------------------------------------------------


async def _validation_error(_request: Request, exc: Exception) -> JSONResponse:
    # FastAPI's own handler echoes each error's `input`, which for a body is what was
    # submitted. Only the type, location and fixed message are returned here.
    errors = cast(RequestValidationError, exc).errors()
    detail = [
        {"type": error.get("type"), "loc": list(error.get("loc", ())), "msg": error.get("msg")}
        for error in errors
    ]
    return _error(422, "invalid_request", detail=detail)


async def _api_error(_request: Request, exc: Exception) -> JSONResponse:
    error = cast(ApiError, exc)
    return _error(error.status, error.code, **error.extra)


async def _model_refused(_request: Request, exc: Exception) -> JSONResponse:
    status, error = admin_ops.model_refusal(cast(ModelTableError, exc))
    return JSONResponse(error, status_code=status)


async def _redis_unavailable(request: Request, _exc: Exception) -> JSONResponse:
    await _reselect(request.app.state)
    return _error(503, "redis_unavailable")


async def _audit_database_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    _LOGGER.warning(
        "lag_admin_audit_database_unavailable", extra={"lag_error_class": type(exc).__name__}
    )
    return _error(503, "audit_database_unavailable")


async def _audit_query_timeout(_request: Request, exc: Exception) -> JSONResponse:
    # PostgreSQL reached and answering, but the read ran past its statement timeout
    # (audit_pg.PG_STATEMENT_TIMEOUT_SECONDS): a shorter period is the remedy, not a retry.
    _LOGGER.warning(
        "lag_admin_audit_query_timeout", extra={"lag_error_class": type(exc).__name__}
    )
    return _error(504, "audit_query_timeout")

