"""The admin app's operator list: format compatibility, refusals, and the credential tool (#64)."""

from __future__ import annotations

import io
import statistics
import time
from contextlib import redirect_stderr, redirect_stdout

import pytest

from llm_auth_gateway.admin_app import credential
from llm_auth_gateway.admin_app.operators import (
    SCRYPT_N,
    OperatorFormatError,
    b64url_decode,
    find_operator,
    format_operator,
    parse_operators,
    probe_operators,
    verify_password,
)

# Produced by wmah-ops-console's scripts/console-credential.mjs from a test-only password;
# the same vector the vault admin app pins (wmah-key-vault tests/unit/test_admin_auth.py).
OPS_CONSOLE_LINE = (
    "vector.op:scrypt$16384$8$1$NqqFAyT7E0ACknk5iJ8QCg$FmBStgL0qQRdoHmf13faNNWePHhIZM2CElEJmyL3v8Q"
)
OPS_CONSOLE_PASSWORD = "cross-impl vector password, test only"


def test_a_credential_issued_by_ops_console_verifies_here() -> None:
    operators = parse_operators(OPS_CONSOLE_LINE)
    operator = find_operator(operators, "vector.op")

    assert operator is not None
    assert (operator.n, operator.r, operator.p) == (16384, 8, 1)
    assert verify_password(operator, OPS_CONSOLE_PASSWORD) is True
    assert verify_password(operator, OPS_CONSOLE_PASSWORD + " ") is False


def test_a_credential_issued_here_has_the_shared_shape_and_verifies() -> None:
    line = format_operator("alice", "a long enough test password")
    user, _, credential_part = line.partition(":")
    parts = credential_part.split("$")

    assert user == "alice"
    assert parts[:4] == ["scrypt", str(SCRYPT_N), "8", "1"]
    assert len(b64url_decode(parts[4])) == 16
    assert len(b64url_decode(parts[5])) == 32
    (operator,) = parse_operators(line)
    assert verify_password(operator, "a long enough test password") is True


def test_a_name_that_is_not_an_operator_never_verifies() -> None:
    operators = parse_operators(OPS_CONSOLE_LINE)

    assert find_operator(operators, "nobody") is None
    assert verify_password(None, OPS_CONSOLE_PASSWORD) is False


def test_a_name_that_is_not_an_operator_costs_a_full_scrypt_run() -> None:
    """The dummy entry is what keeps the two refusals the same length. Without it an unknown
    name returns at once -- about forty milliseconds sooner than a wrong password."""
    (operator,) = parse_operators(OPS_CONSOLE_LINE)

    def median_seconds(target) -> float:
        samples = []
        for _ in range(5):
            started = time.perf_counter()
            verify_password(target, "not-the-password")
            samples.append(time.perf_counter() - started)
        return statistics.median(samples)

    assert median_seconds(None) >= 0.3 * median_seconds(operator)


def test_several_entries_separated_by_semicolons_or_newlines() -> None:
    raw = f"{format_operator('a', 'pw-one-long-enough')};\n{format_operator('b', 'pw-two')}\n"

    assert [operator.user for operator in parse_operators(raw)] == ["a", "b"]


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "holds no entries"),
        (" ; \n ", "holds no entries"),
        ("scrypt$16384$8$1$AAAA$BBBB", "no 'user:' prefix"),
        ("bad|name" + OPS_CONSOLE_LINE.removeprefix("vector.op"), "name outside"),
        ("a b" + OPS_CONSOLE_LINE.removeprefix("vector.op"), "name outside"),
        ("x" * 65 + OPS_CONSOLE_LINE.removeprefix("vector.op"), "name outside"),
        ("alice:bcrypt$xyz", "unreadable credential"),
        (f"{OPS_CONSOLE_LINE};{OPS_CONSOLE_LINE}", "repeats an earlier name"),
        ("alice:scrypt$16384$8$1$NqqFAyT7E0ACknk5iJ8QCg$FmBStgL0", "hash shorter"),
        ("alice:scrypt$16384$8$1$NqqF$FmBStgL0qQRdoHmf13faNNWePHhIZM2CElEJmyL3v8Q", "salt shorter"),
    ],
)
def test_an_unusable_entry_refuses_the_whole_list_without_quoting_it(raw: str, reason: str) -> None:
    with pytest.raises(OperatorFormatError) as caught:
        parse_operators(raw)

    assert reason in str(caught.value)
    for fragment in ("NqqFAyT7", "FmBStgL0", "bcrypt"):
        assert fragment not in str(caught.value)


def test_parameters_this_runtime_cannot_run_are_refused_at_the_probe() -> None:
    # N must be a power of two greater than one; parsing accepts any digits.
    (operator,) = parse_operators(OPS_CONSOLE_LINE.replace("$16384$", "$3$"))

    with pytest.raises(OperatorFormatError, match="entry #1 carries scrypt parameters"):
        probe_operators([operator])


def test_the_session_epoch_follows_the_entry() -> None:
    (first,) = parse_operators(format_operator("alice", "first-password-long"))
    (second,) = parse_operators(format_operator("alice", "second-password-long"))
    (again,) = parse_operators(f"alice:{first.credential}")

    assert first.auth_epoch != second.auth_epoch
    assert first.auth_epoch == again.auth_epoch
    assert first.credential not in first.auth_epoch


def _run_tool(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = credential.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_the_credential_tool_prints_an_entry_that_verifies_with_the_password_it_generated() -> None:
    code, out, err = _run_tool("alice")

    assert code == 0
    (operator,) = parse_operators(out)
    password = err.strip().rsplit(": ", 1)[1]
    assert len(password) >= 32
    assert password not in out
    assert verify_password(operator, password) is True


def test_the_credential_tool_refuses_a_name_outside_the_pattern() -> None:
    code, out, _err = _run_tool("bad|name")

    assert code == 2
    assert out == ""
