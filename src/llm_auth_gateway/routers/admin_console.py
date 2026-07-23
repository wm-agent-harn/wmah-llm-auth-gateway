from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from starlette.concurrency import run_in_threadpool

from llm_auth_gateway.console_accounts import (
    ConsoleAccountNotFoundError,
    DuplicateConsoleAccountError,
    HashSlots,
    RedisConsoleAccountStore,
    generate_temporary_password,
    hash_password,
)
from llm_auth_gateway.dependencies import get_console_accounts, get_hash_slots
from llm_auth_gateway.routers.admin import require_admin
from llm_auth_gateway.schemas import (
    ConsoleUserCreatedResponse,
    ConsoleUserCreateRequest,
    ConsoleUserListResponse,
    ConsoleUserResponse,
)


router = APIRouter(prefix="/admin/console", tags=["admin-console"])


def _error_response(status_code: int, error: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": error})


async def _hash_under_slot(slots: HashSlots, password: str) -> tuple[str, str]:
    """Derive off the event loop, and only while a slot is free.

    The slot is what bounds concurrent scrypt work: run_in_threadpool alone would still let
    anyio's default 40-thread pool run 40 hashes (~1.25 GiB) at once. The slot is held for
    the CPU work only — the Redis write happens after it is released.
    """
    if not slots.try_acquire():
        raise _error_response(status.HTTP_503_SERVICE_UNAVAILABLE, "console_busy")
    try:
        return await run_in_threadpool(hash_password, password)
    finally:
        slots.release()


@router.post(
    "/users",
    response_model=ConsoleUserCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_console_user(
    payload: ConsoleUserCreateRequest,
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
) -> dict[str, Any]:
    temporary_password = generate_temporary_password()
    password_hash, password_salt = await _hash_under_slot(slots, temporary_password)

    try:
        account = await accounts.create(
            username=payload.username,
            team=payload.team,
            password_hash=password_hash,
            password_salt=password_salt,
        )
    except DuplicateConsoleAccountError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "console_user_exists") from exc

    response = account.public_dict()
    response["temporary_password"] = temporary_password
    return response


@router.get("/users", response_model=ConsoleUserListResponse)
async def list_console_users(
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
) -> dict[str, Any]:
    return {"users": [account.public_dict() for account in await accounts.list()]}


@router.get("/users/{username}", response_model=ConsoleUserResponse)
async def get_console_user(
    username: str,
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
) -> dict[str, Any]:
    account = await accounts.get(username)
    if account is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")
    return account.public_dict()


@router.post("/users/{username}/reset", response_model=ConsoleUserCreatedResponse)
async def reset_console_user_password(
    username: str,
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
) -> dict[str, Any]:
    if await accounts.get(username) is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")

    temporary_password = generate_temporary_password()
    password_hash, password_salt = await _hash_under_slot(slots, temporary_password)

    try:
        account = await accounts.set_password(
            username, password_hash=password_hash, password_salt=password_salt
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found") from exc

    response = account.public_dict()
    response["temporary_password"] = temporary_password
    return response


@router.delete("/users/{username}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_console_user(
    username: str,
    _admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
) -> None:
    if not await accounts.delete(username):
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")
