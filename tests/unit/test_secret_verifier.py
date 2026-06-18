from __future__ import annotations

import inspect

from llm_auth_gateway import secrets as secret_module
from llm_auth_gateway.secrets import generate_gateway_secret, secret_hmac, verify_secret_hmac


def test_secret_hmac_verifier_accepts_correct_and_rejects_wrong_secret() -> None:
    pepper = "pepper-for-secret-verifier"
    parts = generate_gateway_secret()
    digest = secret_hmac(pepper, parts.raw_secret)

    assert verify_secret_hmac(pepper, parts.raw_secret, digest)
    assert not verify_secret_hmac(pepper, f"{parts.raw_secret}x", digest)


def test_secret_verifier_uses_constant_time_compare_path() -> None:
    source = inspect.getsource(secret_module.verify_secret_hmac)
    assert "compare_digest" in source
