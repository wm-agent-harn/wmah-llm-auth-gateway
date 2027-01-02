from __future__ import annotations

import inspect
from pathlib import Path

from llm_auth_gateway.routers import console


REPO_ROOT = Path(__file__).resolve().parents[2]


def _login_source() -> str:
    return inspect.getsource(console.login)


def test_lockout_is_checked_before_any_hashing() -> None:
    """The normative order, pinned structurally.

    A refactor that moves the lock check below the hash silently converts the endpoint into
    an unbounded scrypt amplifier for locked usernames, and no functional test would notice
    because the response is unchanged.
    """
    source = _login_source()

    lock_check = source.index("is_locked")
    hash_call = source.index("_check_under_slot")

    assert lock_check < hash_call, "is_locked must be evaluated before any hashing"


def test_a_locked_request_registers_nothing_and_takes_no_slot() -> None:
    source = _login_source()

    locked_branch = source.split("if await lockout.is_locked", 1)[1].split("account =", 1)[0]

    assert "register_failure" not in locked_branch
    assert "try_acquire" not in locked_branch
    assert "_check_under_slot" not in locked_branch


def test_every_login_failure_answers_with_the_same_payload() -> None:
    # One shared constant rather than several literals: the indistinguishability property
    # cannot survive being restated in three places.
    source = inspect.getsource(console)
    login_source = _login_source()

    assert source.count("_INVALID_CREDENTIALS = ") == 1
    # Every failure exit in login() goes through the shared helper...
    assert login_source.count("raise _invalid_credentials()") >= 2
    # ...and none of them hand-builds an error body.
    assert '{"error"' not in login_source, (
        "login must raise the shared helper, not construct its own error payload"
    )


def test_failures_are_registered_for_unknown_usernames_too() -> None:
    source = _login_source()

    failure_branch = source.split("if not verified or account is None:", 1)[1]

    assert "register_failure" in failure_branch


def test_the_session_cookie_has_no_insecure_downgrade_switch() -> None:
    # A `secure=False` knob is the classic footgun: it gets flipped to make a test pass and
    # then ships. The test harness uses an https base URL instead.
    source = inspect.getsource(console)

    assert "secure=True" in source
    assert "console_cookie_secure" not in source
    assert "secure=False" not in source


def test_the_client_address_comes_from_the_connection_not_a_header() -> None:
    """There is no reverse proxy in front of uvicorn, so any forwarded header is
    attacker-controlled; trusting one would let a single client mint unlimited lockout
    buckets. Asserted on executable lines only — the modules discuss the header in prose
    precisely to stop someone from "adding proxy support" later without reading why."""
    login_source = _login_source()

    assert "request.client.host" in login_source

    code_lines = [
        stripped
        for line in login_source.splitlines()
        if (stripped := line.split("#", 1)[0].strip())
    ]
    header_reads = [line for line in code_lines if "headers" in line]
    assert header_reads == [], f"login reads request headers: {header_reads}"


def test_readme_records_the_console_trade_offs() -> None:
    # AC-15 plus the two residuals the reviewers required be documented rather than hidden.
    document = (REPO_ROOT / "docs" / "security-boundary.md").read_text(encoding="utf-8")

    assert "CSRF" in document
    assert "SameSite=Strict" in document
    assert "console_busy" in document
    # The per-IP residual, with its measured cause (#66): the front host's SNAT, not the ssh
    # tunnel this used to pin -- that cause was wrong, and pinning it kept the error in place.
    # The trade-off table's own row: other sections link to it by the same words.
    per_ip = next(
        line
        for line in document.splitlines()
        if line.startswith("| **per-IP 락아웃 미성립** |")
    )
    assert "SNAT" in per_ip
