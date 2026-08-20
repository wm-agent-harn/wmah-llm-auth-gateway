"""Common-password rejection for user-chosen console passwords (OWASP ASVS 5.0 §6.2.4).

§6.2.4 asks for a check against "at least, the top 3000 passwords which match the
application's password policy, e.g. minimum length". Read literally against this console's
12-character minimum that requirement is empty: of the 3000 most common passwords in the
source this list is drawn from, **zero** are 12 characters or longer, and across its full
99,840 lines only 1,212 are. A denylist built by filtering a top-3000 list by length would
reject nothing the length rule does not already reject, so shipping one would satisfy the
letter of the control and none of its intent.

What actually threatens a 12-character minimum is common material that has been *padded* to
reach it: `password1234`, `qwerty123456`, `p@ssw0rd1234`, `passwordpassword`. So the list is
consulted three ways, all offline, all against one bundled file:

1. directly, against the NFKC-casefolded candidate — this is what the bundled list's 1,197
   policy-matching entries are for;
2. against reduced forms of the candidate, produced by stripping the decoration that padding
   adds (trailing digits, surrounding punctuation, leet substitutions) — this is what puts
   the top 3000 to work, since the base a padded password reduces to is usually short;
3. against the repeating unit, when the whole candidate is one unit repeated — a password
   that is `abc` four times is worth exactly `abc`, and `abc` is too short to clear the
   floor that rule 2 applies to its fragments.

Measured on a 32-entry corpus of realistic padded-weak passwords, rule 1 alone rejects 14
and all three together reject 32, with no rejection among the 18 strong passwords in the same
file — see tests/unit/test_common_passwords.py, which pins both figures.

Nothing here is a composition rule: ASVS §6.2.5 (also L1) forbids requiring particular
character types, and no check below inspects whether a class of character is present.
"""

from __future__ import annotations

import unicodedata
from importlib.resources import files
from typing import Final


COMMON_PASSWORD_RESOURCE: Final = "data/common_passwords.txt"

# A reduced form shorter than this is never matched against the list. Stripping decoration
# off a password whose alphabet is not ASCII can leave a very short fragment — `엄마손파이2026`
# reduces to `2026` — and a fragment that short carries no evidence about the password it
# came from. Rule 3 is exempt because a repeating unit accounts for the whole candidate
# rather than being a leftover of it.
MIN_REDUCED_LENGTH: Final = 4

# Backstop on the reduction closure. Every transform either shortens its input or is
# idempotent, so the closure settles well below this in practice; the cap only guarantees
# that a hostile input cannot make the walk unbounded.
MAX_REDUCED_FORMS: Final = 48

# Digits and symbols conventionally substituted for letters, applied as a single pass:
# `p@ssw0rd1234` becomes `password1234`, which then reduces to `password`. The mapping runs
# one way only — letters are never turned into digits — so it can only ever reveal a common
# word that was disguised, never invent one.
_LEET_TABLE: Final = str.maketrans(
    {"4": "a", "3": "e", "1": "i", "0": "o", "5": "s", "7": "t",
     "$": "s", "@": "a", "!": "i", "|": "l", "+": "t"}
)


def _load_common_passwords() -> frozenset[str]:
    """Read the bundled list. Raises at import time if it is missing or empty.

    Failing here rather than at the first password change is deliberate, and matches how the
    scrypt cost constants are handled: a packaging mistake that drops the data file would
    otherwise turn this control off silently, and silence is exactly the failure mode a
    denylist cannot afford.
    """
    text = (
        files("llm_auth_gateway")
        .joinpath(COMMON_PASSWORD_RESOURCE)
        .read_text(encoding="utf-8")
    )
    entries = frozenset(stripped for line in text.splitlines() if (stripped := line.strip()))
    if not entries:
        raise RuntimeError(
            f"{COMMON_PASSWORD_RESOURCE} is empty; the common-password check would be inert"
        )
    return entries


COMMON_PASSWORDS: Final = _load_common_passwords()


def normalize(candidate: str) -> str:
    """NFKC then casefold, so neither case nor a compatibility form is a way around the list.

    NFKC matters because the fullwidth `ｐａｓｓｗｏｒｄ` and the ASCII `password` are the same
    password to anyone typing them, and casefold rather than lower() because it folds forms
    (ß -> ss) that lower() leaves alone.
    """
    return unicodedata.normalize("NFKC", candidate).casefold()


def _strip_symbol_edges(value: str) -> str:
    """Drop leading and trailing characters that are neither letters nor digits."""
    start, end = 0, len(value)
    while start < end and not value[start].isalnum():
        start += 1
    while end > start and not value[end - 1].isalnum():
        end -= 1
    return value[start:end]


def _strip_non_letter_tail(value: str) -> str:
    """Drop a trailing run of anything that is not a letter — the `1234`/`2026!` suffix.

    str.isalpha() is Unicode-aware on purpose: `엄마손파이좋아요2026` must lose `2026` and keep
    the Hangul. An ASCII-only class here would strip the Hangul as well and leave `2026`,
    which is how a strong non-ASCII password gets falsely rejected.
    """
    end = len(value)
    while end > 0 and not value[end - 1].isalpha():
        end -= 1
    return value[:end]


def _strip_non_letter_head(value: str) -> str:
    """The same, at the front — `2026password` and `!!!password` share a base."""
    start = 0
    while start < len(value) and not value[start].isalpha():
        start += 1
    return value[start:]


def _de_leet(value: str) -> str:
    return value.translate(_LEET_TABLE)


def repeating_unit(value: str) -> str:
    """The shortest string whose repetition is exactly `value`, or `value` when there is none."""
    length = len(value)
    for unit in range(1, length // 2 + 1):
        if length % unit == 0 and value == value[:unit] * (length // unit):
            return value[:unit]
    return value


_REDUCTIONS: Final = (
    _strip_symbol_edges,
    _strip_non_letter_tail,
    _strip_non_letter_head,
    _de_leet,
    repeating_unit,
)


def reduced_forms(normalized: str) -> frozenset[str]:
    """Every base the candidate can be stripped down to, including the candidate itself.

    A closure rather than a fixed pipeline because the transforms compose in both orders:
    `p@ssw0rd1234!` needs the symbol strip, then the digit strip, then the leet mapping, and
    a different password needs them in a different order.
    """
    seen: set[str] = set()
    pending = [normalized]
    while pending and len(seen) < MAX_REDUCED_FORMS:
        value = pending.pop()
        if value in seen:
            continue
        seen.add(value)
        for reduce in _REDUCTIONS:
            candidate = reduce(value)
            if candidate and candidate != value:
                pending.append(candidate)
    return frozenset(seen)


def is_common_password(candidate: str) -> bool:
    """True when the candidate is bundled-list material, padding and disguises removed.

    Cheap by construction — a handful of string walks and set lookups, no hashing and no
    I/O — so callers can and should run it before spending a scrypt slot on a password that
    is going to be refused anyway.
    """
    normalized = normalize(candidate)
    if normalized in COMMON_PASSWORDS:
        return True

    for form in reduced_forms(normalized):
        if len(form) >= MIN_REDUCED_LENGTH and form in COMMON_PASSWORDS:
            return True

    unit = repeating_unit(normalized)
    return unit != normalized and unit in COMMON_PASSWORDS
