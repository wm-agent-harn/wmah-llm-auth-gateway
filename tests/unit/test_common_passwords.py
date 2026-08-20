from __future__ import annotations

import pytest

from llm_auth_gateway.console_accounts import generate_temporary_password
from llm_auth_gateway.passwords import (
    COMMON_PASSWORDS,
    MIN_REDUCED_LENGTH,
    is_common_password,
    normalize,
    reduced_forms,
    repeating_unit,
)


# Every entry here is at least 12 characters, so the length rule lets all of them through and
# the only thing standing between them and an accepted password is this module. They are
# grouped by which rule is expected to catch them; the grouping is asserted by the coverage
# tests further down, so a rule that stops working shows up as a specific failure rather than
# as "some corpus number went down".
DIRECT_HITS = (
    "qwerty123456",
    "passwordpassword",
    "aaaaaaaaaaaa",
    "123456789012",
    "abcdefghijkl",
    "1q2w3e4r5t6y",
    "qazwsxedcrfv",
    "password1234",
    "1qaz2wsx3edc",
    "123456123456",
    "welcome12345",
    "iloveyou1234",
    "qwertyuiop123",
    "liverpool123",
)
PADDED_VARIANTS = (
    "Password1234!",
    "P@ssw0rd1234",
    "letmein123456",
    "admin1234567",
    "monkey123456",
    "sunshine1234",
    "football2024",
    "dragon123456",
    "princess1234",
    "baseball1234",
    "superman1234",
    "starwars1234",
    "secret123456",
    "freedom12345",
    "whatever1234",
    "!!!shadow2026!!!",
    "trustno1trustno1",
)
REPEATED_UNITS = ("abcabcabcabc",)

WEAK_CORPUS = DIRECT_HITS + PADDED_VARIANTS + REPEATED_UNITS

# Passwords that must survive. The non-ASCII half is not decoration: this console's users are
# Korean, and an ASCII-only "strip the decoration" implementation reduces `엄마손파이좋아요2026`
# to `2026` and rejects it.
STRONG_CORPUS = (
    "correct horse battery staple",
    "Tr0ub4dor&3xkcd!",
    "glib-marmot-tundra-97",
    "wm-agent-harness-2026",
    "zx8Qv!m2Lp#7dW",
    "Rn4$vTq9Lz#Ke2Wb",
    "opossum.brigade.velvet",
    "lag-console-alice-2026",
    "mornigent-rebalance-01",
    "seoul-busan-jeju-1988",
    "엄마손파이좋아요2026",
    "한글비밀번호안전하게",
    "아침에김치찌개먹었다",
    "서울부산제주1988년",
    "日本語のパスワード123",
    "Ελληνικά-κωδικός-1",
    "café-croissant-42-x",
    # A doubled *strong* unit. Eight characters of real entropy is not weak, so the
    # repetition rule must not fire on it by itself — it fires only when the unit is on the
    # list. If this ever starts failing, the rule has been loosened into a length rule.
    "xK9!mQ2$xK9!mQ2$",
)


@pytest.mark.parametrize("candidate", WEAK_CORPUS)
def test_padded_common_passwords_are_rejected(candidate: str) -> None:
    assert len(candidate) >= 12, "the length rule would already reject this, proving nothing"
    assert is_common_password(candidate) is True


@pytest.mark.parametrize("candidate", STRONG_CORPUS)
def test_strong_passwords_are_accepted(candidate: str) -> None:
    assert is_common_password(candidate) is False


def test_the_direct_check_alone_would_miss_most_of_the_corpus() -> None:
    """The measurement that justifies the reduction rules existing at all.

    A denylist that only matched candidates verbatim would let two thirds of the corpus
    through, because what threatens a 12-character minimum is padded common material rather
    than the bare common password. If this ratio ever collapses towards 1.0, the reduction
    rules have become dead weight and the corpus needs new entries; if it collapses towards
    0, the bundled list has lost its policy-matching arm.
    """
    verbatim = [p for p in WEAK_CORPUS if normalize(p) in COMMON_PASSWORDS]

    assert len(verbatim) == len(DIRECT_HITS)
    assert len(verbatim) < len(WEAK_CORPUS) // 2


@pytest.mark.parametrize("candidate", PADDED_VARIANTS)
def test_padded_variants_are_reached_only_through_a_reduction(candidate: str) -> None:
    # Pins the mechanism, not just the verdict: each of these is absent from the list as
    # typed and present once the padding is stripped.
    assert normalize(candidate) not in COMMON_PASSWORDS
    assert any(
        len(form) >= MIN_REDUCED_LENGTH and form in COMMON_PASSWORDS
        for form in reduced_forms(normalize(candidate))
    )


@pytest.mark.parametrize("candidate", REPEATED_UNITS)
def test_repeated_units_are_reached_only_through_the_repetition_rule(candidate: str) -> None:
    """The rule that exists because MIN_REDUCED_LENGTH would otherwise hide these.

    `abcabcabcabc` reduces to `abc`, which is on the list but below the fragment floor. The
    floor is right for fragments and wrong here, because the unit accounts for the whole
    password rather than being a leftover of it.
    """
    normalized = normalize(candidate)
    unit = repeating_unit(normalized)

    assert normalized not in COMMON_PASSWORDS
    assert len(unit) < MIN_REDUCED_LENGTH
    assert unit in COMMON_PASSWORDS
    assert not any(
        len(form) >= MIN_REDUCED_LENGTH and form in COMMON_PASSWORDS
        for form in reduced_forms(normalized)
    )


def test_case_and_compatibility_forms_are_not_a_way_around_the_list() -> None:
    for variant in ("PASSWORD1234", "PaSsWoRd1234", "ｐａｓｓｗｏｒｄ１２３４"):
        assert is_common_password(variant) is True, variant


def test_generated_temporary_passwords_are_never_rejected() -> None:
    """A false positive here would be an outage, not an inconvenience.

    The admin route mints these and hands them to the user, who must then change them. If the
    checker ever grew a rule broad enough to catch a token this shape, every new account
    would be created with a password its owner is forbidden from replacing like-for-like.
    """
    for _ in range(200):
        assert is_common_password(generate_temporary_password()) is False


def test_reductions_below_the_floor_are_not_matched() -> None:
    """MIN_REDUCED_LENGTH, stated as behaviour rather than as a constant.

    `abc` and `1234` are both on the bundled list, and only the four-character one may reject
    a password on the strength of a leftover fragment. 39 of the bundled entries are shorter
    than four characters and most of them — `!`, `:`, `k.`, bare single letters — are
    artifacts of how the source corpus was collected rather than passwords anyone chose, so a
    hit that short is not evidence about the twelve-character password the fragment came from.
    """
    assert "abc" in COMMON_PASSWORDS
    assert "1234" in COMMON_PASSWORDS

    assert is_common_password("1234!!!!!!!!") is True
    assert is_common_password("abc!!!!!!!!!") is False


def test_stripping_decoration_is_unicode_aware() -> None:
    """The rule that keeps this console usable for the team that runs it.

    An ASCII-only "strip everything that is not [a-z0-9]" reduces `엄마손파이좋아요1234` to
    `1234`, which is on the list — so every Hangul password ending in a number would be
    refused. str.isalpha() treats Hangul as letters, so the reduction stops at the digits.
    """
    assert "1234" in COMMON_PASSWORDS
    assert is_common_password("엄마손파이좋아요1234") is False
    assert is_common_password("日本語のパスワード1234") is False


def test_hangul_is_content_and_is_never_stripped_as_decoration() -> None:
    """The other half of the Unicode property, and the half that only a live entry exposes.

    Stripping a trailing run of "everything that is not [a-z]" collapses `엄마손파이좋아요1234`
    to nothing, which the closure drops — so that case alone cannot tell a Unicode-aware
    implementation from an ASCII-only one. These two can: `love` is on the list, and an
    ASCII-only strip reduces both of them to exactly `love` and refuses them, even though
    nine Hangul syllables of content is not decoration around a four-letter word.
    """
    assert "love" in COMMON_PASSWORDS

    assert is_common_password("love한글비밀번호안전하게요") is False
    assert is_common_password("한글비밀번호안전하게요love") is False


def test_reduction_closure_is_bounded_for_a_maximum_length_password() -> None:
    # max_length on the request model is 1024. The closure must stay small there, because
    # this runs before the slot budget is consulted and is supposed to be free.
    from llm_auth_gateway.passwords import MAX_REDUCED_FORMS

    forms = reduced_forms(normalize("a1!" * 341 + "b"))

    assert len(forms) <= MAX_REDUCED_FORMS


def test_repeating_unit_returns_the_value_when_there_is_no_repetition() -> None:
    assert repeating_unit("abcdef") == "abcdef"
    assert repeating_unit("abcabc") == "abc"
    assert repeating_unit("aaaa") == "a"
    assert repeating_unit("") == ""
