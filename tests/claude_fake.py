"""A Messages API that refuses what Anthropic's documentation says it refuses (#128).

The translator and its tests are written by the same hands. A fake that took any request would
pass one that both misread in the same way, so this one checks each request against the documented
rules first. Beside each rule is the title of the page it comes from.

It also signs the thinking it writes and checks the signatures that come back, as the newest models
do, and keeps what it wrote: a request without any thinking is one the API takes, so a translator
that lost it all shows only beside `written`.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import groupby, takewhile
from typing import Any

MESSAGES_PATH = "/v1/messages"
Block = dict[str, Any]

# "Create a Message". Not among them, "API versions" (2026-10-21): temperature, top_p and top_k are
# removed, so any value of theirs is refused on every model.
_FIELDS = frozenset(
    {
        "cache_control",
        "container",
        "diagnostics",
        "inference_geo",
        "max_tokens",
        "messages",
        "metadata",
        "model",
        "output_config",
        "service_tier",
        "speed",
        "stop_sequences",
        "stream",
        "system",
        "thinking",
        "tool_choice",
        "tools",
    }
)
_REQUIRED = ("model", "max_tokens", "messages")


# Where the two kinds of thinking keep what the API recognizes them by.
_SIGNED_IN = {"thinking": "signature", "redacted_thinking": "data"}


def _blocks(content: str | list[Block]) -> list[Block]:
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def _turns(messages: list[dict[str, Any]]) -> list[tuple[str, list[Block]]]:
    # "Create a Message": consecutive messages of one role are one turn.
    return [
        (role, [block for message in group for block in _blocks(message["content"])])
        for role, group in groupby(messages, key=lambda message: message["role"])
    ]


def _refused_text(body: dict[str, Any]) -> str | None:
    # "Create a Message": the text of a text block has at least one character.
    contents = [("system", body.get("system", []))]
    for at, message in enumerate(body["messages"]):
        contents.append((f"messages.{at}.content", message["content"]))
        contents += [
            (f"messages.{at}.content.{n}.content", block.get("content", []))
            for n, block in enumerate(_blocks(message["content"]))
            if block["type"] == "tool_result"
        ]
    for place, content in contents:
        for n, block in enumerate(_blocks(content)):
            if block["type"] == "text" and not block["text"]:
                return f"{place}.{n}.text: String should have at least 1 character"
    return None


def _refused_system(roles: list[str]) -> str | None:
    # "Mid-conversation system messages and tool changes", Limitations: such a message directly
    # follows a user turn, and an assistant turn or nothing follows it. Neighbours are judged
    # together. (After a server tool's result it may stand as well; the gateway has no such tools.)
    turns = [role for role, _ in groupby(roles)]
    for before, role, after in zip([None, *turns], turns, [*turns[1:], None]):
        if role == "system" and (before != "user" or after not in ("assistant", None)):
            return "messages: a `system` message only follows a `user` turn and precedes no other"
    return None


def _refused_tools(messages: list[dict[str, Any]]) -> str | None:
    calls: set[str] = set()
    for role, blocks in [*_turns(messages), ("end", [])]:
        # "Handle tool calls": the results come first in the user message right after the calls,
        # one for each call.
        first = list(takewhile(lambda block: block["type"] == "tool_result", blocks))
        results = {block["tool_use_id"] for block in first}
        if calls - results:
            # "Troubleshooting tool use" has this sentence.
            return "`tool_use` ids were found without `tool_result` blocks immediately after"
        if results - calls or any(b["type"] == "tool_result" for b in blocks[len(first) :]):
            return "a `tool_result` block without its `tool_use` block in the message before"
        calls = {block["id"] for block in blocks if block["type"] == "tool_use"}
        if role != "assistant" and calls:
            return "`tool_use` blocks can only be in `assistant` messages"
    return None


def _unmarked(value: dict[str, Any]) -> dict[str, Any]:
    return {name: item for name, item in value.items() if name != "cache_control"}


def compared(blocks: list[Block]) -> list[Block]:
    """`blocks` as the API compares them with what a thinking block was written after.

    "Prefix checks" says that it compares parsed JSON, without cache_control. That neither blank
    texts nor the blanks around a text count is only in the skill Anthropic publishes for this
    API; nobody has tried it on the real one for this gateway.
    """
    seen = []
    for block in map(_unmarked, blocks):
        if block["type"] == "text":
            block["text"] = block["text"].strip()
            if not block["text"]:
                continue
        seen.append(block)
    return seen


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True).encode()
    return base64.b64encode(hashlib.sha256(raw).digest()).decode()


def _thinking(
    body: dict[str, Any], turns: list[tuple[str, list[Block]]]
) -> Iterator[tuple[Block, str, list[str], bool]]:
    """Each thinking block of `turns`, the name of the field its signature is in, the two parts it
    has to have, and whether it is the first."""
    # "Prefix checks": a signature is bound to the system text, the tools, every message before it
    # and the blocks before it in its own message, and to the thinking block before it.
    before: list[Any] = [
        compared(_blocks(body.get("system", []))),
        [_unmarked(tool) for tool in body.get("tools", [])],
    ]
    previous = None
    for role, blocks in turns:
        before.append(role)
        for block in blocks:
            name = _SIGNED_IN.get(block["type"])
            if name is None:
                before += compared([block])
                continue
            yield block, name, [_digest(before), _digest(previous)], previous is None
            previous = block[name]


def _refused_thinking(body: dict[str, Any]) -> str | None:
    for block, name, due, is_first in _thinking(body, _turns(body["messages"])):
        if name not in block:
            return f"messages.content.{block['type']}.{name}: Field required"
        # "Prefix checks": the oldest ones may be left out, one in between may not.
        parts = 1 if is_first else 2
        if block[name].split(".")[:parts] != due[:parts]:
            # "Fix a thinking block bound to a different conversation" has this sentence.
            return (
                f"messages.content: Invalid `signature` in `{block['type']}` block. The block is "
                "bound to a different conversation. Remove the block, or set "
                '`thinking.block_binding.prefix_mismatch_behavior` to "drop_block".'
            )
    return None


def refusal(body: dict[str, Any]) -> str | None:
    """Why the API would refuse `body`, in the documentation's words where it has them; None if
    it would not."""
    for name in body:
        if name not in _FIELDS:
            return f"{name}: Extra inputs are not permitted"
    for name in _REQUIRED:
        if name not in body:
            return f"{name}: Field required"
    messages = body["messages"]
    return (
        _refused_text(body)
        or _refused_system([message["role"] for message in messages])
        or _refused_tools(messages)
        or _refused_thinking(body)
    )


def assistant_contents(body: dict[str, Any]) -> list[list[Block]]:
    return [message["content"] for message in body["messages"] if message["role"] == "assistant"]


def error(error_type: str, message: str, **details: Any) -> dict[str, Any]:
    # "Claude API errors", Error shapes.
    named = {"type": error_type, "message": message} | ({"details": details} if details else {})
    return {"type": "error", "error": named, "request_id": "req_demo"}


def answer(*content: Block, **changes: Any) -> dict[str, Any]:
    # "Create a Message": an answer.
    return {
        "id": "msg_demo",
        "type": "message",
        "role": "assistant",
        "model": "demo-claude-upstream",
        "content": list(content or ({"type": "text", "text": "ok"},)),
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "stop_details": None,
        "usage": {"input_tokens": 3, "output_tokens": 1},
    } | changes


@dataclass(frozen=True)
class ReceivedRequest:
    path: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass
class FakeClaude:
    """What it answers to a request that keeps the rules; one that does not is a 400."""

    status: int = 200
    # Bytes go out as they are.
    body: dict[str, Any] | bytes = field(default_factory=answer)
    headers: list[tuple[str, str]] = field(default_factory=list)
    # The two ways of not answering, for whoever puts it behind HTTP.
    delay_seconds: float = 0
    hangs_up: bool = False
    requests: list[ReceivedRequest] = field(default_factory=list)
    # The content of each answer, with the signatures its thinking got.
    written: list[list[Block]] = field(default_factory=list)

    def respond(
        self, path: str, headers: dict[str, str], raw: bytes
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        try:
            asked = json.loads(raw)
        except RecursionError:
            # Written by a gateway that could just do it; what it says is not looked at.
            asked = {"model": "", "max_tokens": 1, "messages": []}
        self.requests.append(ReceivedRequest(path, headers, asked))
        if path != MESSAGES_PATH:
            return 404, [], json.dumps(error("not_found_error", "Not found")).encode()
        if refused := refusal(asked):
            return 400, [], json.dumps(error("invalid_request_error", refused)).encode()
        body = self.body
        if isinstance(body, bytes):
            return self.status, self.headers, body
        if isinstance(body.get("content"), list):
            # Not deepcopy: a test may name one block twice, and each needs a signature of its own.
            content = json.loads(json.dumps(body["content"]))
            turns = [*_turns(asked["messages"]), ("assistant", content)]
            for block, name, due, _ in _thinking(asked, turns):
                block[name] = ".".join(due)
            self.written.append(content)
            body = body | {"content": content}
        return self.status, self.headers, json.dumps(body).encode()
