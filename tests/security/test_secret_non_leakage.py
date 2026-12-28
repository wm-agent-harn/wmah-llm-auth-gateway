from __future__ import annotations

import json
import logging
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from tests.conftest import (
    PROVIDER_NAME,
    SECOND_PROVIDER_NAME,
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PROVIDER_KEY,
    SENTINEL_SECOND_PROVIDER_KEY,
    UNUSED_REDIS_URL,
    admin_headers,
    chat_payload,
    gateway_headers,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _issue_secret(
    client: TestClient,
    *,
    owner: str = "alice",
    team: str = "ml-platform",
    project: str | None = "project-alpha",
    label: str = "test",
) -> dict[str, object]:
    payload: dict[str, str] = {"owner": owner, "team": team, "label": label}
    if project is not None:
        payload["project"] = project
    response = client.post("/admin/secrets", headers=admin_headers(), json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_provider_admin_and_gateway_secrets_absent_from_proxy_responses_logs_and_admin_audit_output(
    app_client,
    caplog,
) -> None:
    caplog.set_level(logging.INFO, logger="llm_auth_gateway")
    client, _upstream, _settings = app_client
    issued = _issue_secret(client)

    success = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )
    assert success.status_code == 200, success.text

    listed = client.get("/admin/secrets", headers=admin_headers())
    assert listed.status_code == 200, listed.text

    revoked = client.post(f"/admin/secrets/{issued['kid']}/revoke", headers=admin_headers())
    assert revoked.status_code == 200, revoked.text

    failure = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )
    assert failure.status_code == 401, failure.text

    usage = client.get("/admin/usage", headers=admin_headers())
    assert usage.status_code == 200, usage.text

    combined = "\n".join([listed.text, revoked.text, usage.text, success.text, failure.text, caplog.text])
    assert SENTINEL_PROVIDER_KEY not in combined
    assert SENTINEL_ADMIN_TOKEN not in combined
    assert issued["secret"] not in combined
    assert "secret_hash" not in combined
    assert "secret_verifier" not in combined


def test_provider_response_is_sanitized_when_upstream_echoes_sentinel_secrets(app_client) -> None:
    client, upstream, _settings = app_client
    issued = _issue_secret(client)
    upstream.state.response_body = {
        "message": f"{SENTINEL_PROVIDER_KEY} {SENTINEL_ADMIN_TOKEN} {issued['secret']}"
    }

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )

    assert response.status_code == 200, response.text
    assert SENTINEL_PROVIDER_KEY not in response.text
    assert SENTINEL_ADMIN_TOKEN not in response.text
    assert issued["secret"] not in response.text
    assert "[REDACTED]" in response.text


@pytest.mark.parametrize("route", ["/v1/chat/completions", "/v1/responses"])
def test_an_answer_shaped_like_a_credential_reaches_the_caller_as_the_model_wrote_it(
    app_client, route: str
) -> None:
    client, upstream, _settings = app_client
    issued = _issue_secret(client)
    code = "def login(user: str, password: str) -> bool:"
    arguments = '{"password": null, "header": "Cookie: a=1"}'
    upstream.state.response_body = {
        "choices": [
            {
                "message": {
                    "content": code,
                    "tool_calls": [{"function": {"name": "run", "arguments": arguments}}],
                }
            }
        ],
        "output": [
            {"type": "message", "content": [{"type": "output_text", "text": code}]},
            {"type": "function_call", "name": "run", "arguments": arguments},
        ],
    }

    response = client.post(
        route, headers=gateway_headers(issued["secret"]), json=chat_payload()
    )

    assert response.status_code == 200, response.text
    assert response.json() == upstream.state.response_body
    returned = response.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]
    assert json.loads(returned) == {"password": None, "header": "Cookie: a=1"}


@pytest.mark.parametrize("route", [CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE])
@pytest.mark.parametrize("answering", [PROVIDER_NAME, SECOND_PROVIDER_NAME])
def test_every_providers_key_is_masked_in_either_providers_answer(
    two_provider_client, capture_upstream, second_upstream, answering: str, route: str
) -> None:
    both_keys = f"{SENTINEL_PROVIDER_KEY} {SENTINEL_SECOND_PROVIDER_KEY}"
    for upstream in (capture_upstream, second_upstream):
        upstream.state.response_body = {
            "output": [{"text": both_keys, "arguments": json.dumps({"echo": both_keys})}]
        }

    result = two_provider_client.portal.call(
        partial(
            two_provider_client.app.state.providers[answering].proxy_json,
            route=route,
            body={"model": "local-model"},
            correlation_id="corr-123",
        )
    )

    masked = "[REDACTED] [REDACTED]"
    assert result.body == {
        "output": [{"text": masked, "arguments": json.dumps({"echo": masked})}]
    }


def test_a_providers_key_pasted_as_a_models_name_is_masked_in_the_model_list(
    make_client, capture_upstream
) -> None:
    client, _settings = make_client(
        provider_base_url=capture_upstream.base_url,
        suite_models=("demo-small", SENTINEL_PROVIDER_KEY),
    )
    secret = _issue_secret(client)["secret"]

    listed = client.get(MODELS_ROUTE, headers=gateway_headers(secret))

    assert SENTINEL_PROVIDER_KEY not in listed.text
    assert [model["id"] for model in listed.json()["data"]] == ["demo-small", "[REDACTED]"]


@pytest.mark.parametrize("logger_name", ["llm_auth_gateway", "llm_auth_gateway.audit"])
def test_every_providers_key_is_masked_in_the_log(
    two_provider_client, caplog, logger_name: str
) -> None:
    # The fixture's app has started, which is what gives the loggers the keys to mask.
    logging.getLogger(logger_name).error(
        f"in the message {SENTINEL_PROVIDER_KEY} {SENTINEL_SECOND_PROVIDER_KEY}, as arguments %s %s",
        SENTINEL_PROVIDER_KEY,
        [SENTINEL_SECOND_PROVIDER_KEY],
    )

    assert caplog.messages[-1] == (
        "in the message [REDACTED] [REDACTED], as arguments [REDACTED] ['[REDACTED]']"
    )


# Shorter than any key may be, so that a key refused as too short can be told in the output too.
START_SENTINEL = "SENTINEL-KEY"
START_ENV = {
    "LAG_PROVIDERS__ALPHA__BASE_URL": "https://provider.example.com/v1",
    "LAG_PROVIDERS__ALPHA__API_KEY": f"{START_SENTINEL}-of-the-provider",
    "LAG_REDIS_URL": UNUSED_REDIS_URL.replace("//", f"//:{START_SENTINEL}-of-redis@"),
    "LAG_SECRET_PEPPER": f"{START_SENTINEL}-pepper",
    "LAG_ADMIN_TOKEN": f"{START_SENTINEL}-admin-token",
    "LAG_UPSTREAM_TIMEOUT_SECONDS": "1",
    "LAG_CONSOLE_ALLOWED_ORIGINS": "https://testserver",
}
NO_PROVIDER = {"LAG_PROVIDERS__ALPHA__BASE_URL": None, "LAG_PROVIDERS__ALPHA__API_KEY": None}


def _failed_start(changes: dict[str, str | None]) -> str:
    """What `python main.py` prints before it gives up, on START_ENV with `changes` made to it
    (None removes a variable) and nothing else in its environment."""
    env = {name: value for name, value in {**START_ENV, **changes}.items() if value is not None}
    start = subprocess.run(
        [sys.executable, "main.py"],
        cwd=REPO_ROOT,
        env={"PYTHONPATH": str(REPO_ROOT / "src"), **env},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert start.returncode != 0
    return start.stdout + start.stderr


def test_the_start_that_the_refusals_below_change_gets_as_far_as_redis() -> None:
    # The control: START_ENV itself is accepted, so each refusal below is for its own change.
    output = _failed_start({})

    assert "redis.exceptions.ConnectionError" in output
    assert "ValidationError" not in output
    assert START_SENTINEL not in output


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        pytest.param(
            {**dict.fromkeys(START_ENV), "LAG_ADMIN_TOKEN": START_ENV["LAG_ADMIN_TOKEN"]},
            "console_allowed_origins",
            id="all but one setting missing",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__BASE_URL": None}, "providers.alpha.base_url", id="key alone"
        ),
        pytest.param(
            {**NO_PROVIDER, "LAG_PROVIDER_API_KEY": f"{START_SENTINEL}-under-the-old-name"},
            "providers",
            id="key under the old name",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__BASE_URL": f"{START_SENTINEL}-pasted-as-the-url"},
            "providers.alpha.base_url",
            id="key as the URL",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__BASE_URL": f"https://user:[{START_SENTINEL}]@h/v1"},
            "providers.alpha.base_url",
            id="URL that urllib refuses",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__API_KEY": START_SENTINEL},
            "providers.alpha.api_key",
            id="short key",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__API_KEY": f"{START_SENTINEL} and-a-space"},
            "providers.alpha.api_key",
            id="key with a space",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__API_KEY": f"{START_SENTINEL}-and-a-newline\n"},
            "providers.alpha.api_key",
            id="key with a newline",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__KIND": START_SENTINEL},
            "providers.alpha.kind",
            id="key as the kind",
        ),
        pytest.param(
            {"LAG_PROVIDERS__ALPHA__TOKEN": f"{START_SENTINEL}-in-an-unknown-field"},
            "providers.alpha.token",
            id="key in an unknown field",
        ),
        pytest.param(
            {"LAG_PROVIDERS__API_KEY": f"{START_SENTINEL}-without-a-name"},
            "providers.api_key",
            id="key without a provider name",
        ),
        pytest.param(
            {**NO_PROVIDER, "LAG_PROVIDERS__ALPHA": f"{START_SENTINEL}-without-a-field"},
            "providers.alpha",
            id="key without a field",
        ),
        pytest.param(
            {"LAG_PROVIDERS": f"{START_SENTINEL}-that-is-no-json"}, "providers", id="not JSON"
        ),
        pytest.param(
            {"LAG_PROVIDERS": f'{{"beta": {{"api_key": "{START_SENTINEL}-and-no-end'},
            "providers",
            id="JSON cut off",
        ),
        pytest.param(
            {"LAG_REDIS_URL": f"redis://:{START_SENTINEL}/x@127.0.0.1:1/0"},
            "redis URL",
            id="Redis password with a slash",
        ),
        pytest.param(
            {"LAG_CONSOLE_ALLOWED_ORIGINS": f"https://user:{START_SENTINEL}@testserver"},
            "console_allowed_origins",
            id="password in an origin",
        ),
        pytest.param(
            {"LAG_MODELS": f"demo-small {START_SENTINEL}{'x' * 200}"},
            "LAG_MODELS",
            id="long secret among the model names",
        ),
    ],
)
def test_a_refused_start_names_the_setting_and_prints_no_value(
    changes: dict[str, str | None], named: str
) -> None:
    output = _failed_start(changes)

    assert named in output
    assert "redis.exceptions" not in output
    assert START_SENTINEL not in output
