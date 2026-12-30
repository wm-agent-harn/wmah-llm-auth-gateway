from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from importlib.resources import files
from json import JSONDecodeError
from typing import Annotated, Any, Final, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ValidationError
from starlette.concurrency import run_in_threadpool

from llm_auth_gateway.audit import append_lifecycle_event
from llm_auth_gateway.config import Settings
from llm_auth_gateway.console_accounts import (
    ConsoleAccount,
    ConsoleAccountNotFoundError,
    HashSlots,
    RedisConsoleAccountStore,
    check_password,
    hash_password,
)
from llm_auth_gateway.console_sessions import (
    SESSION_COOKIE_NAME,
    ConsoleSession,
    RedisConsoleSessionStore,
    RedisLoginLockout,
    hash_client_ip,
)
from llm_auth_gateway.cost import TOTAL_TOKENS_MAX, Cost, price_on
from llm_auth_gateway.daily_usage import RedisDailyUsage
from llm_auth_gateway.dependencies import (
    get_console_accounts,
    get_console_sessions,
    get_daily_usage,
    get_hash_slots,
    get_login_lockout,
    get_model_store,
    get_settings,
    get_usage_store,
    get_vault,
)
from llm_auth_gateway.model_table import Price, RedisModelStore
from llm_auth_gateway.page import (
    CONSOLE_FONT_BASE_PATH,
    CONSOLE_FONT_PATHS,
    CONSOLE_PAGE_HEADER_CSP,
    CONSOLE_PAGE_HTML,
)
from llm_auth_gateway.passwords import is_common_password
from llm_auth_gateway.schemas import (
    ConsoleKeyCreateRequest,
    ConsoleKeyIssuedResponse,
    ConsoleKeyListResponse,
    ConsoleKeyResponse,
    ConsoleLoginRequest,
    ConsolePasswordChangeRequest,
    ConsoleSessionResponse,
    ConsoleUsageDays,
    ConsoleUsageResponse,
)
from llm_auth_gateway.secrets import generate_gateway_secret
from llm_auth_gateway.security_headers import HeaderRule, SecurityHeaders, under
from llm_auth_gateway.usage import RedisUsageStore, new_correlation_id
from llm_auth_gateway.vault import (
    DEFAULT_SECRET_TTL_SECONDS,
    SECONDS_PER_DAY,
    DuplicateActiveSecretError,
    RedisVault,
    SecretRecord,
    remaining_days,
)


# GET and HEAD are not state changing, and a top-level browser navigation to /console sends
# no Origin at all -- requiring one there would refuse the page that carries the console.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def require_allowed_origin(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Refuse a state-changing console request that does not come from the console.

    The session cookie is `SameSite=Strict`, and that is scoped to scheme + registrable
    domain: it does not distinguish port. Every sibling app on this host is therefore
    same-site to the console and its requests carry this cookie -- and since the console was
    written, an nginx front door went up beside it serving the ops console and Grafana. The
    JSON content type is not a boundary either; a same-site document's fetch sets it freely
    and CORS does not involve itself in same-site requests.

    Origin is compared exactly, port included, which is the part `SameSite` cannot do. This
    supplements the cookie attribute rather than replacing it.

    Fail-closed includes absence. A browser sends Origin on every unsafe-method request, so
    a missing one is not a browser doing what browsers do -- and treating it as permission
    would leave the check passing for exactly the caller that declines to identify itself.
    """
    if request.method in _SAFE_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None or origin not in settings.console_allowed_origin_set:
        raise _error_response(status.HTTP_403_FORBIDDEN, {"error": "origin_not_allowed"})


router = APIRouter(
    prefix="/console",
    tags=["console"],
    # Declared on the router, not on each route. A route added later inherits the check
    # instead of having to remember it, which is the difference between a boundary and a
    # convention.
    dependencies=[Depends(require_allowed_origin)],
)

CONSOLE_ACTOR_KIND = "console_user"

# The page's whole CSP as a response header (#83): the meta policy and frame-ancestors 'none',
# the one directive a meta CSP cannot carry, built in page.py from the same source as the meta
# so the two cannot drift. The meta stays; a browser enforces both, and they say the same.
# X-Frame-Options is for browsers that predate frame-ancestors.
CONSOLE_PAGE_HEADERS: Final = {
    "Content-Security-Policy": CONSOLE_PAGE_HEADER_CSP,
    "X-Frame-Options": "DENY",
}

# Every answer under /console but the page and its fonts is about one person's session and
# keys -- a one-time secret among them -- so no browser or shared cache may keep it (#83). The
# page is left out on purpose: it carries nothing of anyone's until its script asks, and
# no-store would keep it out of the back/forward cache, whose restore pagehide already makes
# safe (admin-ui/console-e2e/bfcache.spec.ts). The fonts are immutable by URL.
CONSOLE_NO_STORE: Final = "no-store"
CONSOLE_NO_STORE_EXEMPT_PATHS: Final = frozenset({router.prefix, *CONSOLE_FONT_PATHS.values()})


def _no_store(path: str) -> bool:
    return under(path, router.prefix) and path not in CONSOLE_NO_STORE_EXEMPT_PATHS


class ConsoleNoStore(SecurityHeaders):
    """`Cache-Control: no-store` on every answer under /console except the page and its fonts.

    Declared once, by path, for the reason the Origin check is declared on the router: a route
    added later inherits it instead of having to remember it. It is middleware rather than a
    router dependency because a dependency only reaches answers its route returns; this one
    also sees the answers raised on the way -- a 401 from the session check, a 403 from the
    Origin check, a 422 -- and the failover 503 that app.py's exception handlers render.

    It is the shared SecurityHeaders with the console's one rule (security_headers.py, #87); the
    admin app's security headers are the same implementation with that app's rules, so the two
    attach their headers the same way. It says nothing about framing: the page's CSP and
    X-Frame-Options come from CONSOLE_PAGE_HEADERS on the page route, and no other console
    answer carries either. A rule here could not carry them as they are -- it would append them
    after the page's own headers, and put them on the 405s at the page's path too.

    Two answers it does not reach. The 500 for an unhandled exception is rendered by
    Starlette's ServerErrorMiddleware, outside every middleware app.py adds, so it carries no
    no-store -- a plain "Internal Server Error", with nothing of a session or a key in it. And
    the exemption is by path, not method: the page's and the fonts' paths are left alone
    whatever the method, a 405 included. It also takes app.py to install it -- an app around
    the router alone (tests/unit/test_console_font_route.py) has no no-store.

    The page calls the console at absolute /console paths (page.py), so serving it under a
    path prefix is unsupported. The path match strips scope["root_path"] from scope["path"]
    the way routing does (starlette._utils.get_route_path), so a stray --root-path, which
    uvicorn puts in front of scope["path"], cannot silently drop no-store. The strip is the
    shared SecurityHeaders' (security_headers.py route_path), done before `_no_store` or any
    other rule sees the path, so the admin app's rules are judged on the same path.
    """

    rules = (HeaderRule("cache-control", CONSOLE_NO_STORE, _no_store),)


CONSOLE_FONT_RESOURCE_DIR: Final = "data/fonts"
CONSOLE_FONT_MEDIA_TYPE: Final = "font/woff2"
# The path carries the file's version, so the bytes behind one URL never change: a year, and
# immutable so a reload does not revalidate.
CONSOLE_FONT_MAX_AGE_SECONDS: Final = 365 * SECONDS_PER_DAY
CONSOLE_FONT_HEADERS: Final = {
    "Cache-Control": f"public, max-age={CONSOLE_FONT_MAX_AGE_SECONDS}, immutable",
    "X-Content-Type-Options": "nosniff",
}
# Each font's name and its bytes, read once, here. A packaging mistake that drops a file stops
# the gateway at import -- the same fail-fast as the common-password list -- instead of a
# console that 500s on a font.
CONSOLE_FONTS: Final = {
    name: files("llm_auth_gateway").joinpath(CONSOLE_FONT_RESOURCE_DIR, name).read_bytes()
    for name in CONSOLE_FONT_PATHS
}

ModelT = TypeVar("ModelT", bound=BaseModel)

# Every failed login answers with exactly this, whether the account is missing, the password
# is wrong, or the caller is locked out. Any variation turns the response into an oracle.
_INVALID_CREDENTIALS = {"error": "invalid_credentials"}


def _error_response(status_code: int, detail: dict[str, str]) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail)


def _invalid_credentials() -> HTTPException:
    return _error_response(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS)


def _require_json(request: Request) -> None:
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise _error_response(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, {"error": "json_required"}
        )


async def _parse_body(request: Request, model: type[ModelT]) -> ModelT:
    """Content-type gate, then parse.

    The body is validated here rather than declared as a route parameter because the 415
    gate has to run first — FastAPI would parse before any dependency could reject the
    content type. That means ValidationError has to be mapped by hand: left unhandled it
    surfaces as a 500, so a forged field would look like a server fault instead of the 422
    that extra="forbid" is there to produce.
    """
    _require_json(request)
    try:
        return model.model_validate(await request.json())
    except ValidationError as exc:
        raise _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"error": "invalid_request"}
        ) from exc
    except JSONDecodeError as exc:
        raise _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"error": "invalid_request"}
        ) from exc


async def _hash_under_slot(slots: HashSlots, password: str) -> tuple[str, str]:
    if not slots.try_acquire():
        raise _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, {"error": "console_busy"}
        )
    try:
        return await run_in_threadpool(hash_password, password)
    finally:
        slots.release()


async def _check_under_slot(
    slots: HashSlots, account: ConsoleAccount | None, candidate: str
) -> bool:
    if not slots.try_acquire():
        raise _error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE, {"error": "console_busy"}
        )
    try:
        return await run_in_threadpool(check_password, account, candidate)
    finally:
        slots.release()


async def require_console_session(
    request: Request,
    sessions: Annotated[RedisConsoleSessionStore, Depends(get_console_sessions)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
) -> tuple[ConsoleSession, ConsoleAccount]:
    """Resolve the caller from the session cookie.

    The account is re-read on every request rather than cached in the session, which is what
    makes DELETE /admin/console/users/{u} invalidate live sessions instantly with no session
    index to keep consistent. The epoch comparison additionally retires sessions minted
    before the current password — and sessions belonging to a deleted-then-recreated name.
    """
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if not session_id:
        raise _error_response(status.HTTP_401_UNAUTHORIZED, {"error": "unauthenticated"})

    session = await sessions.get(session_id)
    if session is None:
        raise _error_response(status.HTTP_401_UNAUTHORIZED, {"error": "unauthenticated"})

    account = await accounts.get(session.username)
    if account is None or account.auth_epoch != session.auth_epoch:
        await sessions.delete(session_id)
        raise _error_response(status.HTTP_401_UNAUTHORIZED, {"error": "unauthenticated"})

    return session, account


def _set_session_cookie(response: Response, session_id: str, max_age: int) -> None:
    # No downgrade flag for `secure`. An insecure-cookie switch is a footgun that survives
    # into production the first time someone reaches for it to make a test pass; tests use
    # an https base URL instead.
    response.set_cookie(
        SESSION_COOKIE_NAME,
        session_id,
        max_age=max_age,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/console",
    )


@router.post("/login", response_model=ConsoleSessionResponse)
async def login(
    request: Request,
    response: Response,
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    sessions: Annotated[RedisConsoleSessionStore, Depends(get_console_sessions)],
    lockout: Annotated[RedisLoginLockout, Depends(get_login_lockout)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
) -> dict[str, Any]:
    """Executes the normative order. Do not reorder without re-reading the reasoning.

    1. Content-Type gate. 2. Body parse. 3. ip_hash. 4. is_locked BEFORE any hashing —
    a locked attempt registers nothing and takes no slot. 5. slot. 6. verify. 7. release.
    8. success clears the primary counter and mints a session; failure registers one.
    """
    payload = await _parse_body(request, ConsoleLoginRequest)

    ip_hash = hash_client_ip(request.client.host if request.client else None)

    # Step 4. Returning here without registering a failure is load-bearing: counting locked
    # attempts would let one client drive the secondary counter to its own ceiling.
    if await lockout.is_locked(payload.username, ip_hash):
        raise _invalid_credentials()

    account = await accounts.get(payload.username)
    # Absent accounts still hash (inside check_password), so the two failure paths cost the
    # same wall clock and cannot be separated by timing.
    verified = await _check_under_slot(slots, account, payload.password)

    if not verified or account is None:
        # Registered identically for usernames that do not exist, so lockout behaviour is
        # not a username-existence oracle.
        await lockout.register_failure(payload.username, ip_hash)
        raise _invalid_credentials()

    await lockout.clear_primary(payload.username, ip_hash)
    session_id = await sessions.create(username=account.username, auth_epoch=account.auth_epoch)
    _set_session_cookie(response, session_id, sessions.ttl_seconds)

    return {"username": account.username, "team": account.team}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    sessions: Annotated[RedisConsoleSessionStore, Depends(get_console_sessions)],
) -> None:
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if session_id:
        await sessions.delete(session_id)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/console")


@router.get("", response_class=HTMLResponse, include_in_schema=False)
async def console_page() -> HTMLResponse:
    return HTMLResponse(CONSOLE_PAGE_HTML, headers=CONSOLE_PAGE_HEADERS)


# The file name and nothing else, on purpose: the session cookie's path is /console, so the
# browser sends it with this request too, and a handler with no request in reach cannot read
# it. The name is only looked up among the fonts read above, never in the file system, so any
# other name is a 404. Nothing here touches a session, a cookie, the audit ledger or the usage
# store.
@router.get(
    f"{CONSOLE_FONT_BASE_PATH.removeprefix(router.prefix)}/{{name}}", include_in_schema=False
)
async def console_font(name: str) -> Response:
    body = CONSOLE_FONTS.get(name)
    if body is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, {"error": "font_not_found"})
    return Response(body, media_type=CONSOLE_FONT_MEDIA_TYPE, headers=CONSOLE_FONT_HEADERS)


@router.get("/session", response_model=ConsoleSessionResponse)
async def current_session(
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
) -> dict[str, Any]:
    _session, account = context
    return {"username": account.username, "team": account.team}


def _key_payload(record: SecretRecord, now: datetime) -> dict[str, Any]:
    """The console projection of a key. No owner, no team, no verifier — a caller only ever
    sees their own keys, so echoing the scope back adds nothing and widens the surface.

    `now` comes from the handler, which reads the clock once per response, as the admin
    app's `_key(record, now)` does."""
    return {
        "kid": record.kid,
        "project": record.project,
        "label": record.label,
        "status": record.effective_status(at=now).value,
        "created_at": record.created_at,
        "expires_at": record.expires_at,
        "remaining_days": remaining_days(record, now),
    }


@router.get("/keys", response_model=ConsoleKeyListResponse)
async def list_my_keys(
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
    vault: Annotated[RedisVault, Depends(get_vault)],
) -> dict[str, Any]:
    _session, account = context
    records = await vault.list_secret_records_for_subject(
        team=account.team, owner=account.username
    )
    # One clock for the whole response, so status and remaining_days agree on every key and
    # every key is judged at the same instant. Read per key or per field, a key expiring
    # between two reads would come back "active" with remaining_days None.
    now = datetime.now(UTC)
    return {"keys": [_key_payload(record, now) for record in records]}


@router.post(
    "/keys",
    response_model=ConsoleKeyIssuedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_my_key(
    request: Request,
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    payload = await _parse_body(request, ConsoleKeyCreateRequest)
    _session, account = context

    parts = generate_gateway_secret()
    try:
        record = await vault.create_secret_record(
            parts=parts,
            pepper=settings.secret_pepper,
            # owner and team come from the session, never from the request. The schema has
            # no field for either, so a forged value is a 422 before reaching this line.
            owner=account.username,
            team=account.team,
            project=payload.project,
            label=payload.label,
            ttl_seconds=DEFAULT_SECRET_TTL_SECONDS,
            # An offboarding or a password change may have ended the session since it was
            # checked.
            check=partial(accounts.check_current, account),
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(
            status.HTTP_401_UNAUTHORIZED, {"error": "unauthenticated"}
        ) from exc
    except DuplicateActiveSecretError as exc:
        # The record holding the scope is already in hand, and it is necessarily this
        # caller's own: the scope key is (owner, team, project) and owner comes from the
        # session, never from the request. Dropping it here is what left the screen telling
        # someone to revoke a key it could not name.
        raise _error_response(
            status.HTTP_409_CONFLICT,
            {
                "error": "active_secret_exists",
                "kid": exc.record.kid,
                # The slot that was refused, canonicalised -- "" when the scope has no
                # project. The browser cannot re-derive it: the input it was submitted
                # from is editable while the request is in flight.
                "project": exc.record.project_key,
            },
        ) from exc

    await append_lifecycle_event(
        usage_store,
        actor={"kind": CONSOLE_ACTOR_KIND, "id": account.username},
        action="issue",
        route="/console/keys",
        correlation_id=new_correlation_id(),
        record=record,
    )

    issued = _key_payload(record, datetime.now(UTC))
    issued["secret"] = parts.raw_secret
    return issued


@router.post("/keys/{kid}/revoke", response_model=ConsoleKeyResponse)
async def revoke_my_key(
    kid: str,
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> dict[str, Any]:
    _session, account = context

    existing = await vault.get_secret_record(kid)
    # A kid owned by someone else answers exactly like a kid that does not exist, so the
    # endpoint cannot be used to probe which kids are real.
    if existing is None or existing.owner != account.username or existing.team != account.team:
        raise _error_response(status.HTTP_404_NOT_FOUND, {"error": "secret_not_found"})

    record = await vault.revoke_secret(kid)
    if record is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, {"error": "secret_not_found"})

    await append_lifecycle_event(
        usage_store,
        actor={"kind": CONSOLE_ACTOR_KIND, "id": account.username},
        action="revoke",
        route=f"/console/keys/{kid}/revoke",
        correlation_id=new_correlation_id(),
        record=record,
    )
    return _key_payload(record, datetime.now(UTC))


@dataclass
class _Used:
    """What a row, or the total, counts."""

    requests: int = 0
    total_tokens: int = 0
    cost: Cost = field(default_factory=Cost)

    def add(self, counts: Mapping[str, int], price: Price | None) -> None:
        self.requests += counts["requests"]
        self.total_tokens = min(self.total_tokens + counts["total_tokens"], TOTAL_TOKENS_MAX)
        self.cost.unmeasured_requests += counts["unmeasured"]
        self.cost.add(
            price,
            requests=counts["measured"],
            input=counts["input"],
            cached_input=counts["cached_input"],
            cache_write=counts["cache_write"],
            output=counts["output"],
        )

    def counts(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "total_tokens": self.total_tokens,
            **self.cost.as_json(),
        }


@router.get("/usage", response_model=ConsoleUsageResponse)
async def my_usage(
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
    vault: Annotated[RedisVault, Depends(get_vault)],
    daily_usage: Annotated[RedisDailyUsage, Depends(get_daily_usage)],
    model_store: Annotated[RedisModelStore, Depends(get_model_store)],
    days: ConsoleUsageDays = ConsoleUsageDays.MONTH,
) -> dict[str, Any]:
    """What this person's keys used and what it cost, by key and model (#129). Whose keys is the
    session's to say, as in the key list: the request has no place for it."""
    _session, account = context
    # So that a call just made is there, and a failure to count is not shown as no use.
    await daily_usage.count_new()

    last_day = datetime.now(UTC).date()
    first_day = last_day - timedelta(days=days - 1)
    counted_from, used = await daily_usage.between(
        team=account.team, owner=account.username, first=first_day, last=last_day
    )
    prices = {entry.name: entry.prices for entry in (await model_store.table()).models}
    rows: dict[tuple[str, str], _Used] = {}
    total = _Used()
    for use in used:
        price = price_on(prices.get(use.model, []), use.day)
        for counted in (rows.setdefault((use.kid, use.model), _Used()), total):
            counted.add(use.counts, price)

    keys = {
        record.kid: record
        for record in await vault.list_secret_records_for_subject(
            team=account.team, owner=account.username
        )
    }
    return {
        "first_day": first_day,
        "last_day": last_day,
        "counted_from": counted_from,
        "rows": [
            {
                "kid": kid,
                "project": keys[kid].project if kid in keys else None,
                "label": keys[kid].label if kid in keys else None,
                "model": model or None,
                **row.counts(),
            }
            for (kid, model), row in sorted(
                rows.items(), key=lambda item: (-item[1].requests, item[0])
            )
        ],
        "total": total.counts(),
    }


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    request: Request,
    response: Response,
    context: Annotated[
        tuple[ConsoleSession, ConsoleAccount], Depends(require_console_session)
    ],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    sessions: Annotated[RedisConsoleSessionStore, Depends(get_console_sessions)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
) -> None:
    payload = await _parse_body(request, ConsolePasswordChangeRequest)
    _session, account = context

    # ASVS 5.0 §6.2.4, and deliberately the first thing that happens after parsing.
    # is_common_password does no hashing and no I/O, so a password that cannot be accepted
    # never costs this endpoint the two scrypt calls below and never touches the slot budget
    # that the login route shares. Answering before the current-password check is verified is
    # safe here in a way it would not be on /console/login: require_console_session has
    # already established that the caller holds this account, so the only thing the early
    # answer discloses is membership of a list that ships in this repository.
    if is_common_password(payload.new_password):
        raise _error_response(
            status.HTTP_422_UNPROCESSABLE_CONTENT, {"error": "password_too_common"}
        )

    if not await _check_under_slot(slots, account, payload.current_password):
        raise _invalid_credentials()

    password_hash, password_salt = await _hash_under_slot(slots, payload.new_password)
    try:
        await accounts.set_password(
            account.username,
            password_hash=password_hash,
            password_salt=password_salt,
            # An admin's reset, a deletion or another change may have ended the session since
            # it was checked.
            auth_epoch=account.auth_epoch,
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(
            status.HTTP_401_UNAUTHORIZED, {"error": "unauthenticated"}
        ) from exc

    # set_password re-mints auth_epoch, so every session issued under the old password —
    # including this one and any hijacked copy — stops resolving on its next request.
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if session_id:
        await sessions.delete(session_id)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/console")
