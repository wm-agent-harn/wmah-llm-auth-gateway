from __future__ import annotations

import hashlib
import hmac
import re
import secrets as secure_random
from dataclasses import dataclass


SECRET_PREFIX = "lag_sk"
KID_BYTES = 12
SECRET_BYTES = 32
SECRET_PATTERN = re.compile(r"^lag_sk_(?P<kid>[A-Za-z0-9_-]{16})_(?P<secret>[A-Za-z0-9_-]{43})$")


@dataclass(frozen=True)
class SecretParts:
    kid: str
    raw_secret: str


def generate_gateway_secret() -> SecretParts:
    kid = secure_random.token_urlsafe(KID_BYTES)
    secret = secure_random.token_urlsafe(SECRET_BYTES)
    raw_secret = f"{SECRET_PREFIX}_{kid}_{secret}"
    return SecretParts(kid=kid, raw_secret=raw_secret)


def parse_gateway_secret(raw_secret: str) -> SecretParts | None:
    match = SECRET_PATTERN.fullmatch(raw_secret)
    if match is None:
        return None
    return SecretParts(kid=match.group("kid"), raw_secret=raw_secret)


def secret_hmac(pepper: str, raw_secret: str) -> str:
    return hmac.new(
        pepper.encode("utf-8"),
        raw_secret.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_secret_hmac(pepper: str, raw_secret: str, expected_digest: str) -> bool:
    actual_digest = secret_hmac(pepper, raw_secret)
    return hmac.compare_digest(actual_digest, expected_digest)
