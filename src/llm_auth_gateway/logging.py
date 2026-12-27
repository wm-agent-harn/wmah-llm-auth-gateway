from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from typing import override


AUTHORIZATION_VALUE_PATTERN = re.compile(
    r"(?i)(authorization\s*[:=]\s*bearer\s+)([A-Za-z0-9._~+/=-]+)"
)
BARE_BEARER_VALUE_PATTERN = re.compile(r"(?i)^(bearer\s+)([A-Za-z0-9._~+/=-]+)$")
GATEWAY_SECRET_PATTERN = re.compile(r"lag_sk_[A-Za-z0-9_-]+_[A-Za-z0-9_-]+")
# Console session ids and temporary passwords are minted per request, so they cannot be
# passed to configure_logging(secrets=[...]) the way the three static secrets are. They
# carry a structural prefix instead, exactly as lag_sk_ does, and are matched by shape.
CONSOLE_SESSION_PATTERN = re.compile(r"lag_cs_[A-Za-z0-9_-]+")
TEMP_PASSWORD_PATTERN = re.compile(r"lag_tp_[A-Za-z0-9_-]+")
COOKIE_HEADER_PATTERN = re.compile(r"(?i)((?:set-)?cookie\s*[:=]\s*)([^\r\n]+)")
# A quoted password may legitimately contain the delimiters that end an unquoted token
# (comma, space, brace), so the value branches are matched quote-first: consuming only up to
# the first delimiter would leave the tail of the secret in the log.
PASSWORD_FIELD_PATTERN = re.compile(
    r"(?i)(?P<prefix>[\"']?(?:password|current_password|new_password|temporary_password"
    r"|temp_password)[\"']?\s*[:=]\s*)"
    r"(?:"
    r"(?P<double>\"(?:[^\"\\]|\\.)*\")"
    r"|(?P<single>'(?:[^'\\]|\\.)*')"
    r"|(?P<unterminated>[\"'])[^\r\n]*"
    r"|(?P<bare>[^\"',}\s]+)"
    r")"
)


def _redact_password_field(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    if match.group("double") is not None:
        return f'{prefix}"[REDACTED]"'
    if match.group("single") is not None:
        return f"{prefix}'[REDACTED]'"
    if match.group("unterminated") is not None:
        # No closing quote on this line: nothing after the opening quote can be trusted to be
        # outside the value, so the rest of the line goes.
        return f"{prefix}{match.group('unterminated')}[REDACTED]"
    return f"{prefix}[REDACTED]"


def redact_gateway_secrets(value: str, *, secrets: Iterable[str] = ()) -> str:
    """Mask the gateway's own secrets: the ones given, and any value with a prefix it mints.

    Nothing here goes by the text around a value, as the rules redact_text adds do, so this is
    the part a model's answer can go through (#126).
    """
    redacted = value
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    redacted = GATEWAY_SECRET_PATTERN.sub("lag_sk_[REDACTED]", redacted)
    redacted = CONSOLE_SESSION_PATTERN.sub("lag_cs_[REDACTED]", redacted)
    return TEMP_PASSWORD_PATTERN.sub("lag_tp_[REDACTED]", redacted)


def redact_text(value: str, *, secrets: Iterable[str] = ()) -> str:
    """For log lines only: also masks values by the text around them.

    That is the rest of the line after `Cookie:` or `Set-Cookie:`, a password field's value (an
    unquoted one up to the next delimiter), and a bearer token after `Authorization:` or as the
    whole string. The same values written another way, such as a bearer token elsewhere in a
    line, are not masked. These rules match ordinary code and JSON as well, and can leave JSON
    unparseable.
    """
    # The gateway's own secrets go before COOKIE_HEADER_PATTERN so a redacted cookie line still
    # reads sensibly instead of collapsing the whole header value first.
    redacted = redact_gateway_secrets(value, secrets=secrets)
    redacted = COOKIE_HEADER_PATTERN.sub(r"\1[REDACTED]", redacted)
    redacted = PASSWORD_FIELD_PATTERN.sub(_redact_password_field, redacted)
    redacted = AUTHORIZATION_VALUE_PATTERN.sub(r"\1[REDACTED]", redacted)
    redacted = BARE_BEARER_VALUE_PATTERN.sub(r"\1[REDACTED]", redacted)
    return redacted


class RedactionFilter(logging.Filter):
    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets: tuple[str, ...] = tuple(secret for secret in secrets if secret)

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        def _redact_arg(arg: object) -> object:
            if isinstance(arg, str):
                return redact_text(arg, secrets=self._secrets)
            if isinstance(arg, Mapping):
                return {key: _redact_arg(value) for key, value in arg.items()}
            if isinstance(arg, tuple):
                return tuple(_redact_arg(value) for value in arg)
            if isinstance(arg, list):
                return [_redact_arg(value) for value in arg]
            return arg

        if isinstance(record.msg, str):
            record.msg = redact_text(record.msg, secrets=self._secrets)
        if record.args:
            if isinstance(record.args, Mapping):
                record.args = {key: _redact_arg(value) for key, value in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(_redact_arg(value) for value in record.args)
            elif isinstance(record.args, list):
                record.args = [_redact_arg(value) for value in record.args]
            else:
                record.args = _redact_arg(record.args)
        return True


def configure_logging(*, secrets: Iterable[str] = ()) -> None:
    for name in ("llm_auth_gateway", "llm_auth_gateway.audit"):
        logger = logging.getLogger(name)
        logger.filters = [
            existing_filter
            for existing_filter in logger.filters
            if not isinstance(existing_filter, RedactionFilter)
        ]
        logger.addFilter(RedactionFilter(secrets=secrets))
