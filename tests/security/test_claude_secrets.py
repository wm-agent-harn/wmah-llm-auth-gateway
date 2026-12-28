"""What must not come out of a gateway with a Claude model, and what must not be changed (#128).

A Claude answer has more places a secret can be in than an OpenAI one: thinking travels to the
caller in base64, where no masking could find it any more, and tool arguments go out as the
provider spelled them.
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Any

import pytest

from tests.claude_fake import answer, error
from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PEPPER,
    SENTINEL_PROVIDER_KEY,
    SENTINEL_SECOND_PROVIDER_KEY,
    chat_payload,
    usage_events,
)
from tests.integration.claude_harness import ClaudeGateway
from tests.security.test_secret_non_leakage import START_SENTINEL, _failed_start

# The key of the Anthropic provider, and what else is masked in any provider's answer.
KEY = SENTINEL_SECOND_PROVIDER_KEY
SECRETS = (KEY, SENTINEL_PROVIDER_KEY, SENTINEL_ADMIN_TOKEN, SENTINEL_PEPPER)
ALL_SECRETS = " ".join(SECRETS)
ALL_MASKED = " ".join(["[REDACTED]"] * len(SECRETS))

HELLO = {"role": "user", "content": "hello"}
LOOKUP = {"type": "tool_use", "id": "toolu_1", "name": "lookup", "input": {"q": 1}}


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    """Everything the records hold, whether or not a handler would print it."""
    render = logging.Formatter().format
    return "\n".join(f"{render(record)} {vars(record)}" for record in caplog.records)


@pytest.fixture
def every_log(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch):
    """caplog with every logger there is at DEBUG, the HTTP client's among them."""
    caplog.set_level(logging.DEBUG)
    for name in list(logging.root.manager.loggerDict):
        caplog.set_level(logging.DEBUG, logger=name)
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
        monkeypatch.setattr(logging.getLogger(name), "disabled", False)
    return caplog


def _data(message: dict[str, Any]) -> str:
    """The inside of the message's `reasoning_details`."""
    [entry] = message["reasoning_details"]
    return base64.b64decode(entry["data"].removeprefix("lag1.")).decode()


def _entry(places: Any) -> dict[str, Any]:
    raw = places if isinstance(places, bytes) else json.dumps(places).encode()
    return {"type": "reasoning.encrypted", "data": "lag1." + base64.b64encode(raw).decode()}


def _assert_nowhere(
    gateway: ClaudeGateway, caplog: pytest.LogCaptureFixture, *absent: str
) -> None:
    events = json.dumps(usage_events(gateway.client))
    logged = _logged(caplog)
    assert "lag_usage_event" in logged  # the control: this is where it would be
    for value in absent:
        assert value not in events
        assert value not in logged


# --- secrets ----------------------------------------------------------------------------------


def test_a_secret_is_masked_wherever_claude_writes_it(
    claude_gateway: ClaudeGateway, every_log: pytest.LogCaptureFixture
) -> None:
    claude_gateway.claude.body = answer(
        {"type": "thinking", "thinking": f"thinking of {ALL_SECRETS}"},
        {"type": "text", "text": f"text {ALL_SECRETS}"},
        {"type": "not_known_yet", "parts": [ALL_SECRETS]},
        LOOKUP | {"input": {"q": ALL_SECRETS, KEY: 1}},
        stop_reason="tool_use",
    )

    response = claude_gateway.post({"messages": [HELLO]})

    assert response.status_code == 200, response.text
    message = response.json()["choices"][0]["message"]
    assert message["content"] == f"text {ALL_MASKED}"
    [call] = message["tool_calls"]
    assert json.loads(call["function"]["arguments"]) == {"q": ALL_MASKED, "[REDACTED]": 1}
    thinking, _text, unknown, _call = json.loads(_data(message))
    assert thinking["thinking"] == f"thinking of {ALL_MASKED}"
    assert unknown["parts"] == [ALL_MASKED]
    for secret in SECRETS:
        assert secret not in response.text
    _assert_nowhere(claude_gateway, every_log, *SECRETS, claude_gateway.secret)


@pytest.mark.parametrize(
    ("status", "body", "said"),
    [
        (
            200,
            answer(
                stop_reason="refusal",
                stop_details={"type": "refusal", "category": KEY, "explanation": ALL_SECRETS},
            ),
            ALL_MASKED,
        ),
        (400, error("invalid_request_error", ALL_SECRETS), ALL_MASKED),
        (400, error(KEY, "no", error_code=KEY), "[REDACTED]"),
        (401, error("authentication_error", ALL_SECRETS), None),
        (500, ALL_SECRETS.encode(), None),
        (200, ALL_SECRETS.encode(), None),
        (200, answer(stop_reason=KEY), None),
    ],
    ids=["refusal", "error", "error type", "own account", "no JSON", "no answer", "stop reason"],
)
def test_a_secret_is_masked_in_what_claude_says_instead_of_an_answer(
    claude_gateway: ClaudeGateway,
    every_log: pytest.LogCaptureFixture,
    status: int,
    body: dict[str, Any] | bytes,
    said: str | None,
) -> None:
    claude_gateway.claude.status, claude_gateway.claude.body = status, body

    response = claude_gateway.post({"messages": [HELLO]})

    for secret in SECRETS:
        assert secret not in response.text
    if said is not None:
        assert said in response.text
    _assert_nowhere(claude_gateway, every_log, *SECRETS, claude_gateway.secret)


def test_the_anthropic_key_is_masked_in_another_providers_answer(
    claude_gateway: ClaudeGateway, capture_upstream
) -> None:
    message = {"role": "assistant", "content": f"the key is {KEY}"}
    capture_upstream.state.response_body = {"choices": [{"index": 0, "message": message}]}

    response = claude_gateway.post(chat_payload())

    assert response.json()["choices"][0]["message"]["content"] == "the key is [REDACTED]"


def test_a_start_refused_for_an_anthropic_provider_prints_no_key() -> None:
    output = _failed_start(
        {
            "LAG_PROVIDERS__CLAUDE__KIND": "anthropic",
            "LAG_PROVIDERS__CLAUDE__BASE_URL": "https://claude.example.com",
            "LAG_PROVIDERS__CLAUDE__API_KEY": f"{START_SENTINEL} with a space",
        }
    )

    assert "providers.claude.api_key" in output
    assert START_SENTINEL not in output


# --- what is no secret ------------------------------------------------------------------------


def test_what_only_looks_like_a_secret_goes_there_and_back_unchanged(
    claude_gateway: ClaudeGateway,
) -> None:
    # The rules for log lines match each of these (#126).
    signature = "Eq+/password=abc,Cookie: a=1; b=2=="
    source = '{"password": null, "header": "Authorization: Bearer YOUR_TOKEN", "n": 1.50}'
    thinking = {"type": "thinking", "thinking": "", "signature": signature}
    text = {"type": "text", "text": 'password = os.environ["DB_PASSWORD"]'}
    marked = json.dumps(answer(thinking, text, LOOKUP | {"input": "INPUT"}, stop_reason="tool_use"))
    # Sent as bytes, so the fake signs nothing and the arguments keep their spelling.
    claude_gateway.claude.body = marked.replace('"INPUT"', source).encode()

    message = claude_gateway.post({"messages": [HELLO]}).json()["choices"][0]["message"]
    result = {"role": "tool", "tool_call_id": "toolu_1", "content": "found"}
    claude_gateway.post({"messages": [HELLO, message, result]})

    assert message["content"] == text["text"]
    assert message["tool_calls"][0]["function"]["arguments"] == source
    returned = claude_gateway.claude.requests[-1].body["messages"][1]["content"]
    assert returned == [thinking, text, LOOKUP | {"input": json.loads(source)}]


# --- the log ----------------------------------------------------------------------------------


def test_no_log_holds_a_prompt_an_answer_a_key_or_the_data_whatever_happens(
    connect_claude, every_log: pytest.LogCaptureFixture
) -> None:
    gateway = connect_claude(upstream_timeout_seconds=0.5)
    claude = gateway.claude
    prompt, said, thought = "PROMPT-SENTINEL", "ANSWER-SENTINEL", "THOUGHT-SENTINEL"
    ask = {"role": "user", "content": prompt}
    text = {"type": "text", "text": said}
    claude.body = answer(
        {"type": "thinking", "thinking": thought},
        text,
        LOOKUP | {"input": {"q": said}},
        stop_reason="tool_use",
    )
    message = gateway.post({"messages": [ask]}).json()["choices"][0]["message"]
    data = message["reasoning_details"][0]["data"]
    result = {"role": "tool", "tool_call_id": "toolu_1", "content": prompt}
    talk = {"messages": [{"role": "system", "content": prompt}, ask, message, result]}
    statuses = []
    for status, body in [
        # The system text is new, so the thinking does not fit: the fake says so itself.
        (200, answer(text)),
        (200, answer(text, stop_reason="brand_new")),
        (200, answer(text, stop_reason="refusal")),
        (200, said.encode()),
        (400, error("invalid_request_error", f"{prompt} {said}")),
        (529, error("overloaded_error", said)),
    ]:
        claude.status, claude.body = status, body
        asked = talk if not statuses else {"messages": [ask]}
        statuses.append(gateway.post(asked).status_code)
    # Refused before anything is sent.
    for asked in (
        {"messages": [ask | {"name": prompt}]},
        {"messages": [ask, message | {"content": f"{said} {said}", "tool_calls": []}]},
        {"messages": [ask], "stop": [{"text": prompt}]},
    ):
        statuses.append(gateway.post(asked).status_code)
    claude.delay_seconds = 1.0
    statuses.append(gateway.post({"messages": [ask]}).status_code)
    claude.delay_seconds, claude.hangs_up = 0, True
    statuses.append(gateway.post({"messages": [ask]}).status_code)

    assert statuses == [400, 200, 200, 502, 400, 529, 400, 400, 400, 504, 502]
    logged = _logged(every_log)
    # The controls: the loggers are on, and the prompt did get as far as the provider.
    assert "lag_unknown_stop_reason" in logged
    assert any(record.name.startswith("httpcore") for record in every_log.records)
    assert prompt in json.dumps([request.body for request in claude.requests])
    for absent in (prompt, said, thought, data, data[5:45], "lag1.", KEY, gateway.secret):
        assert absent not in logged


# --- what a caller sends ----------------------------------------------------------------------


def test_data_that_is_broken_or_holds_what_it_may_not_is_a_400_and_reaches_no_provider(
    claude_gateway: ClaudeGateway,
) -> None:
    thinking = {"type": "thinking", "thinking": "", "signature": "c2ln"}
    entries = {
        "no base64": {"data": "lag1.***"},
        "not ASCII": {"data": "lag1.한글"},
        "deeply nested": _entry(b"[" * 100_000 + b"]" * 100_000),
        "no list": _entry({"type": "thinking"}),
        "another type": _entry([1.5]),
        "a negative length": _entry([-1, None]),
        "a later version": {"data": "lag2.W10="},
        "a cache mark": _entry([thinking | {"cache_control": {"type": "ephemeral"}}, None]),
        **{
            f"a block of type {kind}": _entry([{"type": kind, "text": "x"}, None])
            for kind in ("text", "tool_use", "tool_result", "image", "document")
        },
    }
    for name, entry in entries.items():
        message = {"role": "assistant", "content": "hi", "reasoning_details": [entry]}
        response = claude_gateway.post({"messages": [HELLO, message, HELLO]})

        assert response.status_code == 400, name
        refused = response.json()["error"]
        assert (refused["type"], refused["param"]) == ("reasoning_details_rejected", "messages[1]")
        assert claude_gateway.recorded(response)["error_category"] == "reasoning_details_rejected"
    assert claude_gateway.claude.requests == []


def test_nothing_a_caller_sends_is_repeated_when_it_is_refused(
    claude_gateway: ClaudeGateway, every_log: pytest.LogCaptureFixture
) -> None:
    value = "VALUE-7731"
    call = {"id": value, "type": "function", "function": {"name": value, "arguments": value}}
    bodies: dict[str, dict[str, Any]] = {
        "a value": {"messages": [HELLO], "temperature": value},
        "messages": {"messages": value},
        "a message": {"messages": [value]},
        "a role": {"messages": [{"role": value, "content": value}]},
        "a part": {"messages": [HELLO | {"content": [{"type": value, value: value}]}]},
        "arguments": {"messages": [HELLO, {"role": "assistant", "tool_calls": [call]}]},
        "a tool": {"messages": [HELLO], "tools": [{"type": value, "function": {"name": value}}]},
        "a choice": {"messages": [HELLO], "tool_choice": value},
        "a format": {"messages": [HELLO], "response_format": {"type": value}},
        "a stop": {"messages": [HELLO], "stop": {value: value}},
        "a field's name": {"messages": [HELLO], value: 1},
        "a field's name inside": {"messages": [HELLO | {value: 1}]},
        # Of a name's characters only, but no name is this long.
        "a key as a field's name": {"messages": [HELLO], claude_gateway.secret: 1},
        "a long word as a field's name": {"messages": [HELLO | {"k7731" * 20: 1}]},
    }
    for name, body in bodies.items():
        response = claude_gateway.post(body)

        assert response.status_code == 400, name
        assert response.json()["error"]["type"] == "unsupported_parameter", name
        assert "7731" not in response.text, name
        assert claude_gateway.secret not in response.text, name
    assert claude_gateway.claude.requests == []
    _assert_nowhere(claude_gateway, every_log, "7731", claude_gateway.secret)
