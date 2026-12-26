from pathlib import Path

import pytest

from memory_server.settings import SettingError, Settings

GOOD = {
    "MEMORY_DATABASE_HOST": "db",
    "MEMORY_DATABASE_PASSWORD": "secret-password",
    "MEMORY_API_KEY": "a" * 32,
    "MEMORY_MODELS_URL": "http://drover:8082/v1/",
    "MEMORY_MODELS_KEY": "m" * 32,
}


def test_settings_have_safe_defaults_and_show_no_secret() -> None:
    settings = Settings.load(GOOD)
    assert (settings.database, settings.user, settings.port) == ("mem0", "mem0", 5432)
    assert (settings.bind, settings.listen) == ("127.0.0.1", 8000)
    assert settings.models_url == "http://drover:8082/v1"
    assert not any(secret in repr(settings) for secret in ("secret-password", "aaaa", "mmmm"))


def test_a_secret_may_come_from_a_file(tmp_path: Path) -> None:
    path = tmp_path / "key"
    path.write_text("f" * 32 + "\n", encoding="utf-8")
    env = GOOD | {"MEMORY_API_KEY": "", "MEMORY_API_KEY_FILE": str(path)}
    assert Settings.load(env).api_key == "f" * 32


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"MEMORY_DATABASE_HOST": " "}, "MEMORY_DATABASE_HOST"),
        ({"MEMORY_API_KEY": ""}, "MEMORY_API_KEY"),
        ({"MEMORY_API_KEY": "short"}, "MEMORY_API_KEY"),
        ({"MEMORY_API_KEY_FILE": "/also"}, "MEMORY_API_KEY"),
        ({"MEMORY_MODELS_KEY": "", "MEMORY_MODELS_KEY_FILE": "/absent"}, "MEMORY_MODELS_KEY_FILE"),
        ({"MEMORY_DATABASE_PASSWORD": "a\nb"}, "MEMORY_DATABASE_PASSWORD"),
        ({"MEMORY_MODELS_URL": "file:///etc/passwd"}, "MEMORY_MODELS_URL"),
        ({"MEMORY_PORT": "0"}, "MEMORY_PORT"),
        ({"MEMORY_DATABASE_PORT": "x"}, "MEMORY_DATABASE_PORT"),
    ],
)
def test_a_wrong_setting_is_named_without_its_value(change: dict[str, str], named: str) -> None:
    with pytest.raises(SettingError, match=named) as caught:
        Settings.load(GOOD | change)
    assert not any(value.strip() and value in str(caught.value) for value in change.values())
