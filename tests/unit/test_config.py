from __future__ import annotations

import pytest
from pydantic import ValidationError

from llm_auth_gateway.config import ProviderSettings, Settings, load_settings


BASE_URL_ENV = "LAG_PROVIDERS__ALPHA__BASE_URL"
API_KEY_ENV = "LAG_PROVIDERS__ALPHA__API_KEY"
REQUIRED_ENV = {
    BASE_URL_ENV: "http://127.0.0.1:18080",
    API_KEY_ENV: "provider-key-for-config-test",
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

    assert settings.providers == {
        "alpha": ProviderSettings(
            base_url=REQUIRED_ENV[BASE_URL_ENV], api_key=REQUIRED_ENV[API_KEY_ENV]
        )
    }
    assert settings.redis_url == REQUIRED_ENV["LAG_REDIS_URL"]
    assert settings.upstream_timeout_seconds == 1.5
    assert Settings.model_config["env_file"] is None


def test_missing_required_env_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in REQUIRED_ENV:
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValidationError):
        load_settings()


def test_invalid_urls_fail_validation() -> None:
    with pytest.raises(ValidationError, match=r"base_url must be an absolute http\(s\) URL"):
        Settings(
            providers={
                "alpha": {"base_url": "not-a-url", "api_key": "provider-key-for-url-test"}
            },
            redis_url="redis://127.0.0.1:6379/0",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
            console_allowed_origins="https://console.local:28000",
        )

    with pytest.raises(ValidationError, match=r"redis URL must be an absolute redis\(s\) URL"):
        Settings(
            providers={
                "alpha": {
                    "base_url": "http://127.0.0.1:18080",
                    "api_key": "provider-key-for-url-test",
                }
            },
            redis_url="file:///tmp/redis.sock",
            secret_pepper="pepper-for-url-test",
            admin_token="admin-token-for-url-test",
            upstream_timeout_seconds=1,
            console_allowed_origins="https://console.local:28000",
        )


def _load(monkeypatch: pytest.MonkeyPatch, changes: dict[str, str | None]) -> Settings:
    """load_settings() on REQUIRED_ENV with `changes` made to it; None removes a variable."""
    for name, value in {**REQUIRED_ENV, **changes}.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    return load_settings()


def test_a_provider_is_openai_compatible_unless_its_kind_is_stated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kind_env = "LAG_PROVIDERS__ALPHA__KIND"
    kinds = [
        _load(monkeypatch, {kind_env: stated}).providers["alpha"].kind
        for stated in (None, "openai-compatible", "anthropic")
    ]

    assert kinds == ["openai-compatible", "openai-compatible", "anthropic"]
    with pytest.raises(ValidationError, match=r"providers\.alpha\.kind"):
        _load(monkeypatch, {kind_env: "Anthropic"})


@pytest.mark.parametrize(
    ("written", "name"),
    [("AZURE", "azure"), ("MY_VLLM", "my_vllm"), ("A1", "a1"), ("API_KEY", "api_key")],
)
def test_a_provider_may_have_any_valid_name(
    monkeypatch: pytest.MonkeyPatch, written: str, name: str
) -> None:
    settings = _load(
        monkeypatch,
        {
            f"LAG_PROVIDERS__{written}__BASE_URL": "https://provider.example.com/v1/",
            f"LAG_PROVIDERS__{written}__API_KEY": "key-of-the-added-one",
        },
    )

    # Next to the one REQUIRED_ENV names: any number of them, each with its own two values.
    assert set(settings.providers) == {"alpha", name}
    assert settings.providers[name] == ProviderSettings(
        base_url="https://provider.example.com/v1", api_key="key-of-the-added-one"
    )
    assert settings.providers["alpha"].api_key == REQUIRED_ENV[API_KEY_ENV]


@pytest.mark.parametrize(
    "api_key",
    [
        "".join(chr(code) for code in range(0x21, 0x7F) if chr(code) not in '"\\'),
        # A value that is JSON too, which pydantic-settings decodes in some nested variables.
        "1234567890123456",
    ],
)
def test_a_provider_key_is_taken_as_written(
    monkeypatch: pytest.MonkeyPatch, api_key: str
) -> None:
    assert _load(monkeypatch, {API_KEY_ENV: api_key}).providers["alpha"].api_key == api_key


KEY_RULE = "at least 16 printable ASCII characters without spaces, \" or \\"
NAME_RULE = "String should match pattern"


@pytest.mark.parametrize(
    ("changes", "field", "reason"),
    [
        ({BASE_URL_ENV: None}, "providers.alpha.base_url", "Field required"),
        ({API_KEY_ENV: None}, "providers.alpha.api_key", "Field required"),
        ({BASE_URL_ENV: None, API_KEY_ENV: None}, "providers", "Field required"),
        (
            {BASE_URL_ENV: None, API_KEY_ENV: None, "LAG_PROVIDERS": "{}"},
            "providers",
            "at least 1 item",
        ),
        (
            {"LAG_PROVIDERS__ALPHA__REGION": "east"},
            "providers.alpha.region",
            "Extra inputs are not permitted",
        ),
        ({API_KEY_ENV: ""}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "x" * 15}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-with a-space-in-it"}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: " key-after-a-space"}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-before-a-newline\n"}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-around\na-newline"}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-with\ta-tab-in-it"}, "providers.alpha.api_key", KEY_RULE),
        # Escaped in a JSON string, where the masking would not find them.
        ({API_KEY_ENV: 'key-with-a-"-in-it'}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-with-a-\\-in-it"}, "providers.alpha.api_key", KEY_RULE),
        ({API_KEY_ENV: "key-that-is-n\u00f6t-ascii"}, "providers.alpha.api_key", KEY_RULE),
        ({BASE_URL_ENV: ""}, "providers.alpha.base_url", "base_url must be"),
        ({BASE_URL_ENV: "ftp://provider.local"}, "providers.alpha.base_url", "base_url must be"),
        ({BASE_URL_ENV: "http://[provider"}, "providers.alpha.base_url", "base_url must be"),
        ({BASE_URL_ENV: "http://h:port/v1"}, "providers.alpha.base_url", "base_url must be"),
        ({"LAG_PROVIDERS__1ST__API_KEY": "x" * 16}, "providers.1st", NAME_RULE),
        ({"LAG_PROVIDERS___BETA__API_KEY": "x" * 16}, "providers._beta", NAME_RULE),
        ({"LAG_PROVIDERS__MY-VLLM__API_KEY": "x" * 16}, "providers.my-vllm", NAME_RULE),
    ],
)
def test_a_bad_provider_refuses_the_start_and_names_the_field(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, str | None], field: str, reason: str
) -> None:
    with pytest.raises(ValidationError) as caught:
        _load(monkeypatch, changes)

    assert field in str(caught.value).splitlines()[1]
    assert reason in str(caught.value)


def test_the_variables_of_the_single_provider_connect_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValidationError, match="providers"):
        _load(
            monkeypatch,
            {
                BASE_URL_ENV: None,
                API_KEY_ENV: None,
                "LAG_PROVIDER_BASE_URL": "http://127.0.0.1:18080",
                "LAG_PROVIDER_API_KEY": "provider-key-for-config-test",
            },
        )


def test_a_providers_url_and_key_cannot_be_changed_apart() -> None:
    provider = ProviderSettings(
        base_url="https://provider.example.com/v1", api_key="provider-key-for-config-test"
    )

    for field in ("base_url", "api_key"):
        with pytest.raises(ValidationError, match="frozen"):
            setattr(provider, field, "https://other.example.com/v1")


def test_no_provider_key_is_in_the_repr_of_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _load(monkeypatch, {})

    assert "alpha" in repr(settings)
    assert REQUIRED_ENV[API_KEY_ENV] not in repr(settings)


def test_the_secret_values_are_put_together_once_from_settings_that_cannot_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _load(monkeypatch, {})

    # Every value of every answer is masked with them (provider.py).
    assert settings.secret_values is settings.secret_values
    with pytest.raises(ValidationError, match="frozen"):
        settings.admin_token = "another-token-for-config-test"
    assert REQUIRED_ENV[API_KEY_ENV] not in repr(settings)


def test_the_secret_values_are_every_provider_key_the_admin_token_and_the_pepper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _load(
        monkeypatch,
        {
            "LAG_PROVIDERS__BETA__BASE_URL": "https://provider.example.com/v1",
            "LAG_PROVIDERS__BETA__API_KEY": "second-key-for-config-test",
        },
    )

    assert sorted(settings.secret_values) == sorted(
        [
            REQUIRED_ENV[API_KEY_ENV],
            "second-key-for-config-test",
            REQUIRED_ENV["LAG_ADMIN_TOKEN"],
            REQUIRED_ENV["LAG_SECRET_PEPPER"],
        ]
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


def test_a_name_in_lag_models_that_is_no_model_name_is_refused_by_its_position(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    longest = "m" * 200
    assert _load(monkeypatch, {"LAG_MODELS": f"team/demo {longest}"}).listed_models == (
        "team/demo",
        longest,
    )

    for bad in (f"{longest}m", "d\u00e9mo", "demo\x7f", "demo\u200b"):
        with pytest.raises(ValidationError) as excinfo:
            _load(monkeypatch, {"LAG_MODELS": f"demo-small {bad} demo-large"})
        assert "LAG_MODELS: name 2 must be 1 to 200 printable ASCII" in str(excinfo.value)
        assert bad not in str(excinfo.value)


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
