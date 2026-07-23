from __future__ import annotations

import inspect

from llm_auth_gateway import console_accounts


def test_passwords_are_never_stored_in_plaintext() -> None:
    # The stored mapping must carry the derived verifier and the salt, never the password.
    source = inspect.getsource(console_accounts.RedisConsoleAccountStore._mapping)

    assert "password_hash" in source
    assert "password_salt" in source
    assert '"password"' not in source


def test_verification_uses_a_constant_time_comparison() -> None:
    # A plain == on the digest leaks the match length. Mirrors the existing gateway-secret
    # verifier, which uses compare_digest for the same reason.
    source = inspect.getsource(console_accounts.check_password)

    assert "compare_digest" in source
    assert "==" not in source.split("return")[-1]


def test_absent_accounts_still_perform_a_derivation() -> None:
    # AC-14: skipping the hash for an unknown username makes the two cases separable by
    # latency even when the response bodies are identical.
    source = inspect.getsource(console_accounts.check_password)

    head = source.split("if account is None:", 1)
    assert len(head) == 2, "the absent-account branch disappeared"
    absent_branch = head[1].split("return False", 1)[0]
    assert "_derive(" in absent_branch


def test_maxmem_is_derived_from_the_cost_actually_being_replayed() -> None:
    # Taking maxmem from the module constant instead would make a cost rollback raise
    # ValueError on every affected login rather than failing cleanly.
    source = inspect.getsource(console_accounts._derive)

    assert "required_maxmem(n, r)" in source


def test_the_module_never_logs() -> None:
    # Nothing in the account store should reach the logging module: the values it handles
    # (passwords, salts, verifiers) are exactly what must not be emitted, and extra={} is
    # not redacted.
    source = inspect.getsource(console_accounts)

    assert "logger" not in source
    assert "logging" not in source
    assert "print(" not in source
