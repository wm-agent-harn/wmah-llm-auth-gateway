"""The models callers may ask for, in Redis, and what may be done to them (#127).

`{prefix}:models` holds one entry per model: the name callers send, the provider it goes to, the
name that provider knows it by, and its prices over time. `{prefix}:providers` holds the names of
the providers the gateway is connected to; it writes them at its start, because the admin app
holds no provider setting of its own. Both processes read and write the table through this module.

What a person sends is validated with extra="forbid". A stored entry is read with extra="allow",
its features as plain strings, and every change copies it and sets only the fields it knows: a
process older than the one that wrote an entry neither fails on a newer field nor drops it.

A refusal is a ModelTableError, whose `code` is the `error` both APIs answer with.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, ClassVar, Literal, TypeVar, cast, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from pydantic_core import PydanticCustomError
from redis.asyncio import Redis
from redis.exceptions import WatchError

from llm_auth_gateway.usage import (
    ModelLifecycleAction,
    RedisUsageStore,
    UsageEvent,
    UsageEventKind,
    new_correlation_id,
)

_LOGGER = logging.getLogger("llm_auth_gateway.audit")

Feature = Literal["tools", "json_schema", "vision", "reasoning"]
FEATURES: tuple[str, ...] = get_args(Feature)

MODEL_NAME_MAX_LENGTH = 200
# Printable ASCII without spaces: no two names that only look the same.
ModelName = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MODEL_NAME_MAX_LENGTH, pattern=r"^[\x21-\x7e]+$"),
]
# Far past any real limit, and any real price in any currency: what else would be stored are
# numbers such as 1e999999999, which a reader of the table may not be able to hold.
_MAX_AMOUNT = 1_000_000_000


def _plain(amount: Decimal) -> Decimal:
    # Not pydantic's decimal_places, which counts after rounding to 28 digits: 1E-999999999 has
    # none by then, and is stored as it was sent. 9 is the exponent of _MAX_AMOUNT written as 1E9.
    if not -6 <= amount.as_tuple().exponent <= 9:
        raise PydanticCustomError(
            "amount", "Input should be a plain number with at most 6 decimal places"
        )
    return amount


PricePer1M = Annotated[Decimal, Field(ge=0, le=_MAX_AMOUNT), AfterValidator(_plain)]

# Both keep a large file of another kind from holding up every other request while it is checked.
_MAX_FILE_MODELS = 10_000
_MAX_PROBLEMS = 1_000


class ModelTableError(Exception):
    code: ClassVar[str]


class ModelExistsError(ModelTableError):
    code = "model_exists"


class ModelNotFoundError(ModelTableError):
    code = "model_not_found"


class ModelChangedError(ModelTableError):
    """The entry is no longer the revision the edit was based on."""

    code = "model_changed"


class PriceAlreadyAppliedError(ModelTableError):
    """The edit would change what already applied, without saying it is a correction."""

    code = "price_already_applied"


class ModelUnreadableError(ModelTableError):
    """An entry this process cannot read stands in the way."""

    code = "model_unreadable"


class ModelTableNotEmptyError(ModelTableError):
    code = "model_table_not_empty"


class InvalidModelError(ModelTableError):
    """`problems` says where each problem is and what the rule is, never the value sent."""

    code = "invalid_model"

    def __init__(self, problems: list[dict[str, object]]) -> None:
        self.problems = problems
        super().__init__("invalid model")


class _TableModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")


class Price(_TableModel):
    """Prices per 1,000,000 tokens, from 00:00 UTC on `effective_from` to the next row's date."""

    effective_from: date
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    input_per_1m: PricePer1M
    cached_input_per_1m: PricePer1M
    # None is no field in what is stored and exported: a table that states no such price can be
    # imported by a version that does not know the field.
    cache_write_per_1m: Annotated[
        PricePer1M | None, Field(exclude_if=lambda amount: amount is None)
    ] = None
    output_per_1m: PricePer1M


class _Upstream(_TableModel):
    name: ModelName
    provider: ModelName
    provider_model: ModelName
    max_output_tokens: Annotated[int, Field(gt=0, le=_MAX_AMOUNT)] | None = None


class ModelDefinition(_Upstream):
    """What an operator states about a model. `price` is one row of its history."""

    features: list[Feature] | None = None
    price: Price | None = None


class ModelEdit(ModelDefinition):
    revision: int
    correct_price: bool = False


class ModelRef(_TableModel):
    """The model a stop or a bring-back is about."""

    name: ModelName


class _FullModel(_Upstream):
    prices: list[Price] = []
    offered: bool

    @field_validator("prices")
    @classmethod
    def _one_row_per_date(cls, prices: list[Price]) -> list[Price]:
        if len({row.effective_from for row in prices}) != len(prices):
            raise PydanticCustomError("same_date", "Two prices have the same effective_from")
        return sorted(prices, key=lambda row: row.effective_from)


class ModelEntry(_FullModel):
    """One model as the table holds it."""

    features: list[str] | None = None
    revision: Annotated[int, Field(ge=1)]

    def served(self, connected: Collection[str]) -> bool:
        """The one rule for whether callers can use it, `connected` being the provider names."""
        return self.offered and self.provider in connected


class _FileModel(_FullModel):
    features: list[Feature] | None = None

    @field_validator("name")
    @classmethod
    def _once_in_the_file(cls, name: str, info: ValidationInfo) -> str:
        # Checked here rather than over the finished list, so that it is reported together with
        # the file's other problems.
        names = cast("dict[str, set[str]]", info.context)["names"]
        if name in names:
            raise PydanticCustomError("same_name", "Another model in this file has this name")
        names.add(name)
        return name


class _TableFile(_TableModel):
    version: Literal[1]
    models: Annotated[list[_FileModel], Field(max_length=_MAX_FILE_MODELS)]


InputT = TypeVar("InputT", bound=BaseModel)


def parse_input(
    kind: type[InputT], raw: str | bytes, *, context: dict[str, object] | None = None
) -> InputT:
    """`raw` JSON as a `kind`, or InvalidModelError with every problem, unless there are more
    than a person would read."""
    problems: list[dict[str, object]]
    try:
        return kind.model_validate_json(raw, extra="forbid", context=context)
    except ValidationError as exc:
        if exc.error_count() > _MAX_PROBLEMS:
            told = f"More than {_MAX_PROBLEMS} problems, not listed. Is this the right file?"
            problems = [{"loc": [], "msg": told}]
        else:
            problems = [
                {"loc": list(error["loc"]), "msg": error["msg"]}
                for error in exc.errors(
                    include_url=False, include_context=False, include_input=False
                )
            ]
    # Outside the handler: the ValidationError quotes the input, and would be chained to this one.
    raise InvalidModelError(problems)


def parse_table_file(raw: str | bytes) -> list[ModelEntry]:
    """The entries of an exported file, checked as a whole. A provider that is not connected is
    no problem here: the export of a gateway that lost one has to be restorable."""
    file = parse_input(_TableFile, raw, context={"names": set()})
    return [
        ModelEntry(**dict(model) | {"features": _features(None, model.features)}, revision=1)
        for model in file.models
    ]


def _utc_today() -> date:
    return datetime.now(UTC).date()


def _require_connected(provider: str, connected: Collection[str]) -> None:
    if provider not in connected:
        raise InvalidModelError(
            [{"loc": ["provider"], "msg": "Not a provider the gateway is connected to"}]
        )


def _features(stored: list[str] | None, stated: Sequence[str] | None) -> list[str] | None:
    """The stated ones in the table's order, and the stored ones this version does not know."""
    unknown = [feature for feature in stored or () if feature not in FEATURES]
    if stated is None and not unknown:
        return None
    return [*(feature for feature in FEATURES if feature in (stated or ())), *unknown]


def _with_price(prices: list[Price], price: Price, *, correct: bool) -> list[Price]:
    rows = {row.effective_from: row for row in prices}
    stored = rows.get(price.effective_from)
    row = price if stored is None else stored.model_copy(update=dict(price))
    if row == stored:
        return prices
    today = _utc_today()
    # Today's own row has applied since 00:00 UTC, so only a new one may still start today. A
    # model without a price has nothing that applied.
    applied = price.effective_from < today or (stored is not None and price.effective_from == today)
    if prices and applied and not correct:
        raise PriceAlreadyAppliedError
    rows[price.effective_from] = row
    return [rows[day] for day in sorted(rows)]


# The changes RedisModelStore.write() takes, once their other arguments are bound: each turns the
# stored entry, or None, into the new one, or refuses.


def added(
    current: ModelEntry | None, definition: ModelDefinition, *, connected: Collection[str]
) -> ModelEntry:
    if current is not None:
        raise ModelExistsError
    _require_connected(definition.provider, connected)
    return ModelEntry(
        name=definition.name,
        provider=definition.provider,
        provider_model=definition.provider_model,
        max_output_tokens=definition.max_output_tokens,
        features=_features(None, definition.features),
        prices=[] if definition.price is None else [definition.price],
        offered=True,
        revision=1,
    )


def edited(current: ModelEntry | None, edit: ModelEdit, *, connected: Collection[str]) -> ModelEntry:
    """`current` with the edit's definition in place of its own. Without a `price`, the prices
    stay. A provider that is gone may stay as well, so its models' prices can be corrected."""
    if current is None:
        raise ModelNotFoundError
    if edit.revision != current.revision:
        raise ModelChangedError
    if edit.provider != current.provider:
        _require_connected(edit.provider, connected)
    return current.model_copy(
        update={
            "provider": edit.provider,
            "provider_model": edit.provider_model,
            "max_output_tokens": edit.max_output_tokens,
            "features": _features(current.features, edit.features),
            "prices": current.prices
            if edit.price is None
            else _with_price(current.prices, edit.price, correct=edit.correct_price),
        }
    )


def stopped(current: ModelEntry | None) -> ModelEntry:
    if current is None:
        raise ModelNotFoundError
    return current.model_copy(update={"offered": False})


def resumed(current: ModelEntry | None, *, connected: Collection[str]) -> ModelEntry:
    if current is None:
        raise ModelNotFoundError
    _require_connected(current.provider, connected)
    return current.model_copy(update={"offered": True})


@dataclass(frozen=True)
class ModelEvent:
    """Who changes the table and how: what the events of one act have in common."""

    action: ModelLifecycleAction
    actor: dict[str, str]
    route: str
    correlation_id: str = field(default_factory=new_correlation_id)

    def of(self, model: str, changes: dict[str, object]) -> UsageEvent:
        return UsageEvent(
            event_kind=UsageEventKind.MODEL_LIFECYCLE,
            correlation_id=self.correlation_id,
            route=self.route,
            actor=self.actor,
            action=self.action,
            model=model,
            changes=changes,
        )


def _changes(before: ModelEntry | None, after: ModelEntry) -> dict[str, object]:
    """{field: [before, after]}, without the name, which does not change, and the revision, which
    only counts the changes."""
    old = {} if before is None else before.model_dump(mode="json")
    new = after.model_dump(mode="json", exclude={"name", "revision"})
    return {
        name: [old.get(name), value] for name, value in new.items() if old.get(name) != value
    }


@dataclass(frozen=True)
class ModelTable:
    """The whole table by name: its entries, and the names of those this process cannot read. In
    such a name, a byte that is no UTF-8 is written as `\\xff`."""

    models: list[ModelEntry]
    unreadable: list[str]


def _shown(name: bytes) -> str:
    return name.decode(errors="backslashreplace")


def _read(name: bytes, raw: bytes) -> ModelEntry | None:
    """None for an entry damaged by hand, for instance. It is reported and never raised, so that
    it affects no other model."""
    try:
        entry = ModelEntry.model_validate_json(raw)
        if entry.name.encode() == name:
            return entry
    except ValidationError:
        pass
    # In the message: a handler without a formatter for `extra` would not show the name.
    _LOGGER.error("lag_model_unreadable %r", _shown(name))
    return None


class RedisModelStore:
    """Entries are read with NEVER_DECODE, as the bytes they are: the client's own decoding would
    raise on one that is no UTF-8, and with HGETALL that is the whole table."""

    def __init__(self, redis: Redis, key_prefix: str, usage_store: RedisUsageStore) -> None:
        self._redis = redis
        self._prefix = key_prefix
        self._usage_store = usage_store

    @property
    def models_key(self) -> str:
        return f"{self._prefix}:models"

    @property
    def providers_key(self) -> str:
        return f"{self._prefix}:providers"

    async def get(self, name: str) -> ModelEntry | None:
        """The entry, or None when there is none that can be read."""
        raw = await self._redis.execute_command("HGET", self.models_key, name, NEVER_DECODE=True)
        return None if raw is None else _read(name.encode(), raw)

    async def table(self) -> ModelTable:
        stored = await self._redis.execute_command("HGETALL", self.models_key, NEVER_DECODE=True)
        entries = {name: _read(name, raw) for name, raw in sorted(stored.items())}
        return ModelTable(
            models=[entry for entry in entries.values() if entry is not None],
            unreadable=[_shown(name) for name, entry in entries.items() if entry is None],
        )

    async def write(
        self, name: str, change: Callable[[ModelEntry | None], ModelEntry], event: ModelEvent
    ) -> ModelEntry:
        """Store what `change` makes of the entry, and its event, in one transaction. Returns the
        entry as it is now stored; a change that changes nothing writes nothing.

        Raises what `change` raises, and ModelUnreadableError.
        """
        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(self.models_key)
                    raw = await pipe.execute_command(
                        "HGET", self.models_key, name, NEVER_DECODE=True
                    )
                    current = None if raw is None else _read(name.encode(), raw)
                    if raw is not None and current is None:
                        raise ModelUnreadableError
                    entry = change(current)
                    changes = _changes(current, entry)
                    if not changes:
                        return entry
                    if current is not None:
                        entry = entry.model_copy(update={"revision": current.revision + 1})
                    pipe.multi()
                    pipe.hset(self.models_key, name, entry.model_dump_json())
                    await self._usage_store.commit(pipe, [event.of(name, changes)])
                    return entry
                except WatchError:
                    continue

    async def export(self) -> dict[str, object]:
        """The table as a file parse_table_file() reads. Raises ModelUnreadableError rather than
        leave an entry out."""
        table = await self.table()
        if table.unreadable:
            raise ModelUnreadableError
        return {
            "version": 1,
            "models": [
                entry.model_dump(mode="json", exclude={"revision"}) for entry in table.models
            ],
        }

    async def fill(self, models: Sequence[ModelEntry], event: ModelEvent) -> None:
        """Store `models` and one event for each in one transaction, into an empty table only.
        Raises ModelTableNotEmptyError."""
        while True:
            async with self._redis.pipeline(transaction=True) as pipe:
                try:
                    await pipe.watch(self.models_key)
                    if await pipe.exists(self.models_key):
                        raise ModelTableNotEmptyError
                    pipe.multi()
                    for entry in models:
                        pipe.hset(self.models_key, entry.name, entry.model_dump_json())
                    await self._usage_store.commit(
                        pipe, [event.of(entry.name, _changes(None, entry)) for entry in models]
                    )
                    return
                except WatchError:
                    continue

    async def publish_providers(self, kinds: Mapping[str, str]) -> None:
        """Replace the list of connected providers, each name with its kind. The gateway's to call,
        once it can serve."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.delete(self.providers_key)
            pipe.hset(self.providers_key, mapping=dict(kinds))
            await pipe.execute()

    async def connected_providers(self) -> list[str]:
        return sorted(await self._redis.hkeys(self.providers_key))
