"""A gateway with an Anthropic provider and a model there, beside the suite's OpenAI-compatible
one (#128). The provider is the rule-checking fake of tests/claude_fake.py behind real HTTP."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from llm_auth_gateway.config import ProviderSettings
from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE
from tests.claude_fake import FakeClaude
from tests.conftest import (
    SECOND_PROVIDER_NAME,
    SENTINEL_SECOND_PROVIDER_KEY,
    admin_headers,
    gateway_headers,
    issue_gateway_secret,
    usage_events,
)

CLAUDE_MODEL = "demo-claude"
CLAUDE_PROVIDER_MODEL = "demo-claude-upstream"
DEFINITION = {
    "name": CLAUDE_MODEL,
    "provider": SECOND_PROVIDER_NAME,
    "provider_model": CLAUDE_PROVIDER_MODEL,
}


@dataclass(frozen=True)
class ClaudeGateway:
    client: TestClient
    claude: FakeClaude
    secret: str

    def post(self, body: dict[str, Any], route: str = CHAT_COMPLETIONS_ROUTE) -> Response:
        # Encoded here, in ASCII: httpx cannot send half a surrogate pair, but JSON can spell it.
        return self.client.post(
            route,
            headers=gateway_headers(self.secret) | {"content-type": "application/json"},
            content=json.dumps({"model": CLAUDE_MODEL} | body),
        )

    def edit_model(self, **fields: Any) -> None:
        response = self.client.post(
            "/admin/models/edit",
            headers=admin_headers(),
            json=DEFINITION | fields | {"revision": 1},
        )
        assert response.status_code == 200, response.text

    def recorded(self, response: Response) -> dict[str, Any]:
        """The outcome event of the request that `response` answers."""
        attempt, outcome = [
            event
            for event in usage_events(self.client)
            if event["correlation_id"] == response.headers["x-request-id"]
        ]
        assert (attempt["event_type"], outcome["event_type"]) == ("attempt", "outcome")
        return outcome


@pytest.fixture
def claude_server() -> Iterator[tuple[FakeClaude, str]]:
    """The fake and the URL it is at."""
    claude = FakeClaude()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers["content-length"]))
            sent = {name.lower(): value for name, value in self.headers.items()}
            status, headers, body = claude.respond(self.path, sent, raw)
            time.sleep(claude.delay_seconds)
            if claude.hangs_up:
                self.close_connection = True
                return
            self.send_response(status)
            for name, value in [*headers, ("content-length", str(len(body)))]:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    yield claude, f"http://{host}:{port}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


@pytest.fixture
def connect_claude(make_client, capture_upstream, claude_server) -> Callable[..., ClaudeGateway]:
    """A gateway with the settings given."""
    claude, claude_url = claude_server

    def connect(**settings: Any) -> ClaudeGateway:
        client, _settings = make_client(
            provider_base_url=capture_upstream.base_url,
            more_providers={
                SECOND_PROVIDER_NAME: ProviderSettings(
                    kind="anthropic", base_url=claude_url, api_key=SENTINEL_SECOND_PROVIDER_KEY
                )
            },
            **settings,
        )
        added = client.post("/admin/models", headers=admin_headers(), json=DEFINITION)
        assert added.status_code == 201, added.text
        return ClaudeGateway(client, claude, issue_gateway_secret(client)["secret"])

    return connect


@pytest.fixture
def claude_gateway(connect_claude) -> ClaudeGateway:
    return connect_claude()
