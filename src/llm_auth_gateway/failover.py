"""The 503 the gateway answers with while a Redis failover is in flight.

Two properties are load-bearing here, and neither is incidental.

*Temporality.* A failover 503 is transient — the same request succeeds once the pair has
finished electing and the facade has re-probed — but a permanently dead Redis produces the
identical status code. RFC 9110 §15.6 asks the body to carry "an explanation of the error
situation, and whether it is a temporary or permanent condition", so every envelope below
states that condition in machine-readable form and the response carries ``Retry-After``
(§15.6.4 permits it on 503; §10.2.3 fixes the integer delay-seconds form).

*Envelope stability.* The handlers in ``app.py`` are registered app-wide, but this service
speaks three different error shapes depending on the route family: ``/v1/*`` answers with
``{"error": {message, type, param, code, correlation_id}}`` (``openai_errors.py``), ``/admin/*`` and
``/console/*`` answer with ``{"detail": {"error": ...}}`` (FastAPI's rendering of their
``HTTPException(detail={...})``). One shared shape for the failover 503 means an
OpenAI-compatible client that has only ever parsed ``error.type`` receives a bare string
there on the one day Redis moves — an unparseable change, not a new error code. Each family
therefore gets its own rendering of the same facts.

This module deliberately contains no retry. Failing the request whole is the design (see the
ReadOnly handler comment in ``app.py``): an in-flight WATCH/MULTI/EXEC is dropped rather than
half-applied, and RFC 9110 §9.2.2 says a client SHOULD NOT automatically retry a request with
a non-idempotent method. The gateway's job is to say the condition is temporary and let the
caller decide.
"""
from __future__ import annotations

from typing import Any

from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from llm_auth_gateway.routers import admin, admin_console, console, openai
from llm_auth_gateway.usage import new_correlation_id


# Kept byte-identical to the pre-existing failover error string so consumers that already
# match on it (dashboards, runbooks) keep matching after the envelope gains fields.
FAILOVER_ERROR_CODE = "redis_unavailable"

# RFC 9110 §15.6 wants "temporary or permanent"; this is that word, machine-readable.
# `google.rpc.Code.UNAVAILABLE` (mapped to HTTP 503) carries the same meaning: "most likely
# a transient condition, which can be corrected by retrying with a backoff".
TEMPORARY_CONDITION = "temporary"

# A client-visible floor, not a measured promotion time: the gateway cannot know when the
# pair finishes electing. What it does know is that the failing request already triggered a
# ROLE re-probe before answering, so the next one lands on the re-resolved master. One second
# keeps a retrying caller from hammering while the probe is still in flight.
RETRY_AFTER_SECONDS = 1

FAILOVER_MESSAGE = (
    "Redis failover in progress: the gateway re-resolved the master and failed this "
    "request whole instead of retrying it, so no partial write was left behind. This is a "
    "temporary condition - retry the request."
)

# Derived from the routers themselves rather than written out, so a route added to either
# family is classified correctly without a second edit here.
_OPENAI_ROUTE_PATHS = frozenset(
    route.path for route in openai.router.routes if isinstance(route, APIRoute)
)
_DETAIL_ENVELOPE_PREFIXES = tuple(
    router.prefix
    for router in (admin.router, admin_console.router, console.router)
    if router.prefix
)


def _transient_fields() -> dict[str, Any]:
    # Built fresh per call: these dicts are handed to JSONResponse and must not be a shared
    # mutable default.
    return {
        "message": FAILOVER_MESSAGE,
        "condition": TEMPORARY_CONDITION,
        "retry_after_seconds": RETRY_AFTER_SECONDS,
    }


def _flat_body() -> dict[str, Any]:
    return {"error": FAILOVER_ERROR_CODE, **_transient_fields()}


def _openai_envelope(request: Request) -> dict[str, Any]:
    # Form A: identical nesting to routers/openai.py `_error_response`, so a proxy client
    # reads `error.type` on a failover 503 exactly as it does on an auth or upstream failure.
    # The correlation id is the one OpenAIRequestId (routers/openai.py) minted for this /v1/*
    # request, which ties this response to whatever usage events landed before Redis went
    # read-only; a fresh id is minted if it is absent so the field is never missing.
    correlation_id = getattr(request.state, "correlation_id", None) or new_correlation_id()
    return {
        "error": {
            "type": FAILOVER_ERROR_CODE,
            "param": None,
            "code": FAILOVER_ERROR_CODE,
            "correlation_id": correlation_id,
            **_transient_fields(),
        }
    }


def _detail_envelope() -> dict[str, Any]:
    # Form B: `/admin/*` and `/console/*` raise HTTPException(detail={"error": ...}), which
    # FastAPI renders under a "detail" key. Same nesting here so one client parser covers
    # every error those routes can produce.
    return {"detail": _flat_body()}


def _matches_prefix(path: str, prefix: str) -> bool:
    # `/adminfoo` is not inside the `/admin` family; `/admin` and `/admin/secrets` are.
    return path == prefix or path.startswith(f"{prefix}/")


def failover_envelope(request: Request) -> dict[str, Any]:
    """Render the failover error for the route family that ``request`` belongs to."""
    path = request.url.path
    if path in _OPENAI_ROUTE_PATHS:
        return _openai_envelope(request)
    if any(_matches_prefix(path, prefix) for prefix in _DETAIL_ENVELOPE_PREFIXES):
        return _detail_envelope()
    # Anything outside both families (today only `/healthz`, which touches no Redis) keeps
    # the flat top-level shape this handler has always returned.
    return _flat_body()


def failover_response(request: Request) -> JSONResponse:
    """The complete 503: the family's envelope plus the Retry-After that dates it."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=failover_envelope(request),
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )
