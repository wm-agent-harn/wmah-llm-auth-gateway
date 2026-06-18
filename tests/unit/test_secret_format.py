from __future__ import annotations

from llm_auth_gateway.secrets import SECRET_PATTERN, generate_gateway_secret, parse_gateway_secret


def test_generated_secret_has_prefix_kid_and_random_parts() -> None:
    generated = [generate_gateway_secret() for _ in range(20)]

    assert len({item.kid for item in generated}) == len(generated)
    assert len({item.raw_secret for item in generated}) == len(generated)
    for item in generated:
        assert SECRET_PATTERN.fullmatch(item.raw_secret)
        parsed = parse_gateway_secret(item.raw_secret)
        assert parsed == item


def test_invalid_secret_formats_reject() -> None:
    assert parse_gateway_secret("") is None
    assert parse_gateway_secret("lag_sk_too_short") is None
    assert parse_gateway_secret("sk-provider-secret") is None
