from __future__ import annotations

import email.message
import json
from collections.abc import Mapping
from typing import Annotated, Any, Final

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from llm_auth_gateway.auth import (
    GatewayAuthFailure,
    authenticate_gateway_secret,
    extract_unverified_kid,
)
from llm_auth_gateway.config import Settings
from llm_auth_gateway.dependencies import (
    get_model_store,
    get_providers,
    get_settings,
    get_usage_store,
    get_vault,
)
from llm_auth_gateway.model_table import MODEL_NAME_MAX_LENGTH, ModelEntry, RedisModelStore
from llm_auth_gateway.openai_errors import (
    INTERNAL_ERROR,
    INVALID_REQUEST_BODY,
    METHOD_NOT_ALLOWED,
    MODEL_NOT_FOUND,
    NOT_FOUND,
    REQUEST_ID_HEADER,
    SHOULD_RETRY_HEADER,
    STREAMING_UNSUPPORTED,
    UNAUTHORIZED,
    UPSTREAM_AUTH_ERROR,
    openai_error_body,
)
from llm_auth_gateway.provider import (
    CHAT_COMPLETIONS_ROUTE,
    RESPONSES_ROUTE,
    Provider,
    ProviderFailure,
    RequestRefused,
    is_streaming_requested,
    sanitize_provider_json,
)
from llm_auth_gateway.security_headers import route_path, under
from llm_auth_gateway.usage import RedisUsageStore, UsageEvent, UsageEventType, new_correlation_id
from llm_auth_gateway.vault import RedisVault
from llm_auth_gateway.wire_json import read_json, write_json


router = APIRouter(tags=["openai-compatible"])
OPENAI_PATH_PREFIX: Final = "/v1"
MODELS_ROUTE: Final = "/v1/models"
CHAT_COMPLETIONS_ACTION = "chat_completions"
RESPONSES_ACTION = "responses"
MODELS_ACTION = "models"
# The fixed parts of a GET /v1/models entry, the OpenAI model object's shape (#106). Static, so
# the answer changes only with the models that are served.
MODEL_OBJECT_CREATED: Final = 0
MODEL_OBJECT_OWNER: Final = "llm-auth-gateway"
# Routing's two refusals, answered under /v1/* in this family's envelope (app.py).
ROUTING_ERROR_TYPES: Final = {
    status.HTTP_404_NOT_FOUND: NOT_FOUND,
    status.HTTP_405_METHOD_NOT_ALLOWED: METHOD_NOT_ALLOWED,
}
# The error_category of a model_not_found whose cause is the provider: the model is offered, and
# this gateway is not connected to where it goes. Never answered, only recorded.
PROVIDER_NOT_CONNECTED: Final = "provider_not_connected"
# The provider refusing the gateway itself (#110): its credentials, with a 402 its billing, or
# with a 403 its access -- Azure answers a blocked network or a suspended resource that way.
# Passed on as they are, an OpenAI SDK would raise them as the caller's own doing.
UPSTREAM_AUTH_STATUSES: Final = frozenset(
    {
        status.HTTP_401_UNAUTHORIZED,
        status.HTTP_402_PAYMENT_REQUIRED,
        status.HTTP_403_FORBIDDEN,
    }
)


def is_openai_path(scope: Scope) -> bool:
    """/v1 itself or a path below it, judged on the path routing matches."""
    return under(route_path(scope), OPENAI_PATH_PREFIX)


class OpenAIRequestId:
    """Every /v1/* answer carries `x-request-id: <correlation id>` (#106).

    The id is minted here, once per request, and published as request.state.correlation_id:
    the endpoints, the routing-error handler and the failover handler (failover.py) all read it
    from there. So the header equals the error body's `correlation_id`, the `X-Request-ID` the
    provider was sent on a proxied call, and the usage events filed under it. Middleware rather
    than a per-response header, because it also reaches what routing raises on the way (404,
    405) and the failover 503 app.py's exception handlers render.

    An exception nothing handled would otherwise become Starlette's plain-text 500 outside every
    middleware, with neither the envelope nor the header. It is answered here as
    `internal_error` and then re-raised: ServerErrorMiddleware, finding the response started,
    sends nothing of its own and re-raises it in turn, so the server still logs it.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_openai_path(scope):
            await self.app(scope, receive, send)
            return
        correlation_id = new_correlation_id()
        scope.setdefault("state", {})["correlation_id"] = correlation_id
        name = REQUEST_ID_HEADER.encode("latin-1")
        value = correlation_id.encode("latin-1")
        response_started = False

        async def send_with_request_id(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = [(n, v) for n, v in message.get("headers", []) if n.lower() != name]
                message = {**message, "headers": [*headers, (name, value)]}
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            if not response_started:
                response = _error_response(
                    status.HTTP_500_INTERNAL_SERVER_ERROR, INTERNAL_ERROR, correlation_id
                )
                await response(scope, receive, send_with_request_id)
            raise


def _model_from_body(body: dict[str, Any]) -> str | None:
    """The model the caller named, or None for what can be no name. An event records it, also
    for a caller without a key, so its length is not the caller's to choose."""
    model = body.get("model")
    if not isinstance(model, str) or len(model) > MODEL_NAME_MAX_LENGTH:
        return None
    if "\x00" in model:
        # PostgreSQL, which the events are copied to, holds it neither as text nor as JSON.
        return None
    try:
        model.encode()
    except UnicodeEncodeError:
        # JSON can spell half a surrogate pair ("\ud800"), which neither a lookup in Redis nor
        # an event can hold.
        return None
    return model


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


class _ProviderAnswer(JSONResponse):
    def render(self, content: Any) -> bytes:
        return write_json(content)


class _InvalidRequestBody(Exception):
    """The body is not a JSON object; answered as invalid_request_body with `status_code`."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        super().__init__(INVALID_REQUEST_BODY)


async def _parse_json_body(request: Request) -> dict[str, Any]:
    # The status codes are the ones the Body() path gave these before #2: 422 for a body that
    # is missing, not JSON by content-type, malformed, more than read_json reads or not an
    # object, 400 for one that is not UTF-8. The body they come with is the /v1 envelope (#106),
    # which echoes nothing of the request back.
    raw = await request.body()
    if not raw or not _is_json_media_type(request.headers.get("content-type")):
        raise _InvalidRequestBody(status.HTTP_422_UNPROCESSABLE_CONTENT)
    try:
        parsed = read_json(raw)
    except UnicodeDecodeError as exc:
        raise _InvalidRequestBody(status.HTTP_400_BAD_REQUEST) from exc
    except ValueError as exc:
        raise _InvalidRequestBody(status.HTTP_422_UNPROCESSABLE_CONTENT) from exc
    if not isinstance(parsed, dict):
        raise _InvalidRequestBody(status.HTTP_422_UNPROCESSABLE_CONTENT)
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


def _error_response(
    status_code: int,
    error_type: str,
    correlation_id: str,
    headers: Mapping[str, str] | None = None,
    param: str | None = None,
    advice: str | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=openai_error_body(error_type, correlation_id, param=param, advice=advice),
        headers=headers,
    )


def routing_error_response(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Routing's 404 or 405 under /v1/*, in this family's envelope; a 405 keeps its Allow."""
    return _error_response(
        exc.status_code,
        ROUTING_ERROR_TYPES[exc.status_code],
        request.state.correlation_id,
        headers=exc.headers,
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
    provider: str | None = None,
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
            provider=provider,
            **_identity_kwargs(source),
        )
    )


async def _record_auth_failure(
    *,
    usage_store: RedisUsageStore,
    exc: GatewayAuthFailure,
    correlation_id: str,
    route: str,
    action: str,
    model: str | None,
    unverified_kid: str | None,
) -> None:
    kid = getattr(exc, "kid", unverified_kid) or unverified_kid
    await _append_proxy_usage(
        usage_store=usage_store,
        event_type=UsageEventType.ATTEMPT,
        correlation_id=correlation_id,
        route=route,
        action=action,
        model=model,
        source=exc,
        kid=kid,
    )
    await _append_proxy_usage(
        usage_store=usage_store,
        event_type=UsageEventType.OUTCOME,
        correlation_id=correlation_id,
        route=route,
        action=action,
        model=model,
        source=exc,
        kid=kid,
        result="auth_failure",
        http_status=exc.status_code,
        error_category=exc.category,
    )


async def _proxy_endpoint(
    request: Request,
    *,
    route: str,
    action: str,
    settings: Settings,
    vault: RedisVault,
    usage_store: RedisUsageStore,
    model_store: RedisModelStore,
    providers: dict[str, Provider],
) -> JSONResponse:
    # Minted by OpenAIRequestId and published on the request, so the app-level Redis failover
    # handler renders its 503 under the same correlation id as the usage events that did land
    # before Redis went read-only (llm_auth_gateway/failover.py).
    correlation_id = request.state.correlation_id
    unverified_kid = extract_unverified_kid(request.headers)

    try:
        subject = await authenticate_gateway_secret(
            headers=request.headers,
            vault=vault,
            settings=settings,
        )
    except GatewayAuthFailure as exc:
        await _record_auth_failure(
            usage_store=usage_store,
            exc=exc,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=await _best_effort_model(request),
            unverified_kid=unverified_kid,
        )
        return _error_response(exc.status_code, UNAUTHORIZED, correlation_id)

    # The body is read only after gateway auth succeeds so unauthenticated
    # requests can never reach body validation (issue #2).
    try:
        body = await _parse_json_body(request)
    except _InvalidRequestBody as exc:
        return _error_response(exc.status_code, INVALID_REQUEST_BODY, correlation_id)
    model = _model_from_body(body)
    # Read for every request, so a change of the table applies to the next one (#127). Before the
    # attempt is written: during a failover that write fails, so an entry read from the node that
    # lost its role reaches no provider.
    entry = await model_store.get(model) if model else None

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
            error_category=STREAMING_UNSUPPORTED,
        )
        return _error_response(status.HTTP_400_BAD_REQUEST, STREAMING_UNSUPPORTED, correlation_id)

    if entry is None or not entry.served(providers):
        not_connected = entry is not None and entry.offered
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.OUTCOME,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=model,
            source=subject,
            result=MODEL_NOT_FOUND,
            http_status=status.HTTP_404_NOT_FOUND,
            error_category=PROVIDER_NOT_CONNECTED if not_connected else MODEL_NOT_FOUND,
        )
        return _error_response(status.HTTP_404_NOT_FOUND, MODEL_NOT_FOUND, correlation_id)

    try:
        provider_result = await providers[entry.provider].proxy_json(
            route=route,
            body={**body, "model": entry.provider_model},
            correlation_id=correlation_id,
            max_output_tokens=entry.max_output_tokens,
        )
    except RequestRefused as exc:
        await _append_proxy_usage(
            usage_store=usage_store,
            event_type=UsageEventType.OUTCOME,
            correlation_id=correlation_id,
            route=route,
            action=action,
            model=model,
            source=subject,
            result=exc.error_type,
            http_status=status.HTTP_400_BAD_REQUEST,
            error_category=exc.error_type,
        )
        return _error_response(
            status.HTTP_400_BAD_REQUEST,
            exc.error_type,
            correlation_id,
            param=exc.param,
            advice=exc.advice,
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
            provider=entry.provider,
        )
        return _error_response(exc.status_code, exc.category, correlation_id)

    upstream_auth_failed = provider_result.status_code in UPSTREAM_AUTH_STATUSES
    result = "success" if provider_result.status_code < 400 else "provider_error"
    provider_status_code = provider_result.provider_status_code
    if provider_status_code is None:
        provider_status_code = provider_result.status_code
    await _append_proxy_usage(
        usage_store=usage_store,
        event_type=UsageEventType.OUTCOME,
        correlation_id=correlation_id,
        route=route,
        action=action,
        model=model,
        source=subject,
        result=result,
        http_status=(
            status.HTTP_502_BAD_GATEWAY if upstream_auth_failed else provider_result.status_code
        ),
        error_category=(
            UPSTREAM_AUTH_ERROR if upstream_auth_failed else provider_result.error_category
        ),
        provider_status_code=provider_status_code,
        provider_usage=provider_result.usage,
        provider=entry.provider,
    )
    if upstream_auth_failed:
        # OpenAI SDKs retry a 5xx twice by default, and the provider would refuse the same
        # credentials again.
        return _error_response(
            status.HTTP_502_BAD_GATEWAY,
            UPSTREAM_AUTH_ERROR,
            correlation_id,
            headers={SHOULD_RETRY_HEADER: "false"},
        )
    return _ProviderAnswer(
        status_code=provider_result.status_code,
        content=provider_result.body,
        headers=provider_result.headers,
    )


@router.post(CHAT_COMPLETIONS_ROUTE)
async def chat_completions(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    model_store: Annotated[RedisModelStore, Depends(get_model_store)],
    providers: Annotated[dict[str, Provider], Depends(get_providers)],
) -> JSONResponse:
    return await _proxy_endpoint(
        request,
        route=CHAT_COMPLETIONS_ROUTE,
        action=CHAT_COMPLETIONS_ACTION,
        settings=settings,
        vault=vault,
        usage_store=usage_store,
        model_store=model_store,
        providers=providers,
    )


@router.post(RESPONSES_ROUTE)
async def responses(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    model_store: Annotated[RedisModelStore, Depends(get_model_store)],
    providers: Annotated[dict[str, Provider], Depends(get_providers)],
) -> JSONResponse:
    return await _proxy_endpoint(
        request,
        route=RESPONSES_ROUTE,
        action=RESPONSES_ACTION,
        settings=settings,
        vault=vault,
        usage_store=usage_store,
        model_store=model_store,
        providers=providers,
    )


def _model_object(entry: ModelEntry) -> dict[str, object]:
    # Not where the model goes, what it is called there or what it costs: those are the operator's.
    stated = entry.model_dump(include={"max_output_tokens", "features"}, exclude_none=True)
    return {
        "id": entry.name,
        "object": "model",
        "created": MODEL_OBJECT_CREATED,
        "owned_by": MODEL_OBJECT_OWNER,
        **stated,
    }


@router.get(MODELS_ROUTE)
async def list_models(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    vault: Annotated[RedisVault, Depends(get_vault)],
    usage_store: Annotated[RedisUsageStore, Depends(get_usage_store)],
    model_store: Annotated[RedisModelStore, Depends(get_model_store)],
    providers: Annotated[dict[str, Provider], Depends(get_providers)],
) -> JSONResponse:
    # The names are the model table's, not a provider's list (#106). Authenticated exactly like the
    # proxy routes, and a refusal is recorded exactly like theirs, so a revoked, expired or forged
    # key tried here leaves the same trace it would on the proxy routes. A success is not
    # recorded -- it reaches no provider -- so a key that still works can be checked here without
    # a usage event, as it already can by an authenticated request whose body is refused.
    correlation_id = request.state.correlation_id
    try:
        await authenticate_gateway_secret(
            headers=request.headers,
            vault=vault,
            settings=settings,
        )
    except GatewayAuthFailure as exc:
        await _record_auth_failure(
            usage_store=usage_store,
            exc=exc,
            correlation_id=correlation_id,
            route=MODELS_ROUTE,
            action=MODELS_ACTION,
            model=None,
            unverified_kid=extract_unverified_kid(request.headers),
        )
        return _error_response(exc.status_code, UNAUTHORIZED, correlation_id)
    table = await model_store.table()
    models = [_model_object(entry) for entry in table.models if entry.served(providers)]
    # Masked like a provider's answer: an operator may have pasted a key as a model's name.
    return JSONResponse(
        content=sanitize_provider_json({"object": "list", "data": models}, settings=settings)
    )
