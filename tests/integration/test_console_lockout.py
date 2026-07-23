from __future__ import annotations

import time

from redis import Redis

from tests.integration.test_console_session import create_account, login


def test_lockout_refuses_even_the_correct_password(make_client, capture_upstream) -> None:
    # AC-10.
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=3,
    )
    password = create_account(client)

    failures = [login(client, "alice", "wrong") for _ in range(3)]
    assert [response.status_code for response in failures] == [401, 401, 401]

    locked = login(client, "alice", password)

    assert locked.status_code == 401, locked.text


def test_the_locked_response_is_byte_identical_to_an_ordinary_failure(
    make_client, capture_upstream
) -> None:
    # AC-10's indistinguishability half. A distinct status or body would announce "this
    # account exists and is currently locked".
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=2,
    )
    password = create_account(client)

    ordinary = login(client, "alice", "wrong")
    login(client, "alice", "wrong")
    locked = login(client, "alice", password)

    assert locked.status_code == ordinary.status_code
    assert locked.content == ordinary.content


def test_lockout_recovers_when_the_window_elapses(make_client, capture_upstream) -> None:
    # AC-11. The window is anchored to the first failure, so it cannot be extended by
    # continuing to fail.
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=2,
        console_lockout_window_seconds=1,
    )
    password = create_account(client)

    login(client, "alice", "wrong")
    login(client, "alice", "wrong")
    assert login(client, "alice", password).status_code == 401

    time.sleep(1.5)

    assert login(client, "alice", password).status_code == 200


def test_a_locked_attempt_does_not_advance_the_counters(
    make_client, capture_upstream, redis_url: str
) -> None:
    """The load-bearing property behind having two thresholds at all.

    If a locked attempt still counted, one client could push the secondary counter from the
    primary threshold up to the secondary ceiling by itself, and the claim that the secondary
    counter means "many sources" would be false.
    """
    client, settings = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=2,
        console_lockout_global_threshold=50,
    )
    create_account(client)

    for _ in range(2):
        login(client, "alice", "wrong")

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        secondary_key = f"{settings.redis_key_prefix}:console:lock:u:alice"
        at_lockout = int(redis.get(secondary_key) or 0)

        for _ in range(10):
            assert login(client, "alice", "wrong").status_code == 401

        assert int(redis.get(secondary_key) or 0) == at_lockout
    finally:
        redis.close()


def test_counters_are_created_for_usernames_that_do_not_exist(
    make_client, capture_upstream, redis_url: str
) -> None:
    # Otherwise the presence of a lockout key becomes a username-existence oracle, which the
    # absent-vs-wrong-password timing check never probes.
    client, settings = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=5,
    )

    assert login(client, "ghost", "wrong").status_code == 401

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        assert int(redis.get(f"{settings.redis_key_prefix}:console:lock:u:ghost") or 0) == 1
    finally:
        redis.close()


def test_absent_and_wrong_password_are_indistinguishable(make_client, capture_upstream) -> None:
    """AC-14, both halves.

    The threshold is raised above the sample count on purpose: once a caller is locked, step
    4 returns in microseconds without hashing, and a naive timing loop would then compare a
    hashed absent-user call against an unhashed locked call and "prove" a gap that is an
    artefact of the measurement.
    """
    samples = 3
    client, _ = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=samples * 4,
    )
    password = create_account(client)
    assert password  # the account exists; only the password will be wrong below

    wrong_password = []
    absent_account = []
    for _ in range(samples):
        start = time.perf_counter()
        wrong = login(client, "alice", "wrong-password")
        wrong_password.append(time.perf_counter() - start)

        start = time.perf_counter()
        absent = login(client, "nosuchuser", "wrong-password")
        absent_account.append(time.perf_counter() - start)

        assert wrong.status_code == absent.status_code == 401
        assert wrong.content == absent.content

    fastest_wrong = min(wrong_password)
    fastest_absent = min(absent_account)
    ratio = max(fastest_wrong, fastest_absent) / min(fastest_wrong, fastest_absent)
    assert ratio < 2.0, (
        f"absent-account and wrong-password paths differ by {ratio:.2f}x "
        f"(wrong={fastest_wrong * 1000:.1f}ms absent={fastest_absent * 1000:.1f}ms)"
    )


def test_successful_login_clears_the_primary_counter_only(
    make_client, capture_upstream, redis_url: str
) -> None:
    # Clearing the secondary counter on every success would hand a distributed attacker a
    # fresh budget each time the legitimate owner logs in.
    client, settings = make_client(
        provider_base_url=capture_upstream.base_url,
        console_lockout_threshold=5,
    )
    password = create_account(client)

    login(client, "alice", "wrong")
    assert login(client, "alice", password).status_code == 200

    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        primary = [
            key
            for key in redis.scan_iter(f"{settings.redis_key_prefix}:console:lock:ua:*")
        ]
        assert primary == []
        assert int(redis.get(f"{settings.redis_key_prefix}:console:lock:u:alice") or 0) == 1
    finally:
        redis.close()
