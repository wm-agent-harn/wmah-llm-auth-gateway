from __future__ import annotations

from datetime import date
from enum import IntEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from llm_auth_gateway.vault import MAX_SECRET_TTL_DAYS


SecretStatus = Literal["active", "revoked", "expired", "superseded"]
AdminLifecycleAction = Literal["issue", "revoke", "supersede"]
ConsoleLifecycleAction = Literal["create", "reset", "delete", "offboard"]
ModelLifecycleAction = Literal["add", "update", "stop", "resume", "import"]
UsageEventKind = Literal[
    "proxy_usage", "admin_lifecycle", "console_lifecycle", "ledger_gap", "model_lifecycle"
]


class SecretCreateRequest(BaseModel):
    owner: str = Field(min_length=1)
    team: str = Field(min_length=1)
    project: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=200)
    # Omitted means the 30-day default. Admin-only: the console request model has no such
    # field and forbids extras, so a self-issued key cannot choose its own lifetime. Strict, so
    # JSON `true` is a 422 rather than a one-day key.
    ttl_days: int | None = Field(default=None, ge=1, le=MAX_SECRET_TTL_DAYS, strict=True)


class SecretReissueRequest(BaseModel):
    # New with #60, so it can refuse unknown fields: a misspelt `ttl` would otherwise read as
    # "not asked" and silently carry the old lifetime over.
    model_config = ConfigDict(extra="forbid")

    # Omitted (or no body at all) carries the replaced key's lifetime over.
    ttl_days: int | None = Field(default=None, ge=1, le=MAX_SECRET_TTL_DAYS, strict=True)
    # Leaves the replaced key working for a while (#130). Never what a caller gets without asking:
    # a leaked key is reissued to block it.
    keep_old_key: bool = Field(default=False, strict=True)


class SecretMetadataResponse(BaseModel):
    kid: str
    owner: str
    team: str
    project: str | None
    label: str | None
    status: SecretStatus
    created_at: str
    expires_at: str
    revoked_at: str | None
    superseded_at: str | None = None
    superseded_by_kid: str | None = None
    supersedes_kid: str | None = None
    # When the key stops working, only while it is replaced and still works (#130).
    grace_until: str | None = None


class SecretIssueResponse(SecretMetadataResponse):
    secret: str


class SecretReissueResponse(SecretIssueResponse):
    replaced_key: SecretMetadataResponse


class SecretListResponse(BaseModel):
    secrets: list[SecretMetadataResponse]


class AuditActor(BaseModel):
    # Both defaults stay as they were so every existing construction site and the
    # bootstrap-actor assertions in the test suite keep passing unchanged. `id` widens to
    # str because the console path records a real username rather than a fixed principal.
    # `admin_ui` is the admin app's operator (#62); like `console_user` it carries a real
    # name, and downstream reads the kind as an opaque string (usage-stream-contract.md).
    # `gateway_start` is the gateway filling an empty model table from LAG_MODELS (#127).
    kind: Literal["bootstrap_admin_bearer", "console_user", "admin_ui", "gateway_start"] = (
        "bootstrap_admin_bearer"
    )
    id: str = "bootstrap_admin"


class UsageEventBase(BaseModel):
    id: str
    event_kind: UsageEventKind
    occurred_at: str
    created_at: str
    correlation_id: str
    route: str
    kid: str | None = None
    owner: str | None = None
    team: str | None = None
    project: str | None = None


class ProxyUsageEvent(UsageEventBase):
    event_kind: Literal["proxy_usage"] = "proxy_usage"
    phase: Literal["attempt", "outcome"]
    event_type: Literal["attempt", "outcome"]
    action: str | None = None
    actor: None = None
    model: str | None = None
    result: str | None = None
    http_status: int | None = None
    error_category: str | None = None
    provider_status_code: int | None = None
    provider_usage: dict[str, object] | None = None
    provider: str | None = None


class AdminLifecycleEvent(UsageEventBase):
    event_kind: Literal["admin_lifecycle"] = "admin_lifecycle"
    phase: None = None
    event_type: None = None
    actor: AuditActor
    action: AdminLifecycleAction
    status_after: SecretStatus
    label: str | None = None
    revoked_at: str | None = None
    superseded_at: str | None = None
    superseded_by_kid: str | None = None
    replaces_kid: str | None = None
    grace_until: str | None = None


class ConsoleLifecycleEvent(UsageEventBase):
    """A console ACCOUNT event. It has no key, so no `kid` and no `status_after`."""

    event_kind: Literal["console_lifecycle"] = "console_lifecycle"
    phase: None = None
    event_type: None = None
    actor: AuditActor
    action: ConsoleLifecycleAction


class LedgerGapEvent(UsageEventBase):
    """The ledger reporting its own gap: events it could not record, and when.

    It has no actor because nobody performed it, and no key because it is not about
    one. `route` names the stream that refused the writes.
    """

    event_kind: Literal["ledger_gap"] = "ledger_gap"
    phase: None = None
    event_type: None = None
    actor: None = None
    action: Literal["gap"] = "gap"
    lost_event_count: int
    lost_window_start: str


class ModelLifecycleEvent(UsageEventBase):
    """A change of one model of the table (model_table.py). It has no key, so no `kid`."""

    event_kind: Literal["model_lifecycle"] = "model_lifecycle"
    phase: None = None
    event_type: None = None
    actor: AuditActor
    action: ModelLifecycleAction
    model: str
    changes: dict[str, object]


UsageEventResponse = Annotated[
    ProxyUsageEvent
    | AdminLifecycleEvent
    | ConsoleLifecycleEvent
    | LedgerGapEvent
    | ModelLifecycleEvent,
    Field(discriminator="event_kind"),
]


class UsageListResponse(BaseModel):
    events: list[UsageEventResponse]


# --- Developer console ------------------------------------------------------------------
# Console request models forbid unknown fields on purpose: a value the server controls cannot
# be smuggled in as an extra field, so it is a 422 parse error rather than a check somewhere
# in a handler that a future edit could drop. Which values those are is per-model and stated
# on the model itself — team is client input here, because an admin picks the team when
# creating the account.

CONSOLE_USERNAME_PATTERN = r"^[a-z0-9][a-z0-9._-]{1,31}$"


class ConsoleUserCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=CONSOLE_USERNAME_PATTERN)
    team: str = Field(min_length=1, max_length=200)


class ConsoleUserResponse(BaseModel):
    username: str
    team: str
    created_at: str
    password_changed_at: str


class ConsoleUserOffboardResponse(BaseModel):
    """What an offboarding removed, named so the caller can check it against its own list.

    `revoked_kids` is what this call revoked, not what the person had: a key already revoked
    or expired is left alone and does not appear here.
    """

    username: str
    team: str
    revoked_kids: list[str]


class ConsoleUserCreatedResponse(ConsoleUserResponse):
    """The only model carrying the temporary password. Returned once, never re-read."""

    temporary_password: str


class ConsoleUserListResponse(BaseModel):
    users: list[ConsoleUserResponse]


class ConsoleLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


# The console page renders these same numbers into its form, so the screen cannot promise a
# policy the server does not enforce. Named constants rather than literals for exactly that
# reason: the page imports them instead of restating them.
CONSOLE_PASSWORD_MIN_LENGTH = 12
CONSOLE_PASSWORD_MAX_LENGTH = 1024


class ConsolePasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=CONSOLE_PASSWORD_MAX_LENGTH)
    new_password: str = Field(
        min_length=CONSOLE_PASSWORD_MIN_LENGTH, max_length=CONSOLE_PASSWORD_MAX_LENGTH
    )


class ConsoleSessionResponse(BaseModel):
    username: str
    team: str


class ConsoleKeyCreateRequest(BaseModel):
    # No owner and no team field exists here on purpose: both are taken from the session, so
    # a forged value is a 422 parse error rather than something a handler must remember to
    # overwrite.
    model_config = ConfigDict(extra="forbid")

    project: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=200)


class ConsoleKeyResponse(BaseModel):
    kid: str
    project: str | None
    label: str | None
    status: SecretStatus
    created_at: str
    expires_at: str
    # vault.remaining_days, as of this response; None unless the key is active.
    remaining_days: int | None


class ConsoleKeyIssuedResponse(ConsoleKeyResponse):
    """The only model carrying the raw secret. Returned once, never re-readable."""

    secret: str


class ConsoleKeyListResponse(BaseModel):
    keys: list[ConsoleKeyResponse]


class ConsoleUsageDays(IntEnum):
    """The periods the console shows. An enum, because a Literal of numbers does not take the
    text a query parameter is."""

    WEEK = 7
    MONTH = 30


class UsageAmount(BaseModel):
    currency: str
    amount: str


class ConsoleUsageCounts(BaseModel):
    requests: int
    total_tokens: int
    cost: list[UsageAmount]
    # How many requests `cost` leaves out, and why (cost.py).
    unpriced_requests: int
    unmeasured_requests: int


class ConsoleUsageRow(ConsoleUsageCounts):
    kid: str
    project: str | None
    label: str | None
    # None for the requests that went to no provider.
    model: str | None


class ConsoleUsageResponse(BaseModel):
    # UTC days, both included.
    first_day: date
    last_day: date
    # The day the sums begin on, unless that is before first_day. They begin during it.
    counted_from: date | None
    rows: list[ConsoleUsageRow]
    total: ConsoleUsageCounts
