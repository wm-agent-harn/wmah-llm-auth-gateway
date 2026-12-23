"""The surfaces #106 added carry no secret: the error messages, x-request-id, the forwarded
retry headers, GET /v1/models, and what the gateway logs while answering them.

Every message is a fixed string, x-request-id is a minted id, and the retry headers pass only
digits or a date -- so a secret placed anywhere a client or a provider controls (the request
body, the path, the bearer, an upstream header) has nowhere to come back out.
"""
from __future__ import annotations

import logging

from llm_auth_gateway.provider import CHAT_COMPLETIONS_ROUTE, RESPONSES_ROUTE
from llm_auth_gateway.routers.openai import MODELS_ROUTE
from tests.conftest import (
    SENTINEL_ADMIN_TOKEN,
    SENTINEL_PEPPER,
    SENTINEL_PROVIDER_KEY,
    chat_payload,
    gateway_headers,
    issue_gateway_secret,
)


GATEWAY_LOGGER = "llm_auth_gateway"
# The random part of `lag_sk_<kid>_<random>` (secrets.SECRET_PATTERN).
RANDOM_PART_LENGTH = 43


def _answer_text(response) -> str:
    headers = "\n".join(f"{name}: {value}" for name, value in response.headers.multi_items())
    return f"{headers}\n{response.text}"


def test_no_secret_comes_back_in_a_v1_answer_header_or_log(app_client, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger=GATEWAY_LOGGER)
    client, upstream, _settings = app_client
    gateway_secret = issue_gateway_secret(client)["secret"]
    # A well-formed key for the same kid with a different random part: refused, never echoed.
    kid_part = gateway_secret[:-RANDOM_PART_LENGTH]
    random_part = gateway_secret[-RANDOM_PART_LENGTH:]
    near_miss = kid_part + ("A" if random_part[0] != "A" else "B") + random_part[1:]
    secrets = [
        SENTINEL_PROVIDER_KEY,
        SENTINEL_ADMIN_TOKEN,
        SENTINEL_PEPPER,
        gateway_secret,
        near_miss,
    ]
    upstream.state.status_code = 429
    upstream.state.response_body = {"error": {"message": "slow down", "type": "rate_limit"}}
    upstream.state.response_headers = [
        ("retry-after", f"7 {SENTINEL_PROVIDER_KEY}"),
        ("retry-after-ms", gateway_secret),
        ("x-provider-echo", f"{SENTINEL_PROVIDER_KEY} {SENTINEL_ADMIN_TOKEN}"),
    ]

    answers = [
        # Passed-through provider error whose extra headers try to carry secrets back.
        client.post(
            CHAT_COMPLETIONS_ROUTE, headers=gateway_headers(gateway_secret), json=chat_payload()
        ),
        client.post(
            RESPONSES_ROUTE,
            headers=gateway_headers(gateway_secret),
            json={"model": "local-model", "input": SENTINEL_PROVIDER_KEY},
        ),
        # Gateway-made errors with secrets in the body, the bearer and the path.
        client.post(
            CHAT_COMPLETIONS_ROUTE,
            headers=gateway_headers(gateway_secret),
            json=chat_payload(stream=True, user=SENTINEL_ADMIN_TOKEN),
        ),
        client.post(
            CHAT_COMPLETIONS_ROUTE,
            headers={**gateway_headers(gateway_secret), "content-type": "application/json"},
            content=f'{{"model": "{SENTINEL_PROVIDER_KEY}", "messages": ['.encode(),
        ),
        client.post(
            CHAT_COMPLETIONS_ROUTE, headers=gateway_headers(near_miss), json=chat_payload()
        ),
        client.get(MODELS_ROUTE, headers=gateway_headers(near_miss)),
        client.get(MODELS_ROUTE, headers={"Authorization": f"Bearer {SENTINEL_PROVIDER_KEY}"}),
        client.get(f"/v1/{SENTINEL_ADMIN_TOKEN}"),
        client.get(CHAT_COMPLETIONS_ROUTE, headers=gateway_headers(gateway_secret)),
    ]

    assert [answer.status_code for answer in answers] == [
        429, 429, 400, 422, 401, 401, 401, 404, 405
    ]
    for answer in answers:
        text = _answer_text(answer)
        for secret in secrets:
            assert secret not in text, (answer.request.url, secret)
        assert "retry-after" not in answer.headers
        assert "retry-after-ms" not in answer.headers
        assert "x-provider-echo" not in answer.headers
    # Extras included: RedactionFilter never sees them, so they must not carry a secret either.
    # Only the gateway's own records; the test client logs the URLs it was asked to send.
    logged = "\n".join(
        str(vars(record))
        for record in caplog.records
        if record.name.startswith(GATEWAY_LOGGER)
    )
    assert logged
    for secret in secrets:
        assert secret not in logged
