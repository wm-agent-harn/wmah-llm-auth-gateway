"""The README is short and the detail is in docs/ (#146), so a broken link hides a whole section.

The names in NAMED_ELSEWHERE are how others send a reader here: the admin UI's own error text
says README 「백업과 복구」, and wmah-infra and wmah-ops-console name the admin app's sections.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
DETAIL = sorted((ROOT / "docs").rglob("*.md"))
PAGES = [README, ROOT / "CONTRIBUTING.md", ROOT / "admin-ui" / "README.md", *DETAIL]
NAMED_ELSEWHERE = ("백업과 복구", "관리 앱", "관리 앱 환경 변수", "관리 앱 운영")


def _prose(page: Path) -> str:
    """The page without its code blocks: a `#` or a `](` in a command is neither."""
    return re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8"), flags=re.DOTALL | re.MULTILINE)


def _anchors(page: Path) -> set[str]:
    """The anchors GitHub gives the page: its `<a id>`s, and each heading in lower case with
    the punctuation gone and a hyphen for every space."""
    prose = _prose(page)
    headings = [
        re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")
        for heading in re.findall(r"^#{1,6} (.+)$", prose, re.MULTILINE)
    ]
    assert len(set(headings)) == len(headings), f"{page.name} gives two sections one anchor"
    return {*headings, *re.findall(r'<a id="([^"]+)"></a>', prose)}


def _links(page: Path) -> list[str]:
    return [
        target
        for target in re.findall(r"\]\(([^)\s]+)\)", _prose(page))
        if not re.match(r"[a-z]+:", target)
    ]


@pytest.mark.parametrize("page", PAGES, ids=lambda page: str(page.relative_to(ROOT)))
def test_every_relative_link_opens(page: Path) -> None:
    for link in _links(page):
        path, _, anchor = link.partition("#")
        target = (page.parent / path).resolve() if path else page
        assert target.is_file(), link
        if anchor:
            assert anchor in _anchors(target), link


def test_the_readme_links_every_detail_page() -> None:
    linked = {(README.parent / link.partition("#")[0]).resolve() for link in _links(README)}

    assert set(DETAIL) <= linked


@pytest.mark.parametrize("name", NAMED_ELSEWHERE)
def test_a_section_others_name_is_one_click_from_the_readme(name: str) -> None:
    anchor = name.replace(" ", "-")
    assert re.search(rf"\[{name}\]\(docs/[\w-]+\.md#{anchor}\)", _prose(README))
