"""The connections to a provider are kept alive while it works on an answer."""

from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from llm_auth_gateway.provider import provider_client

PROXY_VARIABLES = ("http_proxy", "https_proxy", "all_proxy", "no_proxy")


@pytest.fixture(autouse=True)
def _no_proxy_named(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.mark.skipif(not hasattr(socket, "TCP_KEEPIDLE"), reason="another name on this system")
def test_a_silent_connection_is_probed_after_a_minute(capture_upstream) -> None:
    async def options() -> list[int]:
        async with provider_client() as client:
            async with client.stream("POST", capture_upstream.base_url, json={}) as response:
                connection = response.extensions["network_stream"].get_extra_info("socket")
                return [
                    connection.getsockopt(level, option)
                    for level, option in (
                        (socket.SOL_SOCKET, socket.SO_KEEPALIVE),
                        (socket.IPPROTO_TCP, socket.TCP_KEEPIDLE),
                        (socket.IPPROTO_TCP, socket.TCP_KEEPINTVL),
                        (socket.IPPROTO_TCP, socket.TCP_KEEPCNT),
                    )
                ]

    assert asyncio.run(options()) == [1, 60, 60, 5]


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "ALL_PROXY"])
def test_a_proxy_the_environment_names_is_still_used(
    monkeypatch: pytest.MonkeyPatch, capture_upstream, variable: str
) -> None:
    monkeypatch.setenv(variable, capture_upstream.base_url)

    async def call() -> None:
        async with provider_client() as client:
            await client.post("http://provider.invalid/v1/chat/completions", json={})

    asyncio.run(call())

    assert [request.path for request in capture_upstream.state.requests] == [
        "http://provider.invalid/v1/chat/completions"
    ]


def test_a_proxy_named_for_https_alone_is_still_used(
    monkeypatch: pytest.MonkeyPatch, capture_upstream
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", capture_upstream.base_url)

    async def call() -> None:
        async with provider_client() as client:
            await client.post("https://provider.invalid/v1/chat/completions", json={})

    # It knows no CONNECT. Without the proxy, the name would not be found: a ConnectError.
    with pytest.raises(httpx.ProxyError):
        asyncio.run(call())
