from __future__ import annotations

import json
import os
import threading
import time
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis import Redis

from llm_auth_gateway.app import create_app
from llm_auth_gateway.config import ProviderSettings, Settings
from llm_auth_gateway.model_table import ModelEntry
from llm_auth_gateway.openai_errors import ERROR_MESSAGES
from llm_auth_gateway.vault import SecretRecord, SecretStatus


SENTINEL_PROVIDER_KEY = "provider-secret-sentinel-value"
# The name of the provider that `provider_base_url` and `provider_api_key` below describe.
PROVIDER_NAME = "alpha"
# For a test that connects a second one through `more_providers`.
SECOND_PROVIDER_NAME = "beta"
SENTINEL_SECOND_PROVIDER_KEY = "second-provider-sentinel-value"
# Every name the suite calls a provider with. `make_client` puts them in the model table, at
# PROVIDER_NAME and under the same name there; without an entry a request is refused.
SUITE_MODELS = (
    "local-model",
    "local-model-success",
    "local-model-error",
    "local-model-auth-error",
    "observability-model",
    "m",
    *(f"model-{number}" for number in range(5)),
)
SENTINEL_ADMIN_TOKEN = "admin-token-sentinel-value"
SENTINEL_PEPPER = "pepper-sentinel-value-for-hmac"
# The base_url every TestClient below is built with. The console's Origin check compares
# this exactly, so a test that means to be refused overrides the header rather than
# omitting the setting -- a missing setting would not build the app at all.
SENTINEL_CONSOLE_ORIGIN = "https://testserver"
# Never connected to: an app built only for its routes is never started.
UNUSED_REDIS_URL = "redis://127.0.0.1:1/0"
# The other two settings such an app needs only to build: a key prefix nothing is stored
# under, and a provider nothing calls.
UNUSED_REDIS_KEY_PREFIX = "lagtest"
UNUSED_PROVIDER_BASE_URL = "https://provider.example.com/v1"
# The admin app's (#64) counterparts, for the unit and integration tiers alike: a database
# nothing connects to unless a test asks for the audit database -- a read refused before it
# opens a connection, or an app built only for its routes -- and the port the app is built for.
UNUSED_DSN = "postgresql://wm_user:unused@127.0.0.1:1/wm_db"
ADMIN_PORT = 18006

# A key record judged against a fixed clock: the remaining-days rule's tests and the console's
# projection judge the same records against the same instant. Any whole number of days works
# for the boundary cases; the day count is not the point.
KEY_NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
KEY_N_DAYS = 7
KEY_LIFETIME = timedelta(days=30)


def key_record(
    expires_in: timedelta,
    *,
    revoked: bool = False,
    superseded: bool = False,
) -> SecretRecord:
    """A key expiring `expires_in` after KEY_NOW, revoked or superseded at KEY_NOW if asked."""
    expires_at = KEY_NOW + expires_in
    stamp = KEY_NOW.isoformat()
    return SecretRecord(
        kid="kid0000000000001",
        owner="alice",
        team="wm-team",
        project_key="",
        label=None,
        secret_hash="0" * 64,
        status=SecretStatus.SUPERSEDED if superseded else SecretStatus.ACTIVE,
        created_at=(expires_at - KEY_LIFETIME).isoformat(),
        expires_at=expires_at.isoformat(),
        revoked_at=stamp if revoked else None,
        superseded_at=stamp if superseded else None,
        superseded_by_kid="kid0000000000002" if superseded else None,
        supersedes_kid=None,
    )


@dataclass
class CapturedRequest:
    path: str
    headers: dict[str, str]
    body: dict[str, Any]
    raw_body: str


@dataclass
class CaptureState:
    status_code: int = 200
    response_body: dict[str, Any] = field(
        default_factory=lambda: {
            "id": "chatcmpl-local-capture",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
    )
    delay_seconds: float = 0
    # Extra response headers, sent in order; a name given twice is sent twice.
    response_headers: list[tuple[str, str]] = field(default_factory=list)
    requests: list[CapturedRequest] = field(default_factory=list)

    @property
    def request_count(self) -> int:
        return len(self.requests)

    @property
    def last_request(self) -> CapturedRequest:
        return self.requests[-1]


class CaptureUpstream:
    def __init__(self) -> None:
        self.state = CaptureState()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        host, port = self._server.server_address
        self.base_url = f"http://{host}:{port}"

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                raw_body_bytes = self.rfile.read(length)
                raw_body = raw_body_bytes.decode("utf-8")
                try:
                    parsed_body = json.loads(raw_body)
                except json.JSONDecodeError:
                    parsed_body = {}

                state.requests.append(
                    CapturedRequest(
                        path=self.path,
                        headers={key.lower(): value for key, value in self.headers.items()},
                        body=parsed_body,
                        raw_body=raw_body,
                    )
                )

                if state.delay_seconds:
                    time.sleep(state.delay_seconds)

                payload = json.dumps(state.response_body).encode("utf-8")
                self.send_response(state.status_code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(payload)))
                for name, value in state.response_headers:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args: object) -> None:
                return

        return Handler

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)




# A Redis named by either is used as it is: the gateway's own LAG_REDIS_URL among them, so it
# may be one others share. Tests on it touch only keys under their own prefix.
EXTERNAL_REDIS_URL_ENVS = ("LAG_TEST_REDIS_URL", "LAG_REDIS_URL")


# "1" turns the skip of a run that cannot start its own Redis into a failure (#112).
REQUIRE_REDIS_ENV = "LAG_TEST_REQUIRE_REDIS"


def external_redis_url() -> str | None:
    for name in EXTERNAL_REDIS_URL_ENVS:
        if url := os.environ.get(name):
            return url
    return None


@pytest.fixture(scope="session")
def redis_url(request: pytest.FixtureRequest) -> str:
    # The container is started only when no external Redis is named.
    return external_redis_url() or request.getfixturevalue("redis_container_url")


@pytest.fixture(scope="session")
def redis_container_url() -> str:
    """A Redis this run started itself, whatever the environment names. redis_url is this one
    unless LAG_TEST_REDIS_URL or LAG_REDIS_URL names another; a test that changes the whole
    server rather than its own keys (tests/integration/test_console_no_store.py) takes this."""
    container = None
    try:
        from testcontainers.core.container import DockerContainer

        container = DockerContainer("redis:7-alpine").with_exposed_ports(6379)
        container.start()
        url = f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"
        _wait_for_redis(url)
        yield url
    except Exception as exc:
        reason = f"no Redis container could be started: {exc}"
        if os.environ.get(REQUIRE_REDIS_ENV) == "1":
            # Every test that wanted Redis reports this, so the reason alone, no traceback.
            pytest.fail(f"{REQUIRE_REDIS_ENV}=1 but {reason}", pytrace=False)
        pytest.skip(f"AC-6 BLOCKED: {reason}")
    finally:
        if container is not None:
            try:
                container.stop()
            except Exception as exc:
                warnings.warn(
                    f"Redis test container cleanup failed: {exc}",
                    RuntimeWarning,
                    stacklevel=2,
                )


def _wait_for_redis(url: str) -> None:
    deadline = time.time() + 30
    last_error: Exception | None = None
    while time.time() < deadline:
        client = Redis.from_url(url, decode_responses=True)
        try:
            client.ping()
            return
        except Exception as exc:
            last_error = exc
            time.sleep(0.2)
        finally:
            client.close()
    raise RuntimeError(f"Redis did not become ready: {last_error}")


@pytest.fixture
def redis_key_prefix(redis_url: str) -> str:
    prefix = f"lagtest_{uuid4().hex}"
    yield prefix
    _delete_prefixed_keys(redis_url, prefix)


def _delete_prefixed_keys(redis_url: str, prefix: str) -> None:
    client = Redis.from_url(redis_url, decode_responses=True)
    try:
        keys = list(client.scan_iter(f"{prefix}:*"))
        if keys:
            client.delete(*keys)
    finally:
        client.close()


@pytest.fixture
def capture_upstream() -> CaptureUpstream:
    upstream = CaptureUpstream()
    try:
        yield upstream
    finally:
        upstream.close()


@pytest.fixture
def second_upstream() -> CaptureUpstream:
    upstream = CaptureUpstream()
    try:
        yield upstream
    finally:
        upstream.close()


def _write_models(redis_url: str, prefix: str, names: Iterable[str]) -> None:
    """Straight into the table, past the operations: those would add an event for each model to
    tests that count events."""
    entries = {
        name: ModelEntry(
            name=name, provider=PROVIDER_NAME, provider_model=name, offered=True, revision=1
        ).model_dump_json()
        for name in names
    }
    if not entries:
        return
    client = Redis.from_url(redis_url, decode_responses=True)
    try:
        client.hset(f"{prefix}:models", mapping=entries)
    finally:
        client.close()


def make_settings(
    *,
    redis_url: str,
    redis_key_prefix: str,
    provider_base_url: str,
    provider_api_key: str = SENTINEL_PROVIDER_KEY,
    more_providers: Mapping[str, ProviderSettings] | None = None,
    upstream_timeout_seconds: float = 2.0,
    **console_overrides: Any,
) -> Settings:
    # console_overrides lets a test shorten the session TTL or the lockout window instead of
    # sleeping for the production defaults, and raise the lockout threshold above a sample
    # count so the locked fast path cannot corrupt a timing measurement.
    return Settings(
        providers={
            PROVIDER_NAME: ProviderSettings(
                base_url=provider_base_url, api_key=provider_api_key
            ),
            **(more_providers or {}),
        },
        redis_url=redis_url,
        secret_pepper=SENTINEL_PEPPER,
        admin_token=SENTINEL_ADMIN_TOKEN,
        upstream_timeout_seconds=upstream_timeout_seconds,
        redis_key_prefix=redis_key_prefix,
        **{"console_allowed_origins": SENTINEL_CONSOLE_ORIGIN, **console_overrides},
    )


@pytest.fixture
def make_client(redis_url: str, redis_key_prefix: str):
    clients: list[TestClient] = []

    def factory(
        *,
        provider_base_url: str,
        provider_api_key: str = SENTINEL_PROVIDER_KEY,
        more_providers: Mapping[str, ProviderSettings] | None = None,
        suite_models: Iterable[str] = SUITE_MODELS,
        upstream_timeout_seconds: float = 2.0,
        **console_overrides: Any,
    ) -> tuple[TestClient, Settings]:
        _delete_prefixed_keys(redis_url, redis_key_prefix)
        settings = make_settings(
            redis_url=redis_url,
            redis_key_prefix=redis_key_prefix,
            provider_base_url=provider_base_url,
            provider_api_key=provider_api_key,
            more_providers=more_providers,
            upstream_timeout_seconds=upstream_timeout_seconds,
            **console_overrides,
        )
        # https base URL, not http: the session cookie is set with secure=True and there is
        # deliberately no downgrade flag to turn that off for tests.
        client = TestClient(
            create_app(settings),
            base_url="https://testserver",
            # Browsers send Origin on every unsafe-method request; httpx does not, so the
            # default here is what makes the client behave like the one the console runs in.
            # A test that means to arrive without one removes it from the client for the
            # duration of the call -- see `without_origin` in
            # tests/integration/test_console_origin.py. Passing headers={"Origin": None}
            # does not work: httpx raises on a None header value rather than dropping it.
            headers={"Origin": SENTINEL_CONSOLE_ORIGIN},
        )
        client.__enter__()
        clients.append(client)
        _write_models(redis_url, redis_key_prefix, suite_models)
        return client, settings

    yield factory

    for client in reversed(clients):
        client.__exit__(None, None, None)
    _delete_prefixed_keys(redis_url, redis_key_prefix)


@pytest.fixture
def app_client(make_client, capture_upstream):
    client, settings = make_client(provider_base_url=capture_upstream.base_url)
    return client, capture_upstream, settings


@pytest.fixture
def two_provider_client(make_client, capture_upstream, second_upstream) -> TestClient:
    """PROVIDER_NAME answers from `capture_upstream` and SECOND_PROVIDER_NAME from
    `second_upstream`. The suite's models are all at the first."""
    client, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        more_providers={
            SECOND_PROVIDER_NAME: ProviderSettings(
                base_url=second_upstream.base_url, api_key=SENTINEL_SECOND_PROVIDER_KEY
            )
        },
    )
    return client


def admin_headers(token: str = SENTINEL_ADMIN_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def gateway_headers(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


def v1_error(error_type: str, correlation_id: str) -> dict[str, Any]:
    """The `error` object of a /v1/* refusal of `error_type` (#106)."""
    return {
        "message": ERROR_MESSAGES[error_type],
        "type": error_type,
        "param": None,
        "code": error_type,
        "correlation_id": correlation_id,
    }


def chat_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": "local-model",
        "messages": [{"role": "user", "content": "hello"}],
    }
    payload.update(overrides)
    return payload


def issue_gateway_secret(
    client: TestClient,
    *,
    owner: str = "alice",
    team: str = "team-a",
    project: str | None = None,
    label: str | None = "test",
) -> dict[str, Any]:
    payload: dict[str, Any] = {"owner": owner, "team": team, "label": label}
    if project is not None:
        payload["project"] = project

    response = client.post(
        "/admin/secrets",
        headers=admin_headers(),
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


def usage_events(
    client: TestClient,
    *,
    limit: int = 100,
    event_kind: str | None = None,
    action: str | None = None,
    kid: str | None = None,
    owner: str | None = None,
    team: str | None = None,
    project: str | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"limit": limit}
    for key, value in {
        "event_kind": event_kind,
        "action": action,
        "kid": kid,
        "owner": owner,
        "team": team,
        "project": project,
    }.items():
        if value is not None:
            params[key] = value

    response = client.get("/admin/usage", headers=admin_headers(), params=params)
    assert response.status_code == 200, response.text
    return response.json()["events"]
