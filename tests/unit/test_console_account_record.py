from __future__ import annotations

import hashlib
import time

from llm_auth_gateway.console_accounts import (
    SCRYPT_DKLEN,
    SCRYPT_N,
    SCRYPT_P,
    SCRYPT_R,
    TEMP_PASSWORD_PREFIX,
    ConsoleAccount,
    check_password,
    generate_temporary_password,
    hash_password,
    required_maxmem,
)


def _account(password: str = "correct horse battery staple") -> ConsoleAccount:
    password_hash, password_salt = hash_password(password)
    return ConsoleAccount(
        username="alice",
        team="wm-agent-harness",
        password_hash=password_hash,
        password_salt=password_salt,
        scrypt_n=SCRYPT_N,
        scrypt_r=SCRYPT_R,
        scrypt_p=SCRYPT_P,
        scrypt_dklen=SCRYPT_DKLEN,
        auth_epoch="epoch-1",
        created_at="2026-07-23T00:00:00+00:00",
        password_changed_at="2026-07-23T00:00:00+00:00",
    )


def test_correct_password_verifies_and_wrong_password_does_not() -> None:
    account = _account()

    assert check_password(account, "correct horse battery staple") is True
    assert check_password(account, "wrong") is False


def test_each_account_gets_a_distinct_salt() -> None:
    first, first_salt = hash_password("same password")
    second, second_salt = hash_password("same password")

    assert first_salt != second_salt
    assert first != second


def test_verification_uses_the_parameters_stored_on_the_record() -> None:
    # Raising the module constants later must not invalidate existing accounts, so
    # verification reads the record's own cost rather than the current constants.
    account = _account()
    mismatched = ConsoleAccount(**{**account.__dict__, "scrypt_n": SCRYPT_N * 2})

    assert check_password(account, "correct horse battery staple") is True
    # Different cost => different derivation => clean False, not an exception.
    assert check_password(mismatched, "correct horse battery staple") is False


def test_a_record_costlier_than_the_current_constants_still_verifies_cleanly() -> None:
    """Guards the rollback direction of the per-record parameter design.

    An account minted while SCRYPT_N was higher must not blow up once the constant comes
    back down: hashlib.scrypt raises ValueError when maxmem is too small for n*r, so maxmem
    has to be derived from the record's own cost rather than the module constant.
    """
    costly_n = SCRYPT_N * 2
    salt = b"\x11" * 16
    costly_hash = hashlib.scrypt(
        b"stored under a higher cost",
        salt=salt,
        n=costly_n,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=required_maxmem(costly_n, SCRYPT_R),
    ).hex()
    account = ConsoleAccount(
        username="alice",
        team="wm-agent-harness",
        password_hash=costly_hash,
        password_salt=salt.hex(),
        scrypt_n=costly_n,
        scrypt_r=SCRYPT_R,
        scrypt_p=SCRYPT_P,
        scrypt_dklen=SCRYPT_DKLEN,
        auth_epoch="epoch-1",
        created_at="2026-07-23T00:00:00+00:00",
        password_changed_at="2026-07-23T00:00:00+00:00",
    )

    assert check_password(account, "stored under a higher cost") is True
    assert check_password(account, "wrong") is False


def test_absent_account_still_pays_for_one_hash() -> None:
    """AC-14 groundwork: absent-user and wrong-password must not be separable by latency."""
    account = _account()

    start = time.perf_counter()
    assert check_password(account, "wrong") is False
    wrong_password = time.perf_counter() - start

    start = time.perf_counter()
    assert check_password(None, "wrong") is False
    absent_account = time.perf_counter() - start

    ratio = max(wrong_password, absent_account) / min(wrong_password, absent_account)
    assert ratio < 2.0, f"timing gap too wide: {ratio:.2f}x"


def test_public_dict_never_exposes_hash_salt_or_epoch() -> None:
    public = _account().public_dict()

    assert set(public) == {"username", "team", "created_at", "password_changed_at"}


def test_from_redis_round_trips_a_stored_mapping() -> None:
    account = _account()
    stored = {
        "username": account.username,
        "team": account.team,
        "password_hash": account.password_hash,
        "password_salt": account.password_salt,
        "scrypt_n": str(account.scrypt_n),
        "scrypt_r": str(account.scrypt_r),
        "scrypt_p": str(account.scrypt_p),
        "scrypt_dklen": str(account.scrypt_dklen),
        "auth_epoch": account.auth_epoch,
        "created_at": account.created_at,
        "password_changed_at": account.password_changed_at,
    }

    assert ConsoleAccount.from_redis(stored) == account


def test_temporary_password_carries_the_redactable_prefix() -> None:
    # The prefix is what makes the value matchable by logging.py; without it the password
    # would need to be in configure_logging(secrets=[...]), which is impossible per request.
    generated = generate_temporary_password()

    assert generated.startswith(f"{TEMP_PASSWORD_PREFIX}_")
    assert generated != generate_temporary_password()
