from __future__ import annotations

from redis import Redis

from tests.conftest import chat_payload, gateway_headers, issue_gateway_secret


def test_real_redis_contains_secret_record_and_usage_stream(redis_url, redis_key_prefix, app_client) -> None:
    client, _upstream, _settings = app_client
    issued = issue_gateway_secret(client)

    response = client.post(
        "/v1/chat/completions",
        headers=gateway_headers(issued["secret"]),
        json=chat_payload(),
    )
    assert response.status_code == 200, response.text

    redis_client = Redis.from_url(redis_url, decode_responses=True)
    try:
        assert redis_client.hget(f"{redis_key_prefix}:secret:{issued['kid']}", "secret_hash")
        entries = redis_client.xrange(f"{redis_key_prefix}:usage:stream")
        events = [fields for _entry_id, fields in entries if fields.get("kid") == issued["kid"]]
        assert [event.get("event_kind") for event in events] == [
            "admin_lifecycle",
            "proxy_usage",
            "proxy_usage",
        ]
        assert events[0].get("action") == "issue"
        assert [event.get("phase") for event in events[1:]] == [
            "attempt",
            "outcome",
        ]
    finally:
        redis_client.close()
