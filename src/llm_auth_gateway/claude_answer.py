"""A Claude answer (Messages API) as the chat completion the caller gets (#128)."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Final

from llm_auth_gateway.config import Settings
from llm_auth_gateway.provider import sanitize_provider_json
from llm_auth_gateway.reasoning_details import make_reasoning_details
from llm_auth_gateway.wire_json import read_json, write_json


# By name: only this logger and the package's own mask what they write (logging.py).
logger = logging.getLogger("llm_auth_gateway.audit")

_FINISH_REASONS: Final = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "schema_enforcement_failed": "length",
    "refusal": "content_filter",
}
_COMPLETE: Final = ("stop", "tool_calls")
_CUT_SHORT: Final = ("max_tokens", "model_context_window_exceeded")
_REFUSAL: Final = "The model declined to answer."

# What of the provider's own words may go into a usage event.
CATEGORY = re.compile(r"[a-z0-9_]{1,64}")

_SPACE = re.compile(r"[ \t\n\r]*")
_COLON = re.compile(r"[ \t\n\r]*:[ \t\n\r]*")
_value_at = json.JSONDecoder().raw_decode


class MisshapenAnswer(Exception):
    """A 200 that is no answer of the Messages API."""


@dataclass(frozen=True)
class ChatCompletion:
    # Masked already (sanitize_provider_json).
    body: dict[str, Any]
    # Why the answer is not a complete one, for the usage event; None when it is.
    error_category: str | None


def chat_completion(raw: bytes, *, settings: Settings, created: int) -> ChatCompletion:
    """The chat completion for `raw`, the body of the provider's 200, answered at `created`.

    Masking comes first: it changes how long a text is, and nothing can be masked in the base64 of
    `reasoning_details`. Raises MisshapenAnswer.
    """
    try:
        text = raw.decode()
        answer = sanitize_provider_json(read_json(text), settings=settings)
        if not isinstance(answer, dict):
            raise MisshapenAnswer("not an object")
        blocks = _blocks(answer)
        arguments = [
            _arguments(block["input"], source, settings) if _is_call(block) else ""
            for block, source in zip(blocks, _input_sources(text))
        ]
    except (ValueError, RecursionError) as exc:
        # The latter from sanitize_provider_json, which gives up at a nesting read_json reads.
        raise MisshapenAnswer("not readable") from exc

    stop_reason = answer.get("stop_reason")
    if not isinstance(stop_reason, str) or not CATEGORY.fullmatch(stop_reason):
        stop_reason = "unknown_stop_reason"
    finish_reason = _FINISH_REASONS.get(stop_reason)
    if finish_reason is None:
        logger.warning("lag_unknown_stop_reason", extra={"lag_stop_reason": stop_reason})
        finish_reason = "length"

    if stop_reason == "refusal":
        message, error_category = _refusal(_object(answer, "stop_details"))
    else:
        message = _message(_finished(blocks, stop_reason, answer.get("stop_sequence")), arguments)
        error_category = None if finish_reason in _COMPLETE else stop_reason

    return ChatCompletion(
        body={
            "id": _field(answer, "id", str),
            "object": "chat.completion",
            "created": created,
            "model": _field(answer, "model", str),
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish_reason,
                    "logprobs": None,
                    "message": message,
                }
            ],
            "usage": _usage(_object(answer, "usage")),
        },
        error_category=error_category,
    )


# --- the shape of an answer -------------------------------------------------------------------


def _field(value: dict[str, Any], name: str, kind: type) -> Any:
    found = value.get(name)
    if not isinstance(found, kind):
        raise MisshapenAnswer(name)
    return found


def _object(value: dict[str, Any], name: str) -> dict[str, Any]:
    """An object that may be missing or null."""
    return {} if value.get(name) is None else _field(value, name, dict)


def _blocks(answer: dict[str, Any]) -> list[dict[str, Any]]:
    blocks = _field(answer, "content", list)
    for block in blocks:
        if not isinstance(block, dict):
            raise MisshapenAnswer("content")
        kind = _field(block, "type", str)
        if kind == "text":
            _field(block, "text", str)
        elif kind == "tool_use":
            _field(block, "id", str)
            _field(block, "name", str)
            _field(block, "input", dict)
    return blocks


def _is_call(block: dict[str, Any]) -> bool:
    return block["type"] == "tool_use"


# --- tool arguments ---------------------------------------------------------------------------


def _spans(text: str, at: int) -> dict[str | int, tuple[int, int]]:
    """Where each value of the object or array at `at` begins and ends, by its key or its place.
    Of a key given twice it is the last value, as in read_json."""
    closing = "}" if text[at] == "{" else "]"
    spans: dict[str | int, tuple[int, int]] = {}
    while text[at] != closing:
        at = _SPACE.match(text, at + 1).end()
        if text[at] == closing:
            break
        key: str | int = len(spans)
        if closing == "}":
            key, at = _value_at(text, at)
            at = _COLON.match(text, at).end()
        _, end = _value_at(text, at)
        spans[key] = (at, end)
        at = _SPACE.match(text, end).end()
    return spans


def _input_sources(text: str) -> list[str]:
    """The `input` of each content block as the provider wrote it, "" where there is none: read
    and written again, 1.50 would be 1.5 and a repeated key would be gone."""
    content = _spans(text, _SPACE.match(text).end())["content"]
    sources = []
    for block in _spans(text, content[0]).values():
        start, end = _spans(text, block[0]).get("input", (0, 0))
        sources.append(text[start:end])
    return sources


def _arguments(masked: dict[str, Any], source: str, settings: Settings) -> str:
    """`source`, or `masked` written again when there is a secret in it, however it is spelled."""
    pairs: list[list[Any]] = []
    # Takes in the pairs of every object, so the earlier value of a repeated key too. It returns
    # None, which stands for an object whose pairs are in the list already.
    json.loads(source, object_pairs_hook=lambda found: pairs.extend(map(list, found)))
    if sanitize_provider_json(pairs, settings=settings) == pairs:
        return source
    return write_json(masked).decode()


# --- the message and its cost -----------------------------------------------------------------


def _finished(
    blocks: list[dict[str, Any]], stop_reason: str, stop_sequence: Any
) -> list[dict[str, Any]]:
    """The blocks without what is no part of the answer."""
    if stop_reason == "schema_enforcement_failed" or stop_reason not in _FINISH_REASONS:
        # None of its calls is to be run, however whole they look. Thinking that came after one is
        # bound to it, and Claude would refuse it without the call.
        first = next((at for at, block in enumerate(blocks) if _is_call(block)), len(blocks))
        return blocks[:first] + [block for block in blocks[first:] if block["type"] == "text"]
    if not blocks:
        return blocks
    *before, last = blocks
    if stop_reason in _CUT_SHORT and _is_call(last):
        # Arguments that were cut short can still look whole.
        return before
    if stop_reason == "stop_sequence" and last["type"] == "text" and isinstance(stop_sequence, str):
        # An OpenAI answer ends before the string it stopped at.
        return [*before, last | {"text": last["text"].removesuffix(stop_sequence)}]
    return blocks


def _message(blocks: list[dict[str, Any]], arguments: list[str]) -> dict[str, Any]:
    """The message for `blocks`; `arguments` has the text of each call's input, at the place the
    call has among them."""
    content = "".join(block["text"] for block in blocks if block["type"] == "text")
    tool_calls = [
        {
            "id": block["id"],
            "type": "function",
            "function": {"name": block["name"], "arguments": source},
        }
        for block, source in zip(blocks, arguments)
        if _is_call(block)
    ]
    message: dict[str, Any] = {
        "role": "assistant",
        "content": content or (None if tool_calls else ""),
        "refusal": None,
    }
    if tool_calls:
        message["tool_calls"] = tool_calls
    if reasoning_details := make_reasoning_details(blocks):
        message["reasoning_details"] = reasoning_details
    return message


def _refusal(details: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The message of a refusal, which may come after part of an answer, and its category."""
    explanation, category = details.get("explanation"), details.get("category")
    if not isinstance(explanation, str) or not explanation:
        explanation = _REFUSAL
    named = isinstance(category, str) and CATEGORY.fullmatch(category)
    message = {"role": "assistant", "content": None, "refusal": explanation}
    return message, f"refusal:{category}" if named else "refusal"


def _usage(usage: dict[str, Any]) -> dict[str, Any]:
    cached = _tokens(usage, "cache_read_input_tokens")
    written = _tokens(usage, "cache_creation_input_tokens")
    # input_tokens is only what went past the cache.
    prompt = _tokens(usage, "input_tokens") + written + cached
    completion = _tokens(usage, "output_tokens")
    reasoning = _tokens(_object(usage, "output_tokens_details"), "thinking_tokens")
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
        "prompt_tokens_details": {"cached_tokens": cached, "cache_write_tokens": written},
        "completion_tokens_details": {"reasoning_tokens": reasoning},
    }


def _tokens(usage: dict[str, Any], name: str) -> int:
    count = usage.get(name)
    if count is None:
        return 0
    # Not isinstance: true is an int as well.
    if type(count) is not int:
        raise MisshapenAnswer(name)
    return count
