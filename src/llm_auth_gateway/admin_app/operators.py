"""The admin app's operator list: who may sign in, and how a password is checked (#64).

`LAG_ADMIN_OPERATORS` uses the credential format of wmah-ops-console and the vault admin
app, `user:scrypt$N$r$p$salt$hash` with salt and hash in unpadded base64url, entries
separated by `;` or newlines -- so one provisioning habit covers all three consoles. A
fixed vector produced by ops-console pins the compatibility in the tests.

Standard library only. Verification is blocking (scrypt); the HTTP layer runs it in a
worker thread under the app's hash slots.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, field

# What new credentials are issued with -- the same values ops-console and the vault admin
# app issue. A line carries its own parameters and is verified with those.
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_KEY_LEN = 32
SCRYPT_SALT_LEN = 16
# Verification derives dklen from the stored hash, so a truncated hash would verify against
# a shorter digest that is cheaper to brute-force. Refused at start instead.
MIN_HASH_LEN = SCRYPT_KEY_LEN
MIN_SALT_LEN = SCRYPT_SALT_LEN
# Issued by the credential tool, never chosen by a person: the lockout can be tripped by
# anyone who knows a name, so the password is what actually stands against guessing.
GENERATED_PASSWORD_BYTES = 24

# The name is recorded as the audit actor id and as the session's owner. fullmatch, so no
# separator or control character can reach either.
OPERATOR_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")

_CREDENTIAL_RE = re.compile(r"scrypt\$(\d+)\$(\d+)\$(\d+)\$([A-Za-z0-9_-]+)\$([A-Za-z0-9_-]+)")
_ENTRY_SEPARATOR_RE = re.compile(r"[;\n]")


class OperatorFormatError(ValueError):
    """An operator entry that cannot be used. The message never quotes the entry."""


@dataclass(frozen=True)
class Operator:
    user: str
    n: int
    r: int
    p: int
    salt: bytes = field(repr=False)
    hash: bytes = field(repr=False)
    credential: str = field(repr=False)

    @property
    def auth_epoch(self) -> str:
        """What a session records about the credential it was opened with.

        A digest of the whole entry, so replacing the password -- or the operator -- and
        restarting retires every session opened under the old one. Nothing about the hash
        is recoverable from it.
        """
        return hashlib.sha256(f"{self.user}:{self.credential}".encode()).hexdigest()


# Verified against when the name is not an operator, so an unknown name costs the same
# scrypt run as a wrong password.
_DUMMY = Operator(
    user="",
    n=SCRYPT_N,
    r=SCRYPT_R,
    p=SCRYPT_P,
    salt=bytes(SCRYPT_SALT_LEN),
    hash=bytes(SCRYPT_KEY_LEN),
    credential="",
)


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def scrypt_maxmem(n: int, r: int, p: int) -> int:
    """The memory OpenSSL's scrypt needs for these parameters (B + V buffers).

    hashlib.scrypt otherwise uses OpenSSL's 32 MiB default, under which a credential issued
    with a higher N cannot be verified at all.
    """
    return 128 * r * p + 128 * r * (n + 2)


def _scrypt(password: str, operator: Operator) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=operator.salt,
        n=operator.n,
        r=operator.r,
        p=operator.p,
        maxmem=scrypt_maxmem(operator.n, operator.r, operator.p),
        dklen=len(operator.hash),
    )


def generate_password() -> str:
    return secrets.token_urlsafe(GENERATED_PASSWORD_BYTES)


def format_operator(user: str, password: str) -> str:
    if not OPERATOR_NAME_RE.fullmatch(user):
        raise OperatorFormatError("an operator name must match [A-Za-z0-9._-]{1,64}")
    salt = secrets.token_bytes(SCRYPT_SALT_LEN)
    issued = Operator(
        user=user,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        salt=salt,
        hash=bytes(SCRYPT_KEY_LEN),
        credential="",
    )
    digest = _scrypt(password, issued)
    return (
        f"{user}:scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
        f"${b64url_encode(salt)}${b64url_encode(digest)}"
    )


def parse_operators(raw: str) -> tuple[Operator, ...]:
    """Parse the operator list. Any unusable entry raises -- never a quietly shorter list.

    Skipping a malformed line would lock exactly one operator out while everyone else still
    signs in, so nothing would look wrong. Errors name an entry by its 1-based position: the
    entry itself holds a password hash and is not repeated anywhere.
    """
    operators: list[Operator] = []
    entries = (entry.strip() for entry in _ENTRY_SEPARATOR_RE.split(raw))
    for position, entry in enumerate((entry for entry in entries if entry), start=1):
        user, separator, credential = entry.partition(":")
        if not separator or not user:
            raise OperatorFormatError(f"operator entry #{position} has no 'user:' prefix")
        if not OPERATOR_NAME_RE.fullmatch(user):
            raise OperatorFormatError(
                f"operator entry #{position} has a name outside [A-Za-z0-9._-]{{1,64}}"
            )
        match = _CREDENTIAL_RE.fullmatch(credential)
        if match is None:
            raise OperatorFormatError(f"operator entry #{position} has an unreadable credential")
        if any(operator.user == user for operator in operators):
            raise OperatorFormatError(
                f"operator entry #{position} repeats an earlier name -- one of the two "
                "passwords would silently never work"
            )
        try:
            salt = b64url_decode(match.group(4))
            digest = b64url_decode(match.group(5))
        except (binascii.Error, ValueError):
            raise OperatorFormatError(
                f"operator entry #{position} has an unreadable credential"
            ) from None
        if len(digest) < MIN_HASH_LEN:
            raise OperatorFormatError(
                f"operator entry #{position} has a hash shorter than {MIN_HASH_LEN} bytes"
            )
        if len(salt) < MIN_SALT_LEN:
            raise OperatorFormatError(
                f"operator entry #{position} has a salt shorter than {MIN_SALT_LEN} bytes"
            )
        operators.append(
            Operator(
                user=user,
                n=int(match.group(1)),
                r=int(match.group(2)),
                p=int(match.group(3)),
                salt=salt,
                hash=digest,
                credential=credential,
            )
        )
    if not operators:
        raise OperatorFormatError("the operator list holds no entries")
    return tuple(operators)


def probe_operators(operators: Sequence[Operator]) -> None:
    """Run each entry's scrypt parameters once, so an unusable credential fails at start.

    Parsing only proves the digits are digits. A parameter set this runtime cannot execute
    would otherwise pass start-up and fail on that operator's first sign-in.
    """
    for position, operator in enumerate(operators, start=1):
        try:
            _scrypt("startup-probe", operator)
        except (ValueError, OverflowError, MemoryError) as exc:
            raise OperatorFormatError(
                f"operator entry #{position} carries scrypt parameters this runtime cannot "
                f"execute ({type(exc).__name__}); re-issue it with the credential tool"
            ) from None


def find_operator(operators: Sequence[Operator], user: str) -> Operator | None:
    return next((operator for operator in operators if operator.user == user), None)


def verify_password(operator: Operator | None, password: str) -> bool:
    """Constant-shape verification. Blocking -- call it in a worker thread under a slot.

    An absent operator is checked against a dummy entry, so a name that is not an operator
    costs the same scrypt run as a wrong password.
    """
    target = operator if operator is not None else _DUMMY
    digest = _scrypt(password, target)
    return operator is not None and hmac.compare_digest(digest, target.hash)
