from __future__ import annotations

from fastapi import Request

from llm_auth_gateway.config import Settings
from llm_auth_gateway.console_accounts import HashSlots, RedisConsoleAccountStore
from llm_auth_gateway.console_sessions import RedisConsoleSessionStore, RedisLoginLockout
from llm_auth_gateway.daily_usage import RedisDailyUsage
from llm_auth_gateway.model_table import RedisModelStore
from llm_auth_gateway.provider import Provider
from llm_auth_gateway.usage import RedisUsageStore
from llm_auth_gateway.vault import RedisVault


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_console_accounts(request: Request) -> RedisConsoleAccountStore:
    return request.app.state.console_accounts


def get_hash_slots(request: Request) -> HashSlots:
    return request.app.state.hash_slots


def get_console_sessions(request: Request) -> RedisConsoleSessionStore:
    return request.app.state.console_sessions


def get_login_lockout(request: Request) -> RedisLoginLockout:
    return request.app.state.login_lockout


def get_vault(request: Request) -> RedisVault:
    return request.app.state.vault


def get_usage_store(request: Request) -> RedisUsageStore:
    return request.app.state.usage_store


def get_daily_usage(request: Request) -> RedisDailyUsage:
    return request.app.state.daily_usage


def get_model_store(request: Request) -> RedisModelStore:
    return request.app.state.model_store


def get_providers(request: Request) -> dict[str, Provider]:
    return request.app.state.providers
