from __future__ import annotations

import hmac
from dataclasses import dataclass

from starlette.datastructures import Headers

from llm_auth_gateway.config import Settings
from llm_auth_gateway.secrets import parse_gateway_secret, verify_secret_hmac
from llm_auth_gateway.vault import RedisVault, SecretRecord, SecretStatus


AUTH_FAILURE_MESSAGE = "invalid bearer token"


@dataclass(frozen=True)
class AuthenticatedSubject:
    kid: str
    owner: str
    team: str
    project: str | None

    @property
    def subject_id(self) -> str:
        return self.owner

    @property
    def subject_type(self) -> str:
        return self.team

    @classmethod
    def from_record(cls, record: SecretRecord) -> "AuthenticatedSubject":
        return cls(
            kid=record.kid,
            owner=record.owner,
            team=record.team,
            project=record.project,
        )


class GatewayAuthFailure(Exception):
    def __init__(
        self,
        category: str,
        status_code: int = 401,
        *,
        record: SecretRecord | None = None,
    ) -> None:
        self.category = category
        self.status_code = status_code
        self.record = record
        self.kid = record.kid if record is not None else None
        self.owner = record.owner if record is not None else None
        self.team = record.team if record is not None else None
        self.project = record.project if record is not None else None
        super().__init__(AUTH_FAILURE_MESSAGE)


class AdminAuthFailure(Exception):
    def __init__(self) -> None:
        super().__init__(AUTH_FAILURE_MESSAGE)


def extract_bearer_token(headers: Headers) -> str | None:
    value = headers.get("authorization")
    if value is None:
        return None
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token


def extract_unverified_kid(headers: Headers) -> str | None:
    token = extract_bearer_token(headers)
    if token is None:
        return None
    parts = parse_gateway_secret(token)
    return parts.kid if parts else None


async def authenticate_gateway_secret(
    *,
    headers: Headers,
    vault: RedisVault,
    settings: Settings,
) -> AuthenticatedSubject:
    token = extract_bearer_token(headers)
    if token is None:
        raise GatewayAuthFailure("missing_bearer")
    parts = parse_gateway_secret(token)
    if parts is None:
        raise GatewayAuthFailure("invalid_format")

    record = await vault.get_secret_record(parts.kid)
    if record is None:
        raise GatewayAuthFailure("unknown_kid")

    status = record.effective_status()
    if status == SecretStatus.REVOKED:
        raise GatewayAuthFailure("revoked_secret", record=record)
    if status == SecretStatus.SUPERSEDED:
        raise GatewayAuthFailure("superseded_secret", record=record)
    if status == SecretStatus.EXPIRED:
        raise GatewayAuthFailure("expired_secret", record=record)
    if not verify_secret_hmac(settings.secret_pepper, parts.raw_secret, record.secret_hash):
        raise GatewayAuthFailure("invalid_secret", record=record)
    return AuthenticatedSubject.from_record(record)


def verify_admin_bearer(*, headers: Headers, settings: Settings) -> None:
    token = extract_bearer_token(headers)
    if token is None or not hmac.compare_digest(token, settings.admin_token):
        raise AdminAuthFailure()
