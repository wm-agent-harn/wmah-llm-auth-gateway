from __future__ import annotations

from pathlib import Path

from llm_auth_gateway.vault import MAX_SECRET_TTL_DAYS


REPO_ROOT = Path(__file__).resolve().parents[2]


def test_readme_states_the_ttl_bound_the_schema_enforces() -> None:
    # #60. The bound lives in one constant; the API section is where an operator looks it up,
    # so a change to the constant that leaves the document behind must fail here.
    document = (REPO_ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    api = document.split("## API 요약", 1)

    assert len(api) == 2, "docs/api.md lost its 'API 요약' section"
    api_section = api[1].split("\n## ", 1)[0]

    assert f"1~{MAX_SECRET_TTL_DAYS}" in api_section
