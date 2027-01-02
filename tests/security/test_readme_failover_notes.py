"""docs/client-guide.md pins the failover contract, because the obvious "fix" is the wrong one (issue #35).

A contributor who reads only the code sees a request being thrown away and a retry loop
missing. Both are deliberate: the request is failed whole so an in-flight WATCH/MULTI/EXEC
cannot half-apply, and RFC 9110 9.2.2 says the caller - not the gateway - decides whether a
non-idempotent request may be repeated. That reasoning lives there, so this asserts it is
still there alongside the client-visible half of the contract.
"""
from __future__ import annotations

from pathlib import Path

from llm_auth_gateway.failover import FAILOVER_ERROR_CODE, TEMPORARY_CONDITION


REPO_ROOT = Path(__file__).resolve().parents[2]
SECTION_HEADING = "## Redis failover 시 클라이언트 동작"


def _failover_section() -> str:
    guide = (REPO_ROOT / "docs" / "client-guide.md").read_text(encoding="utf-8")
    parts = guide.split(SECTION_HEADING, 1)

    assert len(parts) == 2, f"docs/client-guide.md lost its '{SECTION_HEADING}' section"
    return parts[1].split("\n## ", 1)[0]


def test_readme_warns_that_the_first_request_after_failover_can_fail() -> None:
    section = _failover_section()

    assert "요청 하나는 실패합니다" in section
    assert "reselect()" in section


def test_readme_documents_the_client_response_contract() -> None:
    section = _failover_section()

    assert "Retry-After" in section
    assert TEMPORARY_CONDITION in section
    assert FAILOVER_ERROR_CODE in section
    # Both envelopes, so a reader of either route family finds their own shape.
    assert "/v1/*" in section
    assert "/admin/*" in section
    assert "재시도" in section


def test_readme_keeps_the_no_automatic_retry_rationale() -> None:
    section = _failover_section()

    assert "WATCH" in section
    assert "9.2.2" in section
