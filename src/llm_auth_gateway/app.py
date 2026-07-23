from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from inspect import isawaitable

import httpx
import redis.asyncio as redis
from fastapi import FastAPI

from llm_auth_gateway.config import Settings, load_settings
from llm_auth_gateway.console_accounts import HashSlots, RedisConsoleAccountStore
from llm_auth_gateway.console_sessions import RedisConsoleSessionStore, RedisLoginLockout
from llm_auth_gateway.logging import configure_logging
from llm_auth_gateway.provider import OpenAICompatibleProvider
from llm_auth_gateway.routers import admin, admin_console, console, openai
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import RedisVault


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
            redis_client = redis.from_url(
                resolved_settings.redis_url,
                decode_responses=True,
            )
            ping_result = redis_client.ping()
            if isawaitable(ping_result):
                _ = await ping_result
            else:
                _ = ping_result
            http_client = httpx.AsyncClient(headers={})
            app.state.settings = resolved_settings
            app.state.redis = redis_client
            app.state.vault = RedisVault(redis_client, resolved_settings.redis_key_prefix)
            app.state.console_accounts = RedisConsoleAccountStore(
                redis_client,
                resolved_settings.redis_key_prefix,
            )
            # Built here, not at module level: the test suite creates several apps (and event
            # loops) in one process, and a loop-bound primitive would leak between them.
            app.state.hash_slots = HashSlots(resolved_settings.console_hash_slots)
            app.state.console_sessions = RedisConsoleSessionStore(
                redis_client,
                resolved_settings.redis_key_prefix,
                ttl_seconds=resolved_settings.console_session_ttl_seconds,
            )
            app.state.login_lockout = RedisLoginLockout(
                redis_client,
                resolved_settings.redis_key_prefix,
                threshold=resolved_settings.console_lockout_threshold,
                global_threshold=resolved_settings.console_lockout_global_threshold,
                window_seconds=resolved_settings.console_lockout_window_seconds,
            )
            app.state.usage_store = RedisUsageStore(
                redis_client,
                resolved_settings.redis_key_prefix,
            )
            app.state.provider = OpenAICompatibleProvider(resolved_settings, http_client)
            yield
        finally:
            if http_client is not None:
                await http_client.aclose()
            if redis_client is not None:
                await redis_client.aclose()

    app = FastAPI(title="LLM Auth Gateway", version="0.1.0", lifespan=lifespan)
    app.include_router(admin.router)
    app.include_router(admin_console.router)
    app.include_router(console.router)
    app.include_router(openai.router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
