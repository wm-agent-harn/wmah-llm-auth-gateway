from __future__ import annotations

import logging

from llm_auth_gateway.logging import RedactionFilter, redact_text


CONSOLE_SESSION_ID = "lag_cs_AbCd1234efGH5678ijKL9012mnOP3456qrST789"
TEMP_PASSWORD = "lag_tp_ZyXw9876vuTs5432rqPo"


def test_console_session_id_is_redacted_without_being_a_known_secret() -> None:
    # AC-26. The sid is minted per request, so it can never appear in
    # configure_logging(secrets=[...]); the structural prefix is what makes it matchable.
    redacted = redact_text(f"session established sid={CONSOLE_SESSION_ID} user=alice", secrets=[])

    assert CONSOLE_SESSION_ID not in redacted
    assert "lag_cs_[REDACTED]" in redacted
    assert "user=alice" in redacted


def test_temporary_password_is_redacted_without_being_a_known_secret() -> None:
    # AC-27. Bare occurrence: only the prefix rule can fire, so the marker is observable.
    redacted = redact_text(f"issued credential {TEMP_PASSWORD} to alice", secrets=[])

    assert TEMP_PASSWORD not in redacted
    assert "lag_tp_[REDACTED]" in redacted


def test_temporary_password_in_a_password_field_is_redacted_by_whichever_rule_wins() -> None:
    # AC-27, field form. Both the prefix rule and the password-field rule match here and the
    # field rule overwrites the prefix marker. Assert the security property (the value is
    # gone), not which marker survives — the marker is an implementation detail.
    redacted = redact_text(f"issued temporary_password={TEMP_PASSWORD}", secrets=[])

    assert TEMP_PASSWORD not in redacted
    assert "lag_tp_" not in redacted
    assert "[REDACTED]" in redacted


def test_cookie_headers_are_redacted_in_both_directions() -> None:
    for raw in (
        f"Set-Cookie: lag_console_session={CONSOLE_SESSION_ID}; HttpOnly; Secure; SameSite=Strict",
        f"Cookie: lag_console_session={CONSOLE_SESSION_ID}",
    ):
        redacted = redact_text(raw, secrets=[])

        assert CONSOLE_SESSION_ID not in redacted
        assert "[REDACTED]" in redacted


def test_password_fields_are_redacted_across_common_serializations() -> None:
    for raw in (
        '{"password": "hunter2"}',
        "{'current_password': 'hunter2'}",
        "new_password=hunter2",
        'temporary_password="hunter2"',
        "temp_password: hunter2",
    ):
        redacted = redact_text(raw, secrets=[])

        assert "hunter2" not in redacted, raw
        assert "[REDACTED]" in redacted, raw


def test_quoted_password_values_keep_no_tail_after_a_delimiter() -> None:
    # A quoted password may contain the very delimiters that terminate an unquoted token, so
    # matching the value up to the first comma/space leaves the rest of the secret in the log:
    # {"password": "first,second"} used to render as {"password": "[REDACTED],second"}.
    # Each `leaked_tail` is exactly the fragment the delimiter-terminated matcher left behind.
    for raw, leaked_tail in (
        ('{"password": "first,second"}', "second"),
        ('{"password": "abc def"}', "def"),
        ("{'current_password': 'alpha,beta gamma'}", "beta gamma"),
        ('temporary_password="pass word, with punctuation"', "word, with punctuation"),
        ('{"new_password": "a\\"b,c"}', "b,c"),
    ):
        redacted = redact_text(raw, secrets=[])

        assert leaked_tail not in redacted, raw
        assert "[REDACTED]" in redacted, raw


def test_password_redaction_preserves_the_surrounding_serialization() -> None:
    # Redacting the value must not eat the quotes or the closing brace, otherwise a JSON log
    # line stops parsing and the operator loses the whole record, not just the secret.
    assert redact_text('{"password": "first,second"}', secrets=[]) == '{"password": "[REDACTED]"}'
    assert (
        redact_text("{'current_password': 'alpha,beta'}", secrets=[])
        == "{'current_password': '[REDACTED]'}"
    )
    assert (
        redact_text("new_password=hunter2 next=ok", secrets=[])
        == "new_password=[REDACTED] next=ok"
    )


def test_unterminated_quoted_password_is_redacted_to_end_of_line() -> None:
    # A truncated log line has no closing quote, so nothing after the opening quote can be
    # proven to be outside the value. Dropping the rest of the line is the safe reading.
    redacted = redact_text('{"password": "hunter2 and whatever followed', secrets=[])

    assert "hunter2" not in redacted
    assert "[REDACTED]" in redacted


def test_existing_gateway_secret_and_bearer_redaction_still_applies() -> None:
    # The four new rules must not shadow the pre-existing ones.
    raw = (
        "Authorization: Bearer provider-token "
        "gateway=lag_sk_abcdefghijklmnop_abcdefghijklmnopqrstuvwxyzABCDEFGHI"
    )

    redacted = redact_text(raw, secrets=[])

    assert "provider-token" not in redacted
    assert "abcdefghijklmnopqrstuvwxyzABCDEFGHI" not in redacted
    assert "lag_sk_[REDACTED]" in redacted


def test_redaction_filter_scrubs_console_values_in_msg_and_args() -> None:
    record = logging.LogRecord(
        name="llm_auth_gateway",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=f"login ok sid={CONSOLE_SESSION_ID} payload=%(payload)s",
        args=({"payload": {"temporary_password": TEMP_PASSWORD}},),
        exc_info=None,
    )

    assert RedactionFilter(secrets=[]).filter(record) is True

    formatted = logging.Formatter("%(message)s").format(record)
    assert CONSOLE_SESSION_ID not in formatted
    assert TEMP_PASSWORD not in formatted


def test_extra_fields_are_not_redacted_which_is_why_console_code_must_not_use_them() -> None:
    """Characterisation test pinning a known limitation, not an endorsement.

    RedactionFilter only rewrites record.msg and record.args. Anything passed as
    extra={...} becomes a LogRecord attribute and survives untouched — RedisUsageStore.append
    already logs that way. Console code must therefore never place a session id, a password,
    or a raw secret in extra=. If this test ever starts failing because extra= became
    redacted, that is an improvement: delete the test, keep the prohibition documented.
    """
    record = logging.LogRecord(
        name="llm_auth_gateway",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="console_event",
        args=None,
        exc_info=None,
    )
    setattr(record, "lag_session_id", CONSOLE_SESSION_ID)

    assert RedactionFilter(secrets=[]).filter(record) is True
    assert getattr(record, "lag_session_id") == CONSOLE_SESSION_ID
