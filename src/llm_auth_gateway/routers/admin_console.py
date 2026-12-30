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
from llm_auth_gateway import admin_ops
from llm_auth_gateway.dependencies import (
    get_console_accounts,
    get_hash_slots,
    get_usage_store,
    get_vault,
)
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import RedisVault
from llm_auth_gateway.routers.admin import require_admin
from llm_auth_gateway.schemas import (
    ConsoleUserCreatedResponse,
    ConsoleUserCreateRequest,
    ConsoleUserListResponse,
    ConsoleUserOffboardResponse,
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
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> dict[str, Any]:
    temporary_password = generate_temporary_password()
    password_hash, password_salt = await _hash_under_slot(slots, temporary_password)

    try:
        account = await admin_ops.create_console_account(
            accounts=accounts,
            usage_store=usage_store,
            actor=admin_actor,
            route="/admin/console/users",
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
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    slots: Annotated[HashSlots, Depends(get_hash_slots)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> dict[str, Any]:
    if await accounts.get(username) is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")

    temporary_password = generate_temporary_password()
    password_hash, password_salt = await _hash_under_slot(slots, temporary_password)

    try:
        account = await admin_ops.reset_console_password(
            accounts=accounts,
            usage_store=usage_store,
            actor=admin_actor,
            route=f"/admin/console/users/{username}/reset",
            username=username,
            password_hash=password_hash,
            password_salt=password_salt,
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found") from exc

    response = account.public_dict()
    response["temporary_password"] = temporary_password
    return response


@router.delete("/users/{username}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_console_user(
    username: str,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> None:
    deleted = await admin_ops.delete_console_account(
        accounts=accounts,
        usage_store=usage_store,
        actor=admin_actor,
        route=f"/admin/console/users/{username}",
        username=username,
    )
    if not deleted:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")


def _offboard_incomplete(
    revoked: list[str], remaining: list[str], *, account_deleted: bool
) -> HTTPException:
    """A 500 that names what went and what did not.

    `account_deleted` is the difference between "retry this call" and "revoke these by hand":
    once the account is gone, retrying offboards nothing and the named kids are the whole of
    the remaining work.
    """
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail={
            "error": "offboard_incomplete",
            "revoked_kids": revoked,
            "remaining_kids": remaining,
            "account_deleted": account_deleted,
        },
    )


@router.post(
    "/users/{username}/offboard",
    response_model=ConsoleUserOffboardResponse,
)
async def offboard_console_user(
    username: str,
    admin_actor: Annotated[dict[str, str], Depends(require_admin)],
    accounts: Annotated[RedisConsoleAccountStore, Depends(get_console_accounts)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
) -> dict[str, Any]:
    """Revoke every active key this person holds, then remove the account, then the keys that
    were made meanwhile.

    Removing the account alone already ends their sign-ins -- the guard re-reads the account
    on every request -- but leaves the `lag_sk_*` keys they already hold valid until their
    own TTL expires, roughly thirty days. Accounts and keys are deliberately separate
    concepts (one account holds many keys, and deleting every key must not sign the person
    out), so `DELETE` was never going to be where this belongs.

    It is a route of its own rather than a change to `DELETE` because that would make an
    account renamed by delete-and-recreate lose its holder's working keys, and the two
    intentions are indistinguishable at the endpoint. Here the intention is the call.

    The order of the work, and why the list of keys is read again once the account is gone,
    are in `admin_ops.offboard_console_account`, which every admin surface shares.
    """
    try:
        result = await admin_ops.offboard_console_account(
            accounts=accounts,
            vault=vault,
            usage_store=usage_store,
            actor=admin_actor,
            route=f"/admin/console/users/{username}/offboard",
            username=username,
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found") from exc
    except admin_ops.OffboardIncompleteError as exc:
        raise _offboard_incomplete(
            exc.revoked, exc.remaining, account_deleted=exc.account_deleted
        ) from exc

    return {
        "username": result.username,
        "team": result.team,
        "revoked_kids": result.revoked_kids,
    }
