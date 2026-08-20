from __future__ import annotations

import email.message
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from llm_auth_gateway.auth import (
    GatewayAuthFailure,
    authenticate_gateway_secret,
    extract_unverified_kid,
)
from llm_auth_gateway.config import Settings
from llm_auth_gateway.dependencies import get_provider, get_settings, get_usage_store, get_vault
from llm_auth_gateway.provider import (
    CHAT_COMPLETIONS_ROUTE,
    RESPONSES_ROUTE,
    OpenAICompatibleProvider,
    ProviderFailure,
    is_streaming_requested,
)
from llm_auth_gateway.usage import RedisUsageStore, UsageEvent, UsageEventType, new_correlation_id
from llm_auth_gateway.vault import RedisVault


router = APIRouter(tags=["openai-compatible"])
CHAT_COMPLETIONS_ACTION = "chat_completions"
RESPONSES_ACTION = "responses"


def _model_from_body(body: dict[str, Any]) -> str | None:
    model = body.get("model")
    return model if isinstance(model, str) else None


async def _best_effort_model(request: Request) -> str | None:
    # Audit-only enrichment after the auth decision is made; parse failures
    # must never influence the auth-failure response.
    try:
        parsed = json.loads(await request.body())
    except Exception:
        return None
    return _model_from_body(parsed) if isinstance(parsed, dict) else None


def _is_json_media_type(content_type: str | None) -> bool:
    # Mirrors the FastAPI Body() content-type gate: JSON is parsed only for a
    # missing content-type, application/json, or application/*+json.
    if not content_type:
        return True
    message = email.message.Message()
    message["content-type"] = content_type
    if message.get_content_maintype() != "application":
        return False
    subtype = message.get_content_subtype()
    return subtype == "json" or subtype.endswith("+json")


async def _parse_json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        raise RequestValidationError(
            [{"type": "missing", "loc": ("body",), "msg": "Field required", "input": None}]
        )
    if not _is_json_media_type(request.headers.get("content-type")):
        # The Body() path never JSON-parsed these; raw bytes failed dict
        # validation with a 422.
        raise RequestValidationError(
            [
                {
                    "type": "dict_type",
                    "loc": ("body",),
                    "msg": "Input should be a valid dictionary",
                    "input": raw.decode("utf-8", errors="replace"),
                }
            ]
        )
    try:
        parsed = json.loads(raw)
    except UnicodeDecodeError as exc:
        # The Body() path mapped non-UTF-8 bodies to this 400, not a 422.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="There was an error parsing the body",
        ) from exc
    except json.JSONDecodeError as exc:
        raise RequestValidationError(
            [
                {
                    "type": "json_invalid",
                    "loc": ("body", exc.pos),
                    "msg": "JSON decode error",
                    "input": {},
                    "ctx": {"error": exc.msg},
                }
            ]
        ) from exc
    if not isinstance(parsed, dict):
        raise RequestValidationError(
            [
                {
                    "type": "dict_type",
                    "loc": ("body",),
                    "msg": "Input should be a valid dictionary",
                    "input": parsed,
                }
            ]
        )
    return parsed


def _identity_kwargs(source: object | None) -> dict[str, str | None]:
    if source is None:
        return {}
    return {
        key: value
        for key, value in {
            "subject_id": getattr(source, "subject_id", None),
            "subject_type": getattr(source, "subject_type", None),
            "owner": getattr(source, "owner", None),
            "team": getattr(source, "team", None),
            "project": getattr(source, "project", None),
        }.items()
        if value is not None
    }


def _error_response(status_code: int, error_type: str, correlation_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "type": error_type,
                "message": "request rejected by LLM Auth Gateway",
                "correlation_id": correlation_id,
            }
        },
    )


async def _append_proxy_usage(
    *,
    usage_store: RedisUsageStore,
    event_type: UsageEventType,
    correlation_id: str,
    route: str,
    action: str,
    model: str | None,
    source: object | None = None,
    kid: str | None = None,
    result: str | None = None,
    http_status: int | None = None,
    error_category: str | None = None,
    provider_status_code: int | None = None,
    provider_usage: dict[str, object] | None = None,
) -> None:
    await usage_store.append(
        UsageEvent(
            correlation_id=correlation_id,
            route=route,
            event_type=event_type,
            action=action,
            kid=getattr(source, "kid", kid) or kid,
            model=model,
            result=result,
            http_status=http_status,
            error_category=error_category,
            provider_status_code=provider_status_code,
            provider_usage=provider_usage,
            **_identity_kwargs(source),
        )
    )


async def _proxy_endpoint(
    request: Request,
    *,
    route: str,
    action: str,
    settings: Settings,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    provider: OpenAICompatibleProvider,
) -> JSONResponse:
    correlation_id = new_correlation_id()
    # Published on the request so the app-level Redis failover handler can render its 503 in
    # this route family's envelope under the same correlation id as the usage events that
    # did land before Redis went read-only (llm_auth_gateway/failover.py).
    request.state.correlation_id = correlation_id
    unverified_kid = extract_unverified_kid(request.headers)

    try:
        subject = await authenticate_gateway_secret(
            headers=request.headers,
            vault=vault,
            settings=settings,
        )
    except GatewayAuthFailure as exc:
        audit_model = await _best_effort_model(request)
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.ATTEMPT,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=audit_model,
            source=exc,
            kid=getattr(exc, "kid", unverified_kid) or unverified_kid,
        )
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.OUTCOME,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=audit_model,
            source=exc,
            kid=getattr(exc, "kid", unverified_kid) or unverified_kid,
            result="auth_failure",
            http_status=exc.status_code,
            error_category=exc.category,
        )
        return _error_response(exc.status_code, "unauthorized", correlation_id)

    # The body is read only after gateway auth succeeds so unauthenticated
    # requests can never reach framework body validation (issue #2).
    body = await _parse_json_body(request)
    model = _model_from_body(body)

    await _append_proxy_usage(
        usage_store=usage_store,
        event_type=UsageEventType.ATTEMPT,
        correlation_id=correlation_id,
        route=route,
        action=action,
        model=model,
        source=subject,
    )

    if is_streaming_requested(body):
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.OUTCOME,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=model,
            source=subject,
            result="unsupported_stream",
            http_status=status.HTTP_400_BAD_REQUEST,
            error_category="streaming_unsupported",
        )
        return _error_response(status.HTTP_400_BAD_REQUEST, "streaming_unsupported", correlation_id)

    try:
        provider_result = await provider.proxy_json(
            route=route,
            body=body,
            correlation_id=correlation_id,
        )
    except ProviderFailure as exc:
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.OUTCOME,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=model,
            source=subject,
            result=exc.category,
            http_status=exc.status_code,
            error_category=exc.category,
        )
        return _error_response(exc.status_code, exc.category, correlation_id)

    result = "success" if provider_result.status_code < 400 else "provider_error"
    await _append_proxy_usage(
        usage_store=usage_store,
        event_type=UsageEventType.OUTCOME,
        correlation_id=correlation_id,
        route=route,
        action=action,
        model=model,
        source=subject,
        result=result,
        http_status=provider_result.status_code,
        provider_status_code=provider_result.status_code,
        provider_usage=provider_result.usage,
    )
    return JSONResponse(status_code=provider_result.status_code, content=provider_result.body)


@router.post(CHAT_COMPLETIONS_ROUTE)
async def chat_completions(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    provider: Annotated[OpenAICompatibleProvider, Depends(get_provider)],
) -> JSONResponse:
    return await _proxy_endpoint(
        request,
        route=CHAT_COMPLETIONS_ROUTE,
        action=CHAT_COMPLETIONS_ACTION,
        settings=settings,
        vault=vault,
        usage_store=usage_store,
        provider=provider,
    )


@router.post(RESPONSES_ROUTE)
async def responses(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    provider: Annotated[OpenAICompatibleProvider, Depends(get_provider)],
) -> JSONResponse:
    return await _proxy_endpoint(
        request,
        route=RESPONSES_ROUTE,
        action=RESPONSES_ACTION,
        settings=settings,
        vault=vault,
        usage_store=usage_store,
        provider=provider,
    )
