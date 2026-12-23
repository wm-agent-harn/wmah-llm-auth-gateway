from __future__ import annotations

import pytest
from pydantic import ValidationError

from llm_auth_gateway.config import Settings, load_settings


REQUIRED_ENV = {
    "LAG_PROVIDER_BASE_URL": "http://127.0.0.1:18080",
    "LAG_PROVIDER_API_KEY": "provider-key-for-config-test",
    "LAG_REDIS_URL": "redis://127.0.0.1:6379/0",
    "LAG_SECRET_PEPPER": "pepper-for-config-test",
    "LAG_ADMIN_TOKEN": "admin-token-for-config-test",
    "LAG_UPSTREAM_TIMEOUT_SECONDS": "1.5",
    "LAG_CONSOLE_ALLOWED_ORIGINS": "https://console.local:28000",
}


def test_load_settings_reads_required_env_and_disables_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)

    settings = load_settings()

    assert settings.provider_base_url == REQUIRED_ENV["LAG_PROVIDER_BASE_URL"]
    assert settings.redis_url == REQUIRED_ENV["LAG_REDIS_URL"]
    assert settings.upstream_timeout_seconds == 1.5
    assert Settings.model_config["env_file"] is None


def test_missing_required_env_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValidationError):
        load_settings()


def test_invalid_urls_fail_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(
            provider_base_url="not-a-url",
            provider_api_key="provider-key",
            redis_url="redis://127.0.0.1:6379/0",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
        )

    with pytest.raises(ValidationError):
        Settings(
            provider_base_url="http://127.0.0.1:18080",
            provider_api_key="provider-key",
            redis_url="file:///tmp/redis.sock",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
        )


def test_console_allowed_origins_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """#33. Absence has to stop the app, not switch the check off.

    The Origin comparison is the console's only defence against a same-site sibling on
    another port, and a default would leave it passing everywhere nobody set the value --
    which is every deployment that upgrades without reading the changelog.
    """
    for name, value in REQUIRED_ENV.items():
        if name != "LAG_CONSOLE_ALLOWED_ORIGINS":
            monkeypatch.setenv(name, value)
    monkeypatch.delenv("LAG_CONSOLE_ALLOWED_ORIGINS", raising=False)

    with pytest.raises(ValidationError) as excinfo:
        load_settings()

    assert "console_allowed_origins" in str(excinfo.value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "   ",
        # An Origin header is scheme://host[:port] and nothing else, so a rule carrying more
        # would match no value a browser ever sends -- refusing everything while reading as
        # if it named something.
        "https://console.local/console",
        "https://console.local?x=1",
        "https://user:pw@console.local",
        "console.local:28000",
        "ftp://console.local",
    ],
)
def test_an_origin_that_could_never_match_is_rejected_at_load(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    for name, env_value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, env_value)
    monkeypatch.setenv("LAG_CONSOLE_ALLOWED_ORIGINS", value)

    with pytest.raises(ValidationError):
        load_settings()


@pytest.mark.parametrize(
    ("written", "stored"),
    [
        # A trailing `?` or `#` clears every component check -- urlparse gives the empty
        # string for both -- and then stays in the value, where it can equal no Origin a
        # browser ever sends. The test above names the property "could never match"; these
        # are the inputs that satisfy it while passing.
        ("https://c.example:28000?", "https://c.example:28000"),
        ("https://c.example:28000#", "https://c.example:28000"),
        # Browsers serialize the host lowercase, so an uppercase entry matches nothing.
        ("https://C.EXAMPLE:28000", "https://c.example:28000"),
        ("HTTPS://C.Example:28000", "https://c.example:28000"),
    ],
)
def test_an_origin_is_stored_as_the_thing_that_was_inspected(
    monkeypatch: pytest.MonkeyPatch, written: str, stored: str
) -> None:
    """The validator checked components and returned the raw string; the two came apart.

    Failing closed is the quiet direction here, which is why it needs a test rather than a
    deployment: the gateway starts, and the console refuses every sign-in with
    `403 origin_not_allowed` until someone works out that the value has a stray character in
    it. That is the exact outcome the validator's own comment warns against -- "a rule that
    silently refuses everything rather than refusing what it names".
    """
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LAG_CONSOLE_ALLOWED_ORIGINS", written)

    assert load_settings().console_allowed_origin_set == {stored}


def test_several_origins_are_split_on_whitespace(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(
        "LAG_CONSOLE_ALLOWED_ORIGINS",
        "  https://console.local:28000   http://127.0.0.1:8000 ",
    )

    settings = load_settings()

    assert settings.console_allowed_origin_set == {
        "https://console.local:28000",
        "http://127.0.0.1:8000",
    }


def test_lag_models_is_optional_and_lists_nothing_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("LAG_MODELS", raising=False)

    assert load_settings().listed_models == ()


def test_lag_models_is_split_on_whitespace_in_order_with_each_name_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name, value in REQUIRED_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("LAG_MODELS", "  deploy-b\tdeploy-a\n deploy-b  ")

    assert load_settings().listed_models == ("deploy-b", "deploy-a")
