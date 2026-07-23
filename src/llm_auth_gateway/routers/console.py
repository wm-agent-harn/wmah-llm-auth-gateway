from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from starlette.concurrency import run_in_threadpool

from llm_auth_gateway.console_accounts import (
    ConsoleAccount,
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
from llm_auth_gateway.dependencies import (
    get_console_accounts,
    get_console_sessions,
    get_hash_slots,
    get_login_lockout,
)
from llm_auth_gateway.schemas import (
    ConsoleLoginRequest,
    ConsolePasswordChangeRequest,
    ConsoleSessionResponse,
)


router = APIRouter(prefix="/console", tags=["console"])

# Every failed login answers with exactly this, whether the account is missing, the password
# is wrong, or the caller is locked out. Any variation turns the response into an oracle.
_INVALID_CREDENTIALS = {"error": "invalid_credentials"}


def _error_response(status_code: int, detail: dict[str, str]) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail)


def _invalid_credentials() -> HTTPException:
    return _error_response(status.HTTP_401_UNAUTHORIZED, _INVALID_CREDENTIALS)


def _require_json(request: Request) -> None:
    content_type = request.headers.get("content-type", "")
    if not content_type.split(";")[0].strip().lower() == "application/json":
        raise _error_response(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, {"error": "json_required"}
        )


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
    _require_json(request)
    payload = ConsoleLoginRequest.model_validate(await request.json())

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
    _require_json(request)
    payload = ConsolePasswordChangeRequest.model_validate(await request.json())
    _session, account = context

    if not await _check_under_slot(slots, account, payload.current_password):
        raise _invalid_credentials()

    password_hash, password_salt = await _hash_under_slot(slots, payload.new_password)
    await accounts.set_password(
        account.username, password_hash=password_hash, password_salt=password_salt
    )

    # set_password re-mints auth_epoch, so every session issued under the old password —
    # including this one and any hijacked copy — stops resolving on its next request.
    session_id = request.cookies.get(SESSION_COOKIE_NAME)
    if session_id:
        await sessions.delete(session_id)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/console")
