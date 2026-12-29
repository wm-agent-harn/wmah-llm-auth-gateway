from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from inspect import isawaitable
from typing import cast

import httpx
import redis.asyncio as redis
from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, Response
from redis.exceptions import ConnectionError as RedisConnectionError, ReadOnlyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from llm_auth_gateway.claude_provider import AnthropicProvider
from llm_auth_gateway.config import Settings, load_settings
from llm_auth_gateway.console_accounts import HashSlots, RedisConsoleAccountStore
from llm_auth_gateway.console_sessions import RedisConsoleSessionStore, RedisLoginLockout
from llm_auth_gateway.daily_usage import RedisDailyUsage
from llm_auth_gateway.failover import failover_response
from llm_auth_gateway.logging import configure_logging
from llm_auth_gateway.model_table import (
    ModelEntry,
    ModelEvent,
    ModelTableError,
    ModelTableNotEmptyError,
    RedisModelStore,
)
from llm_auth_gateway.provider import OpenAICompatibleProvider, Provider
from llm_auth_gateway.redis_master import MasterAwareRedis, default_redis_client_factory
from llm_auth_gateway.routers import admin, admin_console, admin_models, console, openai
from llm_auth_gateway.usage import ModelLifecycleAction, RedisUsageStore
from llm_auth_gateway.vault import RedisVault


_AUDIT_LOGGER = logging.getLogger("llm_auth_gateway.audit")
# The audit sink can be set to keep a day of the stream at the least.
COUNT_USAGE_EVERY_SECONDS = 3600
# A count that is called off still waits for Redis to answer, which one that hangs never does.
END_COUNT_WITHIN_SECONDS = 5


async def _reselect_redis_master(app: FastAPI, reason: str) -> None:
    """Ask the Redis facade to re-probe for the current master. Never raises."""
    supervisor = getattr(app.state, "redis", None)
    reselect = getattr(supervisor, "reselect", None)
    if reselect is None:
        return
    try:
        await reselect()
    except Exception:
        # No master reachable right now (e.g. promotion not finished yet); the next
        # failing request retries. An exception handler must never raise.
        _AUDIT_LOGGER.warning(
            "redis_master_reselect_failed",
            extra={"lag_redis_reselect_reason": reason},
        )


async def _keep_counting_usage(app: FastAPI) -> None:
    """Count the console's daily usage now and every hour, so that events are counted before they
    are trimmed although nobody opens the console (#129). Whatever fails is tried again the next
    hour: what was not counted is still in the stream."""
    while True:
        try:
            await app.state.daily_usage.count_new()
        except Exception as exc:
            _AUDIT_LOGGER.warning("lag_daily_usage_failed: %s", type(exc).__name__)
            if isinstance(exc, ReadOnlyError | RedisConnectionError):
                await _reselect_redis_master(app, "daily_usage")
        await asyncio.sleep(COUNT_USAGE_EVERY_SECONDS)


async def _start_model_table(settings: Settings, store: RedisModelStore) -> None:
    """Fill an empty model table from LAG_MODELS, warn of what callers will be refused, and tell
    the admin app which providers are connected (#127)."""
    connected = settings.providers
    names = settings.listed_models
    if names and len(connected) == 1:
        (provider,) = connected
        entries = [
            ModelEntry(name=name, provider=provider, provider_model=name, offered=True, revision=1)
            for name in names
        ]
        event = ModelEvent(
            ModelLifecycleAction.IMPORT,
            actor={"kind": "gateway_start", "id": "LAG_MODELS"},
            route="LAG_MODELS",
        )
        try:
            await store.fill(entries, event)
        except ModelTableNotEmptyError:
            # Every start but the first: the table is the operators' from then on.
            pass

    # Each warning is in its message whole: a handler without a formatter for `extra` would show
    # only that.
    table = await store.table()
    if not table.models and not table.unreadable:
        if names:
            _AUDIT_LOGGER.warning(
                "lag_models_ignored: LAG_MODELS fills an empty model table only while exactly one "
                "provider is connected"
            )
        _AUDIT_LOGGER.warning(
            "lag_model_table_empty: every request is refused until a model is added"
        )
    not_connected = [
        f"{entry.name} ({entry.provider})"
        for entry in table.models
        if entry.offered and not entry.served(connected)
    ]
    if not_connected:
        _AUDIT_LOGGER.warning(
            "lag_models_not_served: the provider of these models is not connected: %s",
            ", ".join(not_connected),
        )

    # Last, when nothing can stop the start any more: the admin app takes a model for every
    # provider named here.
    await store.publish_providers({name: one.kind for name, one in connected.items()})


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        configure_logging(secrets=resolved_settings.secret_values)
        redis_client = None
        providers: dict[str, Provider] = {}
        counting = None
        try:
            redis_client = MasterAwareRedis(
                resolved_settings.redis_candidate_list,
                factory=default_redis_client_factory,
            )
            await redis_client.start()
            ping_result = redis_client.ping()
            if isawaitable(ping_result):
                _ = await ping_result
            else:
                _ = ping_result
            for name, provider_settings in resolved_settings.providers.items():
                provider_class = (
                    AnthropicProvider
                    if provider_settings.kind == "anthropic"
                    else OpenAICompatibleProvider
                )
                providers[name] = provider_class(
                    resolved_settings, provider_settings, httpx.AsyncClient(headers={})
                )
            app.state.settings = resolved_settings
            app.state.redis = redis_client
            # The stores are typed to redis.asyncio.Redis; MasterAwareRedis is a duck-typed
            # drop-in (it delegates every operation to the live master client), so hand them
            # the same object under that static type. app.state.redis keeps the facade so the
            # failover exception handlers can call reselect() on it.
            store_redis = cast("redis.Redis", redis_client)
            app.state.vault = RedisVault(store_redis, resolved_settings.redis_key_prefix)
            app.state.console_accounts = RedisConsoleAccountStore(
                store_redis,
                resolved_settings.redis_key_prefix,
            )
            # Built here, not at module level: the test suite creates several apps (and event
            # loops) in one process, and a loop-bound primitive would leak between them.
            app.state.hash_slots = HashSlots(resolved_settings.console_hash_slots)
            app.state.console_sessions = RedisConsoleSessionStore(
                store_redis,
                resolved_settings.redis_key_prefix,
                ttl_seconds=resolved_settings.console_session_ttl_seconds,
            )
            app.state.login_lockout = RedisLoginLockout(
                store_redis,
                resolved_settings.redis_key_prefix,
                threshold=resolved_settings.console_lockout_threshold,
                global_threshold=resolved_settings.console_lockout_global_threshold,
                window_seconds=resolved_settings.console_lockout_window_seconds,
            )
            app.state.usage_store = RedisUsageStore(
                store_redis,
                resolved_settings.redis_key_prefix,
            )
            app.state.daily_usage = RedisDailyUsage(
                store_redis,
                resolved_settings.redis_key_prefix,
            )
            app.state.model_store = RedisModelStore(
                store_redis,
                resolved_settings.redis_key_prefix,
                app.state.usage_store,
            )
            app.state.providers = providers
            await _start_model_table(resolved_settings, app.state.model_store)
            counting = asyncio.create_task(_keep_counting_usage(app))
            yield
        finally:
            if counting is not None:
                counting.cancel()
                await asyncio.wait([counting], timeout=END_COUNT_WITHIN_SECONDS)
            for provider in providers.values():
                await provider.aclose()
            if redis_client is not None:
                await redis_client.aclose()

    # No /docs, /redoc or /openapi.json: FastAPI would serve them to anyone, and the description
    # names every route, /admin/* among them. The admin app turns them off the same way.
    app = FastAPI(
        title="LLM Auth Gateway",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.include_router(admin.router)
    app.include_router(admin_console.router)
    app.include_router(admin_models.router)
    app.add_exception_handler(ModelTableError, admin_models.refused)
    app.include_router(console.router)
    app.include_router(openai.router)
    # Outside the exception handlers below, so the answers they render are covered too.
    app.add_middleware(console.ConsoleNoStore)
    app.add_middleware(openai.OpenAIRequestId)

    @app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> Response:
        # Routing's 404 and 405 under /v1/* answer in that family's envelope, where an
        # OpenAI-compatible client looks for error.type (#106). Everything else keeps FastAPI's
        # own rendering, the {"detail": ...} that /admin/* and /console/* speak.
        if openai.is_openai_path(request.scope) and exc.status_code in openai.ROUTING_ERROR_TYPES:
            return openai.routing_error_response(request, exc)
        return await http_exception_handler(request, exc)

    @app.exception_handler(ReadOnlyError)
    async def _redis_read_only_handler(request: Request, _exc: ReadOnlyError) -> JSONResponse:
        # The elected master demoted under us (failover). Re-resolve so the NEXT request
        # lands on the new master; this request is failed rather than silently retried, so
        # an in-flight WATCH/MULTI/EXEC is dropped whole (no partial write).
        await _reselect_redis_master(request.app, "read_only")
        return failover_response(request)

    @app.exception_handler(RedisConnectionError)
    async def _redis_connection_handler(
        request: Request, _exc: RedisConnectionError
    ) -> JSONResponse:
        await _reselect_redis_master(request.app, "connection_lost")
        return failover_response(request)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
