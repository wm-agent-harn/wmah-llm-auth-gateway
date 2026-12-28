"""A chat completions request as a request of the Messages API (#128).

What Claude has no counterpart for is refused by its place and never dropped without a word: the
caller would take the answer for one to the whole request.

How `messages`, the system text and the tools are translated is a contract, not a detail. Claude's
thinking is bound to what was sent before it, and callers send the whole conversation each time. If
the same messages became another request in a later version, every conversation in progress would
lose its thinking or be refused, though its caller changed nothing.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final

from llm_auth_gateway.openai_errors import (
    REASONING_DETAILS_REJECTED,
    UNSUPPORTED_PARAMETER,
    field_name,
)
from llm_auth_gateway.provider import RequestRefused
from llm_auth_gateway.reasoning_details import ReasoningDetailsRejected, restore_blocks
from llm_auth_gateway.wire_json import read_json


# Anthropic's own clients ask for no more without streaming: at 128,000 tokens an hour it is what
# ten minutes give. A model table may state far more, as what the model can do.
DEFAULT_MAX_TOKENS: Final = 21_333

_CACHED: Final = {"type": "ephemeral"}

_Block = dict[str, Any]
# (the field's name, its value, the request it goes into)
_Translate = Callable[[str, Any, dict[str, Any]], None]


def messages_request(body: dict[str, Any], *, max_output_tokens: int | None) -> dict[str, Any]:
    """The request for `body`, any JSON object. `max_output_tokens` is what the model table states,
    for a caller who does not. Raises RequestRefused."""
    sent = _sent(body)
    for name in sent:
        if name not in _FIELDS:
            raise _refused(field_name(name))
    if "messages" not in sent:
        raise _refused("messages", "send a list of messages")
    request: dict[str, Any] = {}
    for name, translate in _FIELDS.items():
        if name in sent:
            translate(name, sent[name], request)
    default = min(max_output_tokens or DEFAULT_MAX_TOKENS, DEFAULT_MAX_TOKENS)
    request.setdefault("max_tokens", default)
    # Claude caches only where it is asked to. The first mark moves on with the conversation; the
    # second is for callers who send one system text with many questions.
    request["cache_control"] = _CACHED
    if "system" in request:
        request["system"][-1]["cache_control"] = _CACHED
    return request


def _refused(place: str, advice: str = "leave it out") -> RequestRefused:
    return RequestRefused(UNSUPPORTED_PARAMETER, place, advice)


def _sent(value: dict[str, Any]) -> dict[str, Any]:
    """The fields of an object that say something: null is as good as not sent."""
    return {name: field for name, field in value.items() if field is not None}


def _object(place: str, value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _refused(place, "send an object")
    return _sent(value)


def _list(place: str, value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _refused(place, "send a list")
    return value


def _string(place: str, value: Any) -> str:
    if not isinstance(value, str):
        raise _refused(place, "send a string")
    return value


def _flag(place: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise _refused(place, "send true or false")
    return value


def _only(place: str, value: dict[str, Any], *known: str) -> None:
    for name in value:
        if name not in known:
            raise _refused(f"{place}.{field_name(name)}")


def _as_it_is(name: str, value: Any, request: dict[str, Any]) -> None:
    request[name] = value


def _only_if(*accepted: Any) -> _Translate:
    """For a field without a counterpart: these values say what Claude does anyway."""

    def translate(name: str, value: Any, _request: dict[str, Any]) -> None:
        # 1.0 is 1 in JSON as well, but true is not, though Python has them equal.
        same_kind = [one for one in accepted if isinstance(one, bool) == isinstance(value, bool)]
        if value not in same_kind:
            raise _refused(name)

    return translate


def _passed_over(_name: str, _value: Any, _request: dict[str, Any]) -> None:
    """A label for the caller's own use, which changes no answer. Not sent on as Claude's
    metadata, either: callers put names and addresses here, and Anthropic asks for none."""


def _output_limit(name: str, value: Any, request: dict[str, Any]) -> None:
    # Not isinstance: true is an int as well.
    if type(value) is not int:
        raise _refused(name, "send a whole number")
    if request.setdefault("max_tokens", value) != value:
        raise _refused(name, 'send either "max_tokens" or "max_completion_tokens"')


def _stop(name: str, value: Any, request: dict[str, Any]) -> None:
    if isinstance(value, str):
        value = [value]
    request["stop_sequences"] = [
        _string(f"{name}[{at}]", text) for at, text in enumerate(_list(name, value))
    ]


def _reasoning_effort(name: str, value: Any, request: dict[str, Any]) -> None:
    if value == "none":
        request["thinking"] = {"type": "disabled"}
    elif value in ("low", "medium", "high", "xhigh", "max"):
        request.setdefault("output_config", {})["effort"] = value
    else:
        raise _refused(name, 'send "none", "low", "medium", "high", "xhigh" or "max"')


def _response_format(name: str, value: Any, request: dict[str, Any]) -> None:
    kind = value.get("type") if isinstance(value, dict) else None
    if kind == "text":
        _only(name, _sent(value), "type")
        return
    if kind != "json_schema":
        # Claude writes JSON only to a schema that names every key.
        raise _refused(name, 'send the type "json_schema" with a schema')
    _only(name, _sent(value), "type", "json_schema")
    place = f"{name}.json_schema"
    stated = _object(place, value.get("json_schema"))
    # The name is a label, and Claude keeps to every schema, strict or not.
    _only(place, stated, "name", "description", "schema", "strict")
    schema = stated.get("schema")
    if not isinstance(schema, dict):
        raise _refused(f"{place}.schema", "send a JSON schema object")
    if description := _string(f"{place}.description", stated.get("description", "")):
        # The model reads it, and the schema is the one place Claude has for it.
        if "description" in schema:
            own = _string(f"{place}.schema.description", schema["description"])
            description = f"{description}\n{own}"
        schema = schema | {"description": description}
    answer_format = {"type": "json_schema", "schema": schema}
    request.setdefault("output_config", {})["format"] = answer_format


# --- the conversation -------------------------------------------------------------------------


def _messages(name: str, value: Any, request: dict[str, Any]) -> None:
    """Everything between two answers becomes one user turn, the tool results first as the API
    wants them, and after it one system message: the only place it has for system text within a
    conversation. Moved to the front, that text would void the thinking of all answers before it.
    """
    first: list[_Block] = []
    turns: list[dict[str, Any]] = []
    results: list[_Block] = []
    user: list[_Block] = []
    system: list[_Block] = []

    def end_of_turn() -> None:
        for role, blocks in (("user", [*results, *user]), ("system", [*system])):
            if blocks:
                turns.append({"role": role, "content": blocks})
        for blocks in (results, user, system):
            blocks.clear()

    for at, item in enumerate(_list(name, value)):
        place = f"{name}[{at}]"
        message = _object(place, item)
        role = message.get("role")
        if role == "user":
            _only(place, message, "role", "content")
            user += _text_blocks(place, message)
        elif role in ("system", "developer"):
            _only(place, message, "role", "content")
            # The API has a field for what comes before the conversation.
            before_all = not (turns or results or user)
            (first if before_all else system).extend(_text_blocks(place, message))
        elif role == "tool":
            results.append(_tool_result(place, message))
        elif role == "assistant":
            # An answer that says nothing is no turn, so what surrounds it is one.
            if blocks := _assistant(place, message):
                end_of_turn()
                turns.append({"role": role, "content": blocks})
        else:
            raise _refused(f"{place}.role", "send system, developer, user, assistant or tool")
    end_of_turn()
    if first:
        request["system"] = first
    request["messages"] = turns


def _text_blocks(place: str, message: dict[str, Any]) -> list[_Block]:
    """A block for each text in a message's `content`. The API takes no empty ones."""
    texts = _texts(f"{place}.content", message.get("content"), _text_part)
    return [{"type": "text", "text": text} for text in texts if text]


def _texts(place: str, content: Any, read_part: Callable[[str, Any], str]) -> list[str]:
    """The texts of a `content`, which is one text or a list of parts."""
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [read_part(f"{place}[{at}]", part) for at, part in enumerate(content)]
    raise _refused(place, "send text")


def _text_part(place: str, value: Any) -> str:
    part = _object(place, value)
    if part.get("type") != "text":
        raise _refused(f"{place}.type", 'send only parts of the type "text"')
    _only(place, part, "type", "text")
    return _string(f"{place}.text", part.get("text"))


def _tool_result(place: str, message: dict[str, Any]) -> _Block:
    # The name says nothing that the call it answers does not.
    _only(place, message, "role", "tool_call_id", "name", "content")
    call_id = _string(f"{place}.tool_call_id", message.get("tool_call_id"))
    result: _Block = {"type": "tool_result", "tool_use_id": call_id}
    # A result without content is still the answer the call has to have.
    if content := _text_blocks(place, message):
        result["content"] = content
    return result


def _assistant(place: str, message: dict[str, Any]) -> list[_Block]:
    """The blocks of an earlier answer, by whichever model. It is a record and no request, so what
    is not known in it is passed over, unless that would lose what was said or called."""
    if "function_call" in message:
        raise _refused(f"{place}.function_call", 'send the call in "tool_calls"')
    texts = _texts(f"{place}.content", message.get("content", ""), _answer_part)
    texts.append(_string(f"{place}.refusal", message.get("refusal", "")))
    calls = _list(f"{place}.tool_calls", message.get("tool_calls", []))
    tool_uses = [_tool_use(f"{place}.tool_calls[{at}]", call) for at, call in enumerate(calls)]
    try:
        return restore_blocks("".join(texts), tool_uses, message.get("reasoning_details"))
    except ReasoningDetailsRejected as exc:
        raise RequestRefused(REASONING_DETAILS_REJECTED, place) from exc


def _answer_part(place: str, value: Any) -> str:
    part = _object(place, value)
    kind = part.get("type")
    if kind not in ("text", "refusal"):
        raise _refused(f"{place}.type", 'send only parts of the type "text" or "refusal"')
    return _string(f"{place}.{kind}", part.get(kind))


def _tool_use(place: str, value: Any) -> _Block:
    call = _object(place, value)
    if call.get("type") != "function":
        raise _refused(f"{place}.type", 'send only calls of the type "function"')
    call_id = _string(f"{place}.id", call.get("id"))
    place = f"{place}.function"
    function = _object(place, call.get("function"))
    return {
        "type": "tool_use",
        "id": call_id,
        "name": _string(f"{place}.name", function.get("name")),
        "input": _arguments(f"{place}.arguments", function.get("arguments")),
    }


def _arguments(place: str, value: Any) -> dict[str, Any]:
    if value == "":
        return {}
    try:
        arguments = read_json(value) if isinstance(value, str) else None
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        # A model can have written this, and no caller can mend what it meant.
        raise _refused(place, "send a JSON object, or leave out the call together with its result")
    return arguments


# --- tools ------------------------------------------------------------------------------------


def _tools(name: str, value: Any, request: dict[str, Any]) -> None:
    request["tools"] = [
        _tool(f"{name}[{at}]", tool) for at, tool in enumerate(_list(name, value))
    ]


def _tool(place: str, value: Any) -> dict[str, Any]:
    place, function = _function(place, value)
    _only(place, function, "name", "description", "parameters", "strict")
    tool: dict[str, Any] = {"name": _string(f"{place}.name", function.get("name"))}
    if "description" in function:
        tool["description"] = _string(f"{place}.description", function["description"])
    # The schema as it is, the nulls in it included.
    tool["input_schema"] = function.get("parameters", {"type": "object", "properties": {}})
    if not isinstance(tool["input_schema"], dict):
        raise _refused(f"{place}.parameters", "send a JSON schema object")
    if _flag(f"{place}.strict", function.get("strict", False)):
        tool["strict"] = True
    return tool


def _function(place: str, value: Any) -> tuple[str, dict[str, Any]]:
    """What is in the "function" of a tool or a tool choice, and its place."""
    named = _object(place, value)
    if named.get("type") != "function":
        raise _refused(f"{place}.type", 'send only the type "function"')
    _only(place, named, "type", "function")
    place = f"{place}.function"
    return place, _object(place, named.get("function"))


_TOOL_CHOICES: Final = {"auto": "auto", "none": "none", "required": "any"}


def _tool_choice(name: str, value: Any, request: dict[str, Any]) -> None:
    if isinstance(value, dict):
        place, function = _function(name, value)
        _only(place, function, "name")
        chosen = _string(f"{place}.name", function.get("name"))
        request[name] = {"type": "tool", "name": chosen}
    elif isinstance(value, str) and value in _TOOL_CHOICES:
        request[name] = {"type": _TOOL_CHOICES[value]}
    else:
        raise _refused(name, 'send "auto", "none", "required" or one function')


def _parallel_tool_calls(name: str, value: Any, request: dict[str, Any]) -> None:
    choice = request.get("tool_choice", {"type": "auto"})
    # Without tools, or with none to be called, there is nothing to say it of.
    if not _flag(name, value) and request.get("tools") and choice["type"] != "none":
        request["tool_choice"] = choice | {"disable_parallel_tool_use": True}


# What becomes of each field of a request, in this order; one that is not here is refused.
_FIELDS: Final[dict[str, _Translate]] = {
    "model": _as_it_is,
    "messages": _messages,
    "max_completion_tokens": _output_limit,
    "max_tokens": _output_limit,
    "tools": _tools,
    "tool_choice": _tool_choice,
    # After the two it depends on.
    "parallel_tool_calls": _parallel_tool_calls,
    "stop": _stop,
    "reasoning_effort": _reasoning_effort,
    "response_format": _response_format,
    "n": _only_if(1),
    "stream": _only_if(False),
    "temperature": _only_if(1),
    "top_p": _only_if(1),
    "presence_penalty": _only_if(0),
    "frequency_penalty": _only_if(0),
    "logit_bias": _only_if({}),
    "logprobs": _only_if(False),
    "store": _only_if(False),
    "service_tier": _only_if("auto", "default"),
    "modalities": _only_if(["text"]),
    "verbosity": _only_if("medium"),
    "user": _passed_over,
    "safety_identifier": _passed_over,
    "prompt_cache_key": _passed_over,
    "metadata": _passed_over,
}
