"""docs/client-guide.md is where a caller learns what differs with a Claude model (#128).

Nothing in the API's shape says it: the address, the key and the format are the same, and a
conversation that loses its `reasoning_details` gets worse answers without an error.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from llm_auth_gateway.claude_request import _FIELDS, DEFAULT_MAX_TOKENS


REPO_ROOT = Path(__file__).resolve().parents[2]
GUIDE = "client-guide.md"
CONFIGURATION = "configuration.md"


def _section(heading: str, document: str = GUIDE) -> str:
    level = heading.split(" ", 1)[0]
    parts = (REPO_ROOT / "docs" / document).read_text(encoding="utf-8").split(f"\n{heading}\n", 1)

    assert len(parts) == 2, f"docs/{document} lost its '{heading}' section"
    # Up to the next heading of the same level or a higher one.
    return re.split(rf"\n#{{1,{len(level)}}} ", parts[1], maxsplit=1)[0]


def _text(heading: str, document: str = GUIDE) -> str:
    """The section as it is read: where its lines are broken says nothing."""
    return " ".join(_section(heading, document).split())


CALLING = "### Claude 모델을 부를 때"
CONNECTING = "#### Claude API 연결"


@pytest.mark.parametrize(
    "said",
    [
        # What goes back, and what may not change before it.
        "messages.append(message)",
        "`reasoning_details`도 함께 저장",
        "`400 reasoning_details_rejected`",
        "오류 없이 낡은 추론",
        "모든 assistant 메시지에서 `reasoning_details`를 지웁니다",
        # What is refused.
        "`400 unsupported_parameter`",
        "`400 responses_unsupported`",
        "`json_object`",
        "`minimal`",
        "`none`",
        # What is taken without a word, beside the fields below.
        "`json_schema`의 `name`",
        "tool 메시지의 `name`",
        "빈 글",
        "공백뿐인 글",
        "같은 key가 두 번",
        "assistant 메시지와 그 `tool_calls` 안의 모르는 필드",
        "`parallel_tool_calls: false`",
        # What a schema may hold, and that some models have to be told to think.
        '`"additionalProperties": false`',
        "`json_schema`에 `description`이 있으면",
        "`nullable`",
        "`minLength`",
        "게이트웨이로는 켤 수 없습니다",
        # The two limits of a system message within a conversation.
        "대화 중간의 system을 받지 않는 모델",
        "도구 결과 바로 뒤의 system을 무시",
        # How an answer ends, and what to do about it.
        "`content_filter`",
        "`length`",
        "도구 호출이 하나도 남지 않습니다",
        "`OpenAI(max_retries=0)`",
        "대화에서 빼세요",
        "`cache_write_tokens`",
        # The clients, and which of them nobody tried.
        "`.model_dump()`",
        "`@openrouter/ai-sdk-provider`",
        "LangChain `ChatOpenAI`는 시험하지 않았습니다",
    ],
)
def test_the_readme_tells_a_caller_what_differs_with_claude(said: str) -> None:
    assert said in _text(CALLING)


@pytest.mark.parametrize("name", sorted(_FIELDS.keys() - {"model", "messages"}))
def test_every_field_the_gateway_knows_for_claude_is_in_the_readme(name: str) -> None:
    assert f"`{name}`" in _section(CALLING)


@pytest.mark.parametrize(
    "said",
    [
        '__KIND="anthropic"',
        '__BASE_URL="https://api.anthropic.com"',
        # Without the kind it seems to work, so there is a way to tell.
        "`400 responses_unsupported`",
        # A key of the whole organization needs a header the gateway does not send.
        "workspace 하나에 묶인 API key",
        "`LAG_UPSTREAM_TIMEOUT_SECONDS`",
        "600초",
        "`max_output_tokens`",
        f"{DEFAULT_MAX_TOKENS:,}",
        "`vision`",
    ],
)
def test_the_readme_tells_an_operator_how_to_connect_claude(said: str) -> None:
    assert said in _text(CONNECTING, CONFIGURATION)


def test_the_readme_says_how_many_calls_go_to_a_provider_at_once() -> None:
    assert "100건" in _section("### Provider 연결", CONFIGURATION)


def test_the_readme_says_whose_words_a_provider_error_has() -> None:
    section = _text("### 오류 형식")

    assert "`messages.2`" in section
    assert "Claude에 보낸 요청의 번호" in section


def test_the_tool_example_is_python() -> None:
    [example] = re.findall(r"```python\n(.*?)```", _section(CALLING), re.DOTALL)

    compile(example, GUIDE, "exec")
