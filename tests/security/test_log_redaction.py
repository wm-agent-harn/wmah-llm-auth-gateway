from __future__ import annotations

import logging
from collections import UserDict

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


def test_redaction_filter_preserves_mapping_args_and_redacts_nested_values() -> None:
    record = logging.LogRecord(
        name="llm_auth_gateway",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="payload=%(payload)s",
        args=(
            {
                "payload": {
                    "nested": "provider-secret-value",
                    "items": ["admin-secret-value"],
                }
            },
        ),
        exc_info=None,
    )

    allowed = RedactionFilter(secrets=["provider-secret-value", "admin-secret-value"]).filter(record)

    assert allowed is True
    assert isinstance(record.args, dict)
    assert record.args["payload"]["nested"] == "[REDACTED]"
    assert record.args["payload"]["items"] == ["[REDACTED]"]
    formatted = logging.Formatter("%(message)s").format(record)
    assert "provider-secret-value" not in formatted
    assert "admin-secret-value" not in formatted


def test_redaction_filter_supports_non_dict_mapping_args() -> None:
    record = logging.LogRecord(
        name="llm_auth_gateway",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="payload=%(payload)s",
        args=(
            UserDict(
                {
                    "payload": {
                        "nested": "provider-secret-value",
                        "items": ["admin-secret-value"],
                    }
                }
            ),
        ),
        exc_info=None,
    )

    allowed = RedactionFilter(secrets=["provider-secret-value", "admin-secret-value"]).filter(record)

    assert allowed is True
    assert isinstance(record.args, dict)
    assert record.args["payload"]["nested"] == "[REDACTED]"
    assert record.args["payload"]["items"] == ["[REDACTED]"]
    formatted = logging.Formatter("%(message)s").format(record)
    assert "provider-secret-value" not in formatted
    assert "admin-secret-value" not in formatted


def test_redaction_filter_redacts_authorization_header_inside_mapping() -> None:
    record = logging.LogRecord(
        name="llm_auth_gateway",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="headers=%(headers)s",
        args=(
            {
                "headers": {
                    "Authorization": "Bearer provider-token-not-in-secrets",
                }
            },
        ),
        exc_info=None,
    )

    allowed = RedactionFilter(secrets=[]).filter(record)

    assert allowed is True
    assert record.args["headers"]["Authorization"] == "Bearer [REDACTED]"
    formatted = logging.Formatter("%(message)s").format(record)
    assert "provider-token-not-in-secrets" not in formatted
