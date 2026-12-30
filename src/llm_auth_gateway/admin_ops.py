"""What an admin does to keys, console accounts and models, apart from how they asked (#63).

These acts used to live in the `/admin/*` route bodies, with the actor fixed to the
bootstrap bearer and the route written as a literal. The admin app performs the same acts
through its own paths and as a named operator, and the ledger has to say which -- so
`actor` and `route` are arguments here, and every event an operation writes carries
exactly what it was given.

What stays with each HTTP layer, on purpose: turning the exceptions raised here into status
codes, scrypt work under a hash slot, and assembling responses from `public_dict()` plus
the one-shot secret or password. Those are properties of a surface rather than of the act,
and the console-admin security scans read them from the router source
(`tests/security/test_console_admin_auth.py`).

The model operations (#127) keep less there. Both APIs take the same bodies and give the same
answers, so an operation here is given the request's raw body and returns the answer, and
`model_refusal` says how a refusal is answered; a surface adds its own envelope. The body is raw
because FastAPI's own 422 on `/admin/*` repeats the input.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from functools import partial

from llm_auth_gateway.audit import (
    append_console_lifecycle_event,
    append_lifecycle_event,
)
from llm_auth_gateway.console_accounts import (
    ConsoleAccount,
    ConsoleAccountNotFoundError,
    RedisConsoleAccountStore,
)
from llm_auth_gateway.model_table import (
    FEATURES,
    InvalidModelError,
    ModelDefinition,
    ModelEdit,
    ModelEntry,
    ModelEvent,
    ModelNotFoundError,
    ModelRef,
    ModelTableError,
    RedisModelStore,
    added,
    edited,
    parse_input,
    parse_table_file,
    resumed,
    stopped,
)
from llm_auth_gateway.secrets import generate_gateway_secret
from llm_auth_gateway.usage import ModelLifecycleAction, RedisUsageStore, new_correlation_id
from llm_auth_gateway.vault import (
    DEFAULT_SECRET_TTL_SECONDS,
    RedisVault,
    ReissueSecretResult,
    SecretRecord,
    SecretStatus,
)

_LOGGER = logging.getLogger("llm_auth_gateway.audit")

# What makes GET .../models/export a download, on both surfaces.
MODEL_EXPORT_HEADERS = {"content-disposition": 'attachment; filename="lag-models.json"'}


async def issue_secret(
    *,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    pepper: str,
    actor: dict[str, str],
    route: str,
    owner: str,
    team: str,
    project: str | None,
    label: str | None,
    ttl_seconds: int | None,
) -> tuple[SecretRecord, str]:
    """Issue a key and record it. Returns the record and the raw secret, shown once.

    `ttl_seconds=None` means the caller did not ask, so the default lifetime applies.
    Raises `DuplicateActiveSecretError` when the scope already holds an active key.
    """
    parts = generate_gateway_secret()
    record = await vault.create_secret_record(
        parts=parts,
        pepper=pepper,
        owner=owner,
        team=team,
        project=project,
        label=label,
        ttl_seconds=DEFAULT_SECRET_TTL_SECONDS if ttl_seconds is None else ttl_seconds,
    )
    await append_lifecycle_event(
        usage_store,
        actor=actor,
        action="issue",
        route=route,
        correlation_id=new_correlation_id(),
        record=record,
    )
    return record, parts.raw_secret


async def revoke_secret(
    *,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    kid: str,
) -> SecretRecord | None:
    """Revoke one key and record it. None when there is no such key, and nothing is recorded."""
    record = await vault.revoke_secret(kid)
    if record is None:
        return None
    await append_lifecycle_event(
        usage_store,
        actor=actor,
        action="revoke",
        route=route,
        correlation_id=new_correlation_id(),
        record=record,
    )
    return record


async def reissue_secret(
    *,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    pepper: str,
    actor: dict[str, str],
    route: str,
    kid: str,
    ttl_seconds: int | None,
    keep_old_key: bool = False,
) -> tuple[ReissueSecretResult, str]:
    """Replace a key and record both halves under one correlation id.

    `ttl_seconds=None` carries the replaced key's lifetime over. `keep_old_key` leaves the
    replaced key working for `REISSUE_GRACE` at most. Raises `SecretNotFoundError`,
    `SecretLifecycleConflictError`, `PreviousKeyStillValidError` or `DuplicateActiveSecretError`.
    """
    parts = generate_gateway_secret()
    result = await vault.reissue_secret_record(
        kid=kid,
        parts=parts,
        pepper=pepper,
        ttl_seconds=ttl_seconds,
        keep_old_key=keep_old_key,
    )
    correlation_id = new_correlation_id()
    await append_lifecycle_event(
        usage_store,
        actor=actor,
        action="supersede",
        route=route,
        correlation_id=correlation_id,
        record=result.old_record,
        grace_until=result.grace_until,
    )
    await append_lifecycle_event(
        usage_store,
        actor=actor,
        action="issue",
        route=route,
        correlation_id=correlation_id,
        record=result.new_record,
        replaces_kid=result.old_record.kid,
    )
    return result, parts.raw_secret


async def create_console_account(
    *,
    accounts: RedisConsoleAccountStore,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    username: str,
    team: str,
    password_hash: str,
    password_salt: str,
) -> ConsoleAccount:
    """Store an account whose password the caller already hashed, and record it.

    Raises `DuplicateConsoleAccountError`.
    """
    account = await accounts.create(
        username=username,
        team=team,
        password_hash=password_hash,
        password_salt=password_salt,
    )
    await append_console_lifecycle_event(
        usage_store,
        actor=actor,
        action="create",
        route=route,
        correlation_id=new_correlation_id(),
        username=account.username,
        team=account.team,
    )
    return account


async def reset_console_password(
    *,
    accounts: RedisConsoleAccountStore,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    username: str,
    password_hash: str,
    password_salt: str,
) -> ConsoleAccount:
    """Replace an account's password with one the caller already hashed, and record it.

    Raises `ConsoleAccountNotFoundError`.
    """
    account = await accounts.set_password(
        username, password_hash=password_hash, password_salt=password_salt
    )
    await append_console_lifecycle_event(
        usage_store,
        actor=actor,
        action="reset",
        route=route,
        correlation_id=new_correlation_id(),
        username=account.username,
        team=account.team,
    )
    return account


async def delete_console_account(
    *,
    accounts: RedisConsoleAccountStore,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    username: str,
) -> bool:
    """Remove an account and record it. False when there was nothing to remove."""
    # Read first only to carry the team onto the audit event. The delete's own return value
    # stays the authority on the 404, so an account that disappears in between is still
    # reported missing rather than recorded as removed -- and the event then carries a null
    # team rather than a guessed one.
    account = await accounts.get(username)
    if not await accounts.delete(username):
        return False

    await append_console_lifecycle_event(
        usage_store,
        actor=actor,
        action="delete",
        route=route,
        correlation_id=new_correlation_id(),
        username=username,
        team=account.team if account is not None else None,
    )
    return True


class OffboardIncompleteError(Exception):
    """Some of the holder's keys are still live. Names what went and what did not.

    `account_deleted` is the difference between "retry this call" and "revoke these by hand":
    once the account is gone, retrying offboards nothing and the named kids are the whole of
    the remaining work.
    """

    def __init__(self, *, revoked: list[str], remaining: list[str], account_deleted: bool) -> None:
        self.revoked = revoked
        self.remaining = remaining
        self.account_deleted = account_deleted
        super().__init__("offboard incomplete")


@dataclass(frozen=True)
class OffboardResult:
    username: str
    team: str
    revoked_kids: list[str]


async def _revoke_active_keys_of(
    username: str,
    records: list[SecretRecord],
    *,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    correlation_id: str,
) -> tuple[list[str], list[str]]:
    """Revoke this owner's active keys among `records`. Returns (revoked kids, kids still live).

    `records` is the whole list rather than the per-subject (team, owner) index. A key issued
    while this person sat in another team is still theirs, and the index would not return it
    -- "every active key" has to mean every one.
    """
    revoked: list[str] = []
    remaining: list[str] = []
    for record in records:
        if record.owner != username or record.effective_status() is not SecretStatus.ACTIVE:
            continue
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
            actor=actor,
            action="revoke",
            route=route,
            correlation_id=correlation_id,
            record=result,
        )
    return revoked, remaining


async def offboard_console_account(
    *,
    accounts: RedisConsoleAccountStore,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    actor: dict[str, str],
    route: str,
    username: str,
) -> OffboardResult:
    """Revoke every active key this person holds, then remove the account, then the keys that
    were made meanwhile.

    Raises `ConsoleAccountNotFoundError` when there is no account to offboard, including one
    that a concurrent delete removed mid-call, and `OffboardIncompleteError` when a key could
    not be revoked.

    The first sweep runs while the account is still alive, and every `await` in it is a real
    yield point -- so its holder, who is the one person with a motive to act during an
    offboarding, can sign in and issue another key. The scope key is (owner, team, project),
    so a different project does not even collide. The account is removed first so that its
    holder can make no further key (`RedisConsoleAccountStore.check_current`), and only then
    is the list read again.

    An admin can still issue a key for this owner, or reissue one of theirs, so it is read
    until it holds no key this call has not seen. Seen once is enough: a kid never changes
    owner, a key that has stopped never starts again, and a reissue needs an active key. What
    is left is a key an admin issues after that last read, which is one issued to someone
    already offboarded, and the reissue of a key that expires during the few milliseconds the
    reissue takes: it was active for the reissue and stopped for this call.

    Failing loudly is preferred to both. A key that cannot be revoked leaves the account in
    place on the first pass, and on the second pass says so with the account already gone --
    either way the kid is named, because the operator has to finish by hand.
    """
    account = await accounts.get(username)
    if account is None:
        raise ConsoleAccountNotFoundError(username)

    correlation_id = new_correlation_id()

    records = await vault.list_secret_records()
    revoked, remaining = await _revoke_active_keys_of(
        username,
        records,
        vault=vault,
        usage_store=usage_store,
        actor=actor,
        route=route,
        correlation_id=correlation_id,
    )
    if remaining:
        # The account stays, which keeps the safe failure: an account that still exists whose
        # keys are already dead. Naming the kids is the point -- the operator has to finish by
        # hand and cannot do that from a bare 500.
        raise OffboardIncompleteError(revoked=revoked, remaining=remaining, account_deleted=False)

    if not await accounts.delete(username):
        raise ConsoleAccountNotFoundError(username)

    late_remaining: list[str] = []
    seen = {record.kid for record in records}
    # A key that could not be revoked ends it: another read may fail the same way, and its
    # error would replace the one that names the kid.
    while not late_remaining and (records := await vault.list_secret_records(exclude=seen)):
        seen.update(record.kid for record in records)
        late_revoked, late_remaining = await _revoke_active_keys_of(
            username,
            records,
            vault=vault,
            usage_store=usage_store,
            actor=actor,
            route=route,
            correlation_id=correlation_id,
        )
        revoked.extend(late_revoked)
    if late_remaining:
        # This is the one shape that cannot be made safe by ordering: the account is already
        # gone and a key of theirs is still live. It is reported rather than hidden, and
        # `account_deleted` tells the operator not to retry the whole call.
        raise OffboardIncompleteError(
            revoked=revoked, remaining=late_remaining, account_deleted=True
        )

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
        actor=actor,
        action="offboard",
        route=route,
        correlation_id=correlation_id,
        username=account.username,
        team=account.team,
    )

    return OffboardResult(username=account.username, team=account.team, revoked_kids=revoked)


def model_refusal(refusal: ModelTableError) -> tuple[int, dict[str, object]]:
    """The status and the error object both APIs answer a refused model operation with."""
    if isinstance(refusal, InvalidModelError):
        return 422, {"error": refusal.code, "detail": refusal.problems}
    status = 404 if isinstance(refusal, ModelNotFoundError) else 409
    return status, {"error": refusal.code}


def _model_answer(entry: ModelEntry, connected: Collection[str]) -> dict[str, object]:
    return {**entry.model_dump(mode="json"), "served": entry.served(connected)}


async def list_models(
    *, model_store: RedisModelStore, connected: Collection[str]
) -> dict[str, object]:
    """The table, and what a model in it may name. `connected` is, here and below, the names of
    the providers the gateway is connected to: the gateway knows its own, the admin app reads
    the ones it published."""
    table = await model_store.table()
    return {
        "providers": sorted(connected),
        "features": list(FEATURES),
        "models": [_model_answer(entry, connected) for entry in table.models],
        "unreadable": table.unreadable,
    }


async def add_model(
    *,
    model_store: RedisModelStore,
    connected: Collection[str],
    actor: dict[str, str],
    route: str,
    body: bytes,
) -> dict[str, object]:
    """Add the model `body` defines, offered at once. This and every operation below raises the
    `ModelTableError` that refused it."""
    definition = parse_input(ModelDefinition, body)
    entry = await model_store.write(
        definition.name,
        partial(added, definition=definition, connected=connected),
        ModelEvent(ModelLifecycleAction.ADD, actor, route),
    )
    return _model_answer(entry, connected)


async def edit_model(
    *,
    model_store: RedisModelStore,
    connected: Collection[str],
    actor: dict[str, str],
    route: str,
    body: bytes,
) -> dict[str, object]:
    """Replace a model's definition with the one in `body`, unless the model has changed since
    the revision `body` names."""
    edit = parse_input(ModelEdit, body)
    entry = await model_store.write(
        edit.name,
        partial(edited, edit=edit, connected=connected),
        ModelEvent(ModelLifecycleAction.UPDATE, actor, route),
    )
    return _model_answer(entry, connected)


async def stop_model(
    *,
    model_store: RedisModelStore,
    connected: Collection[str],
    actor: dict[str, str],
    route: str,
    body: bytes,
) -> dict[str, object]:
    entry = await model_store.write(
        parse_input(ModelRef, body).name,
        stopped,
        ModelEvent(ModelLifecycleAction.STOP, actor, route),
    )
    return _model_answer(entry, connected)


async def resume_model(
    *,
    model_store: RedisModelStore,
    connected: Collection[str],
    actor: dict[str, str],
    route: str,
    body: bytes,
) -> dict[str, object]:
    entry = await model_store.write(
        parse_input(ModelRef, body).name,
        partial(resumed, connected=connected),
        ModelEvent(ModelLifecycleAction.RESUME, actor, route),
    )
    return _model_answer(entry, connected)


async def import_models(
    *,
    model_store: RedisModelStore,
    connected: Collection[str],
    actor: dict[str, str],
    route: str,
    body: bytes,
) -> dict[str, object]:
    """Restore an exported table into an empty one. A model whose provider is not connected is
    stored as well, and named: it is not served until the provider is."""
    entries = parse_table_file(body)
    await model_store.fill(entries, ModelEvent(ModelLifecycleAction.IMPORT, actor, route))
    return {
        "imported": len(entries),
        "not_served": [
            entry.name for entry in entries if entry.offered and not entry.served(connected)
        ],
    }
