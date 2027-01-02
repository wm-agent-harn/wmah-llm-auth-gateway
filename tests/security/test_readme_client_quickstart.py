"""docs/client-guide.md's quick start is the only API description a caller gets (#106).

/docs and /openapi.json are closed on purpose (#103), so what a developer in another project
reads is this section. It must keep the two environment variables, the LangGraph streaming
switch and why, the error categories the gateway actually answers with, and placeholders only.
"""
from __future__ import annotations

import re
from pathlib import Path

from llm_auth_gateway.failover import FAILOVER_ERROR_CODE
from llm_auth_gateway.openai_errors import ERROR_MESSAGES, REQUEST_ID_HEADER


REPO_ROOT = Path(__file__).resolve().parents[2]
SECTION_HEADING = "## 클라이언트 빠른 시작"


def _section() -> str:
    guide = (REPO_ROOT / "docs" / "client-guide.md").read_text(encoding="utf-8")
    parts = guide.split(SECTION_HEADING, 1)

    assert len(parts) == 2, f"docs/client-guide.md lost its '{SECTION_HEADING}' section"
    return parts[1].split("\n## ", 1)[0]


def test_the_quick_start_sets_up_a_client_with_two_environment_variables() -> None:
    section = _section()

    assert 'OPENAI_BASE_URL="https://<gateway-host>/v1"' in section
    assert 'OPENAI_API_KEY="lag_sk_..."' in section
    for client in ("curl", "from openai import", "ChatOpenAI", "StateGraph"):
        assert client in section


def test_the_quick_start_keeps_the_langgraph_streaming_switch_and_its_reason() -> None:
    section = _section()

    assert 'stream_mode="messages"' in section
    assert "disable_streaming=True" in section
    assert "streaming_unsupported" in section


def test_the_quick_start_lists_every_error_category_the_gateway_answers_on_v1() -> None:
    section = _section()

    for error_type in [*ERROR_MESSAGES, FAILOVER_ERROR_CODE]:
        assert f"| `{error_type}` |" in section, error_type


def test_the_quick_start_documents_request_id_retry_headers_and_the_model_list() -> None:
    section = _section()

    assert f"`{REQUEST_ID_HEADER}`" in section
    assert "`retry-after`" in section and "`retry-after-ms`" in section
    assert "x-ratelimit-*" in section
    assert "GET /v1/models" in section
    assert "max_output_tokens" in section and "`features`" in section


def test_the_quick_start_names_no_real_host_or_key() -> None:
    section = _section()

    hosts = set(re.findall(r"https?://([^/\s\"'`)]+)", section))
    assert hosts == {"<gateway-host>"}
    assert not re.search(r"lag_sk_[A-Za-z0-9_-]{16}_[A-Za-z0-9_-]{43}", section)
