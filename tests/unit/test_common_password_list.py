from __future__ import annotations

import unicodedata
from importlib.resources import files

from llm_auth_gateway.passwords import COMMON_PASSWORD_RESOURCE, COMMON_PASSWORDS


# Pinned from the selection documented in data/common_passwords.NOTICE.md: every entry of the
# 99,840-line source that is either in its top 3000 or at least 12 characters long, NFKC-cased
# and de-duplicated. These are exact, not floors: a truncated file and a file that quietly
# grew a second provenance both have to fail, and "at least N" would catch neither.
EXPECTED_TOTAL = 4167
EXPECTED_POLICY_MATCHING = 1197
EXPECTED_SHORT_BASES = 2970

# The console's minimum, restated here rather than imported: this file is asserting a property
# of the *data*, and it must fail if the data stops matching the policy even when someone has
# just changed the policy constant to make something else pass.
CONSOLE_MIN_PASSWORD_LENGTH = 12


def _raw_lines() -> list[str]:
    text = (
        files("llm_auth_gateway")
        .joinpath(COMMON_PASSWORD_RESOURCE)
        .read_text(encoding="utf-8")
    )
    return text.splitlines()


def test_the_list_has_the_documented_size() -> None:
    assert len(COMMON_PASSWORDS) == EXPECTED_TOTAL


def test_both_selection_arms_are_present() -> None:
    """The count that makes the ASVS claim checkable.

    §6.2.4 asks for the top 3000 *which match the password policy*. Of the source's top 3000,
    zero clear 12 characters — so the policy-matching arm has to be drawn from far deeper in
    the list, and the top-3000 arm is only useful against reduced forms. If either number
    goes to zero the control still passes its own smoke tests while covering half of what it
    claims to.
    """
    policy_matching = [w for w in COMMON_PASSWORDS if len(w) >= CONSOLE_MIN_PASSWORD_LENGTH]
    short_bases = [w for w in COMMON_PASSWORDS if len(w) < CONSOLE_MIN_PASSWORD_LENGTH]

    assert len(policy_matching) == EXPECTED_POLICY_MATCHING
    assert len(short_bases) == EXPECTED_SHORT_BASES


def test_every_entry_is_already_normalized() -> None:
    """Entries are compared against normalize()d candidates, so an entry that is not itself
    normalized is unreachable — dead weight that still counts towards the size assertions."""
    for entry in COMMON_PASSWORDS:
        assert unicodedata.normalize("NFKC", entry).casefold() == entry, entry


def test_the_file_is_sorted_deduplicated_and_free_of_blank_lines() -> None:
    lines = _raw_lines()

    assert lines == sorted(lines)
    assert len(lines) == len(set(lines))
    assert all(line == line.strip() and line for line in lines)
    assert len(lines) == EXPECTED_TOTAL


def test_the_licence_notice_ships_beside_the_data() -> None:
    """The MIT grant this file is redistributed under requires the notice to travel with it,
    so the notice being present is a licence condition rather than documentation hygiene."""
    notice = (
        files("llm_auth_gateway")
        .joinpath("data/common_passwords.NOTICE.md")
        .read_text(encoding="utf-8")
    )

    assert "MIT License" in notice
    assert "SecLists" in notice
    assert "Copyright (c) 2018 Daniel Miessler" in notice
