"""An Anthropic provider behind the OpenAI-compatible routes (#128)."""
from __future__ import annotations

import time
from typing import Any, Final

import httpx

from llm_auth_gateway.claude_answer import CATEGORY, MisshapenAnswer, chat_completion
from llm_auth_gateway.claude_request import messages_request
from llm_auth_gateway.openai_errors import (
    INVALID_PROVIDER_JSON,
    REASONING_DETAILS_REJECTED,
    RESPONSES_UNSUPPORTED,
    UNSUPPORTED_PARAMETER,
    openai_error_body,
)
from llm_auth_gateway.provider import (
    CHAT_COMPLETIONS_ROUTE,
    Provider,
    ProviderResult,
    RequestRefused,
    forwarded_retry_headers,
    sanitize_provider_json,
)
from llm_auth_gateway.wire_json import read_json, write_json


MESSAGES_ROUTE: Final = "/v1/messages"
# From this version on no model takes temperature, top_p or top_k, so they do not differ in that.
API_HEADERS: Final = {"anthropic-version": "2026-10-21"}
# In the 400 for thinking that comes back after something before it was changed. It is the only
# error told by its words, which the documentation says to go by; what they advise, a field of the
# Messages API, is out of the caller's reach.
BOUND_ELSEWHERE: Final = "The block is bound to a different conversation"


class AnthropicProvider(Provider):
    async def proxy_json(
        self,
        *,
        route: str,
        body: dict[str, Any],
        correlation_id: str,
        max_output_tokens: int | None = None,
    ) -> ProviderResult:
        if route != CHAT_COMPLETIONS_ROUTE:
            raise RequestRefused(RESPONSES_UNSUPPORTED)
        request = messages_request(body, max_output_tokens=max_output_tokens)
        try:
            content = write_json(request)
        except RecursionError as exc:
            # A call's arguments, and what is in reasoning_details, are read by themselves, as deep
            # as the body may be. In the request they are some levels further down.
            raise RequestRefused(
                UNSUPPORTED_PARAMETER, "messages", "nest what is in it less deeply"
            ) from exc
        response = await self._post(
            route=MESSAGES_ROUTE,
            content=content,
            correlation_id=correlation_id,
            api_headers=API_HEADERS,
        )
        if response.status_code >= 400:
            return self._error(response, correlation_id)
        try:
            completion = chat_completion(
                response.content, settings=self._settings, created=int(time.time())
            )
        except MisshapenAnswer:
            return ProviderResult(
                status_code=502,
                body=openai_error_body(INVALID_PROVIDER_JSON, correlation_id),
                usage=None,
                error_category=INVALID_PROVIDER_JSON,
                provider_status_code=response.status_code,
            )
        return ProviderResult(
            status_code=response.status_code,
            body=completion.body,
            usage=completion.body["usage"],
            error_category=completion.error_category,
        )

    def _error(self, response: httpx.Response, correlation_id: str) -> ProviderResult:
        """The provider's error in the shape every other one under /v1/* has, with its status and
        its words: which value or schema keyword it does not take is said nowhere else."""
        try:
            answer = sanitize_provider_json(read_json(response.content), settings=self._settings)
        except (ValueError, RecursionError):
            # The latter from sanitize_provider_json, which gives up at a nesting read_json reads.
            answer = None
        error = answer.get("error") if isinstance(answer, dict) else None
        if not isinstance(error, dict):
            error = {}
        message, kind, details = error.get("message"), error.get("type"), error.get("details")
        error_category = None
        if not isinstance(message, str) or not isinstance(kind, str):
            body = openai_error_body(INVALID_PROVIDER_JSON, correlation_id)
        elif response.status_code == 400 and BOUND_ELSEWHERE in message:
            error_category = REASONING_DETAILS_REJECTED
            body = openai_error_body(REASONING_DETAILS_REJECTED, correlation_id)
        else:
            code = details.get("error_code") if isinstance(details, dict) else None
            code = code if isinstance(code, str) else None
            if code and CATEGORY.fullmatch(code):
                # What a status alone does not tell an operator: a 429 for a month's spending is
                # theirs to act on, and one for the rate passes by itself.
                error_category = code
            body = {
                "error": {
                    "message": message,
                    "type": kind,
                    "param": None,
                    "code": kind if code is None else code,
                    "correlation_id": correlation_id,
                }
            }
        return ProviderResult(
            status_code=response.status_code,
            body=body,
            usage=None,
            headers=forwarded_retry_headers(response.headers),
            error_category=error_category,
        )
