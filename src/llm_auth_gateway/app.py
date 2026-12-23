from __future__ import annotations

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

from llm_auth_gateway.config import Settings, load_settings
from llm_auth_gateway.console_accounts import HashSlots, RedisConsoleAccountStore
from llm_auth_gateway.console_sessions import RedisConsoleSessionStore, RedisLoginLockout
from llm_auth_gateway.failover import failover_response
from llm_auth_gateway.logging import configure_logging
from llm_auth_gateway.provider import OpenAICompatibleProvider
from llm_auth_gateway.redis_master import MasterAwareRedis, default_redis_client_factory
from llm_auth_gateway.routers import admin, admin_console, console, openai
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import RedisVault


_AUDIT_LOGGER = logging.getLogger("llm_auth_gateway.audit")


async def _reselect_redis_master(request: Request, reason: str) -> None:
    """Ask the Redis facade to re-probe for the current master. Never raises."""
    supervisor = getattr(request.app.state, "redis", None)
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


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        configure_logging(
            secrets=[
                resolved_settings.provider_api_key,
                resolved_settings.admin_token,
                resolved_settings.secret_pepper,
            ]
        )
        redis_client = None
        http_client = None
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
            http_client = httpx.AsyncClient(headers={})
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
            app.state.provider = OpenAICompatibleProvider(resolved_settings, http_client)
            yield
        finally:
            if http_client is not None:
                await http_client.aclose()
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
        await _reselect_redis_master(request, "read_only")
        return failover_response(request)

    @app.exception_handler(RedisConnectionError)
    async def _redis_connection_handler(
        request: Request, _exc: RedisConnectionError
    ) -> JSONResponse:
        await _reselect_redis_master(request, "connection_lost")
        return failover_response(request)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
