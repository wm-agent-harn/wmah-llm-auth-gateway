from __future__ import annotations

import logging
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
from llm_auth_gateway.audit import (
    append_console_lifecycle_event,
    append_lifecycle_event,
)
from llm_auth_gateway.dependencies import (
    get_console_accounts,
    get_hash_slots,
    get_usage_store,
    get_vault,
)
from llm_auth_gateway.usage import RedisUsageStore, new_correlation_id
from llm_auth_gateway.vault import RedisVault, SecretStatus
from llm_auth_gateway.routers.admin import require_admin
from llm_auth_gateway.schemas import (
    ConsoleUserCreatedResponse,
    ConsoleUserCreateRequest,
    ConsoleUserListResponse,
    ConsoleUserOffboardResponse,
    ConsoleUserResponse,
)


router = APIRouter(prefix="/admin/console", tags=["admin-console"])

_LOGGER = logging.getLogger("llm_auth_gateway.audit")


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
        account = await accounts.create(
            username=payload.username,
            team=payload.team,
            password_hash=password_hash,
            password_salt=password_salt,
        )
    except DuplicateConsoleAccountError as exc:
        raise _error_response(status.HTTP_409_CONFLICT, "console_user_exists") from exc

    await append_console_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="create",
        route="/admin/console/users",
        correlation_id=new_correlation_id(),
        username=account.username,
        team=account.team,
    )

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
        account = await accounts.set_password(
            username, password_hash=password_hash, password_salt=password_salt
        )
    except ConsoleAccountNotFoundError as exc:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found") from exc

    await append_console_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="reset",
        route=f"/admin/console/users/{username}/reset",
        correlation_id=new_correlation_id(),
        username=account.username,
        team=account.team,
    )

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
    # Read first only to carry the team onto the audit event. The delete's own return value
    # stays the authority on the 404, so an account that disappears in between is still
    # reported missing rather than recorded as removed -- and the event then carries a null
    # team rather than a guessed one.
    account = await accounts.get(username)
    if not await accounts.delete(username):
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")

    await append_console_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="delete",
        route=f"/admin/console/users/{username}",
        correlation_id=new_correlation_id(),
        username=username,
        team=account.team if account is not None else None,
    )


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


async def _revoke_active_keys_of(
    username: str,
    *,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    admin_actor: dict[str, str],
    route: str,
    correlation_id: str,
) -> tuple[list[str], list[str]]:
    """Revoke this owner's active keys once. Returns (revoked kids, kids still live).

    Read owner-wide rather than through the per-subject (team, owner) index. A key issued
    while this person sat in another team is still theirs, and the index would not return it
    -- "every active key" has to mean every one.
    """
    revoked: list[str] = []
    remaining: list[str] = []
    records = [
        record
        for record in await vault.list_secret_records()
        if record.owner == username and record.effective_status() is SecretStatus.ACTIVE
    ]
    for record in records:
        try:
            result = await vault.revoke_secret(record.kid)
        except Exception:
            _LOGGER.exception(
                "lag_console_offboard_revoke_failed",
                extra={"lag_correlation_id": correlation_id, "lag_kid": record.kid},
            )
            remaining.append(record.kid)
            continue
        if result is None:
            # Disappeared between the listing and the revoke. Nothing is left to revoke, so
            # it is not a key still live -- but it was not this call that ended it either.
            continue
        revoked.append(result.kid)
        await append_lifecycle_event(
            usage_store,
            actor=admin_actor,
            action="revoke",
            route=route,
            correlation_id=correlation_id,
            record=result,
        )
    return revoked, remaining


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
    """Revoke every active key this person holds, then remove the account, then check again.

    Removing the account alone already ends their sign-ins -- the guard re-reads the account
    on every request -- but leaves the `lag_sk_*` keys they already hold valid until their
    own TTL expires, roughly thirty days. Accounts and keys are deliberately separate
    concepts (one account holds many keys, and deleting every key must not sign the person
    out), so `DELETE` was never going to be where this belongs.

    It is a route of its own rather than a change to `DELETE` because that would make an
    account renamed by delete-and-recreate lose its holder's working keys, and the two
    intentions are indistinguishable at the endpoint. Here the intention is the call.

    The second sweep is the part that is easy to leave out, and leaving it out is a defect
    rather than an omission. The first sweep runs while the account is still alive, and every
    `await` in it is a real yield point -- so its holder, who is the one person with a motive
    to act during an offboarding, can sign in and issue another key. The scope key is
    (owner, team, project), so a different project does not even collide. The account is
    removed first so that no further key can be created, and only then is the list read a
    second time; that pass is bounded because nothing can add to it.

    Failing loudly is preferred to both. A key that cannot be revoked leaves the account in
    place on the first pass, and on the second pass says so with the account already gone --
    either way the kid is named, because the operator has to finish by hand.
    """
    account = await accounts.get(username)
    if account is None:
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")

    correlation_id = new_correlation_id()
    route = f"/admin/console/users/{username}/offboard"

    revoked, remaining = await _revoke_active_keys_of(
        username,
        vault=vault,
        usage_store=usage_store,
        admin_actor=admin_actor,
        route=route,
        correlation_id=correlation_id,
    )
    if remaining:
        # The account stays, which keeps the safe failure: an account that still exists whose
        # keys are already dead. Naming the kids is the point -- the operator has to finish by
        # hand and cannot do that from a bare 500.
        raise _offboard_incomplete(revoked, remaining, account_deleted=False)

    if not await accounts.delete(username):
        raise _error_response(status.HTTP_404_NOT_FOUND, "console_user_not_found")

    late_revoked, late_remaining = await _revoke_active_keys_of(
        username,
        vault=vault,
        usage_store=usage_store,
        admin_actor=admin_actor,
        route=route,
        correlation_id=correlation_id,
    )
    revoked.extend(late_revoked)
    if late_remaining:
        # This is the one shape that cannot be made safe by ordering: the account is already
        # gone and a key of theirs is still live. It is reported rather than hidden, and
        # `account_deleted` tells the operator not to retry the whole call.
        raise _offboard_incomplete(revoked, late_remaining, account_deleted=True)

    # Emitted only once the account is really gone, and for everyone -- including someone who
    # held no keys, whose offboarding leaves no per-key lifecycle event at all. Written before
    # the deletion it would assert an offboarding that the 404 path never performed.
    _LOGGER.info(
        "lag_console_account_offboarded",
        extra={
            "lag_correlation_id": correlation_id,
            "lag_route": route,
            "lag_revoked_count": len(revoked),
        },
    )

    # The ledger event, sharing the correlation id with the per-key revoke events above so
    # the whole offboarding reads as one act. It is what makes an offboarding visible for
    # someone who held no keys at all -- that case produces no revoke event, and used to
    # leave the ledger with nothing.
    await append_console_lifecycle_event(
        usage_store,
        actor=admin_actor,
        action="offboard",
        route=route,
        correlation_id=correlation_id,
        username=account.username,
        team=account.team,
    )

    return {
        "username": account.username,
        "team": account.team,
        "revoked_kids": revoked,
    }
