from __future__ import annotations

import logging

from llm_auth_gateway.logging import RedactionFilter, configure_logging, redact_text


def test_redaction_removes_known_secrets_authorization_and_gateway_secret_pattern() -> None:
    raw = (
        "Authorization: Bearer provider-secret-value "
        "gateway=lag_sk_abcdefghijklmnop_abcdefghijklmnopqrstuvwxyzABCDEFGHI "
        "admin=admin-secret-value"
    )

    redacted = redact_text(
        raw,
        secrets=["provider-secret-value", "admin-secret-value"],
    )

    assert "provider-secret-value" not in redacted
    assert "admin-secret-value" not in redacted
    assert "abcdefghijklmnopqrstuvwxyzABCDEFGHI" not in redacted
    assert "[REDACTED]" in redacted


def test_configure_logging_keeps_one_redaction_filter() -> None:
    configure_logging(secrets=["first-secret"])
    configure_logging(secrets=["second-secret"])

    for logger_name in ("llm_auth_gateway", "llm_auth_gateway.audit"):
        logger = logging.getLogger(logger_name)
        redaction_filters = [
            existing_filter
            for existing_filter in logger.filters
            if isinstance(existing_filter, RedactionFilter)
        ]
        assert len(redaction_filters) == 1
