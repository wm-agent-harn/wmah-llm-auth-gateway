from __future__ import annotations

import hashlib

import pytest

from llm_auth_gateway.console_accounts import (
    SALT_BYTES,
    SCRYPT_DKLEN,
    SCRYPT_MAXMEM_BYTES,
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    USERNAME_PATTERN,
)


def test_maxmem_covers_the_configured_cost() -> None:
    """The invariant that keeps a cost bump from 500-ing the service at first login.

    hashlib.scrypt needs roughly 128 * n * r bytes and OpenSSL's default cap is 32 MiB, so
    n >= 2**15 raises ValueError unless maxmem is raised with it. Failing here at unit-test
    time is the whole point: the alternative is discovering it in production.
    """
    assert SCRYPT_MAXMEM_BYTES >= 2 * 128 * SCRYPT_N * SCRYPT_R


def test_the_configured_cost_actually_runs() -> None:
    # Belt and braces: the arithmetic above could hold while OpenSSL still refuses.
    derived = hashlib.scrypt(
        b"password",
        salt=b"\x00" * SALT_BYTES,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM_BYTES,
    )

    assert len(derived) == SCRYPT_DKLEN


def test_default_maxmem_would_reject_this_cost() -> None:
    """Pins *why* SCRYPT_MAXMEM_BYTES is not optional. If this ever stops raising, OpenSSL
    changed its default and the comment on the constant should be revisited."""
    with pytest.raises(ValueError):
        hashlib.scrypt(
            b"password",
            salt=b"\x00" * SALT_BYTES,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=SCRYPT_DKLEN,
        )


@pytest.mark.parametrize("username", ["hoonly01", "a1", "dot.user", "dash-user", "under_score"])
def test_username_pattern_accepts_expected_handles(username: str) -> None:
    assert USERNAME_PATTERN.match(username)


@pytest.mark.parametrize(
    "username",
    [
        "A",  # too short and uppercase
        "Upper",  # uppercase
        ".leading",  # must start alphanumeric
        "with space",
        "with:colon",  # would collide with the Redis key namespace separator
        "x" * 33,  # too long
        "",
    ],
)
def test_username_pattern_rejects_unsafe_handles(username: str) -> None:
    assert USERNAME_PATTERN.match(username) is None
