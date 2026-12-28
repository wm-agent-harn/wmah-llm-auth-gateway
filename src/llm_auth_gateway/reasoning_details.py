"""What an OpenAI message has no place for in a Claude answer, carried through the caller (#128).

Claude writes thinking between its texts and tool calls and has to get it back there, unchanged. A
chat completion has one `content` and one list of `tool_calls`, so the message also gets
`reasoning_details` with one entry of ours, whose `data` a caller sends back without reading it.

`data` is "lag1." and the base64 of a JSON list with one item for each block, in Claude's order:

  an object  a block that is neither a text nor a tool call, as it came
  a number   a text: that many of the next characters of `content`
  null       the last text: the rest of `content`, whatever its length
  a string   the tool call with this id

Texts and arguments are not repeated in it: `content` and `tool_calls` are what goes back. The end
of the last text may come back trimmed. The front of `content` may not where there are several
texts: each would begin that much too late, and nothing here notices.

Callers keep whole conversations, and Claude refuses thinking that comes back in another place. So
to change this format, or how claude_request.py translates a conversation, give new answers a new
number and go on treating every conversation that holds "lag1." by the rules it began with.
"""
from __future__ import annotations

import base64
import re
from typing import Any, Final

from llm_auth_gateway.wire_json import read_json, write_json


_VERSION: Final = "lag1."
# Every version is ours, so that after a rollback a later one is refused by name or taken out, not
# ignored or sent to another provider.
_OURS = re.compile(r"lag[0-9]+\.")
# Every block a request can hold today except thinking. A caller has other fields for some of them,
# which are checked there, and no way to send the rest.
_NOT_FROM_DATA: Final = (
    "text",
    "image",
    "document",
    "search_result",
    "tool_use",
    "tool_result",
    "server_tool_use",
    "web_search_tool_result",
    "web_fetch_tool_result",
    "code_execution_tool_result",
    "bash_code_execution_tool_result",
    "text_editor_code_execution_tool_result",
    "tool_search_tool_result",
    "container_upload",
)


class ReasoningDetailsRejected(Exception):
    """An entry of ours that cannot be read, or does not fit the message it came with."""


def _is_ours(entry: Any) -> bool:
    data = entry.get("data") if isinstance(entry, dict) else None
    return isinstance(data, str) and _OURS.match(data) is not None


def make_reasoning_details(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The message's `reasoning_details` for the blocks of an answer; empty when `content` and
    `tool_calls` say it all, as they do for one text and the tool calls after it."""
    kinds = [block["type"] for block in blocks]
    if set(kinds[1:] if kinds[:1] == ["text"] else kinds) <= {"tool_use"}:
        return []
    last_text = max((at for at, kind in enumerate(kinds) if kind == "text"), default=None)
    places: list[Any] = []
    for at, block in enumerate(blocks):
        if block["type"] == "tool_use":
            places.append(block["id"])
        elif block["type"] != "text":
            places.append(block)
        else:
            places.append(None if at == last_text else len(block["text"]))
    data = _VERSION + base64.b64encode(write_json(places)).decode()
    # No `id`: a client that takes entries with the same one for repetitions would drop some.
    return [{"type": "reasoning.encrypted", "data": data}]


def restore_blocks(
    text: str, tool_uses: list[dict[str, Any]], reasoning_details: Any
) -> list[dict[str, Any]]:
    """An assistant message's blocks for the Messages API: its text, its calls as `tool_use`
    blocks, and between them what our entry holds, where Claude wrote it.

    Without an entry of ours the text comes first. Texts that are blank are left out, since the
    API refuses them. Raises ReasoningDetailsRejected.
    """
    entries = reasoning_details if isinstance(reasoning_details, list) else []
    ours = [entry["data"] for entry in entries if _is_ours(entry)]
    if len(ours) > 1:
        raise ReasoningDetailsRejected("more than one entry")
    blocks = _placed(ours[0], text, tool_uses) if ours else [_text_block(text), *tool_uses]
    return [block for block in blocks if block["type"] != "text" or block["text"].strip()]


def _text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _placed(data: str, text: str, tool_uses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not data.startswith(_VERSION):
        raise ReasoningDetailsRejected("another version")
    try:
        places = read_json(base64.b64decode(data.removeprefix(_VERSION), validate=True))
    except ValueError as exc:
        raise ReasoningDetailsRejected("not readable") from exc
    uses = {use["id"]: use for use in tool_uses}
    if not isinstance(places, list) or len(uses) != len(tool_uses):
        raise ReasoningDetailsRejected("not a list, or a tool call sent twice")
    blocks: list[dict[str, Any]] = []
    # How much of the text is placed. Cutting that off each time would copy the rest each time.
    at = 0
    for place in places:
        if place is None:
            blocks.append(_text_block(text[at:]))
            at = len(text)
        # Not isinstance: true is an int as well.
        elif type(place) is int and 0 <= place <= len(text) - at:
            blocks.append(_text_block(text[at : at + place]))
            at += place
        elif isinstance(place, str) and place in uses:
            blocks.append(uses.pop(place))
        elif isinstance(place, dict) and _may_go_back(place):
            blocks.append(place)
        else:
            raise ReasoningDetailsRejected("an item that fits nothing")
    if uses or text[at:].strip():
        # Text a caller put where Claude wrote none would vanish without a word.
        raise ReasoningDetailsRejected("a tool call or text without a place")
    return blocks


def _may_go_back(block: dict[str, Any]) -> bool:
    """Whether Claude can have written this block. A kind nobody knows yet may be a new one for
    thinking; the others would open the Messages API to callers past the checks on a request."""
    kind = block.get("type")
    return isinstance(kind, str) and kind not in _NOT_FROM_DATA and "cache_control" not in block


def without_own_reasoning_details(body: dict[str, Any]) -> dict[str, Any]:
    """A request for a provider that is not Claude, without the entries of ours in its messages:
    `body` itself when there are none. What is not shaped like a conversation is left for the
    provider to judge."""
    messages = body.get("messages")
    if not isinstance(messages, list):
        return body
    cleaned = [_without_ours(message) for message in messages]
    if all(new is old for new, old in zip(cleaned, messages)):
        return body
    return body | {"messages": cleaned}


def _without_ours(message: Any) -> Any:
    entries = message.get("reasoning_details") if isinstance(message, dict) else None
    if not isinstance(entries, list) or not any(_is_ours(entry) for entry in entries):
        return message
    kept = [entry for entry in entries if not _is_ours(entry)]
    if kept:
        return message | {"reasoning_details": kept}
    return {name: value for name, value in message.items() if name != "reasoning_details"}
