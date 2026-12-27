"""What the memory service's private address takes, and which settings open it."""

import secrets
from pathlib import Path

import pytest

from drover.memory.model_choice import MAX_OUTPUT_TOKENS
from drover.memory.relay import (
    MAX_INPUTS,
    PORT_SETTING,
    SECRET_SETTING,
    RelaySettings,
    _Refused,
    read_chat,
    read_embeddings,
)
from drover.policy import Policy
from drover.startup import SettingError

_ASKED = [{"role": "system", "content": "Extract facts."}, {"role": "user", "content": "Hello"}]


def test_the_fields_a_memory_service_sends_are_taken_and_its_destination_is_not_read() -> None:
    chat = read_chat(
        {
            "model": "another-model",
            "base_url": "https://elsewhere.test",
            "api_key": "another",
            "messages": _ASKED,
            "temperature": 0.1,
            "top_p": 0.1,
            "max_tokens": 1500,
            "response_format": {"type": "json_object"},
        }
    )
    embeddings = read_embeddings(
        {"model": "another", "input": ["one", "two"], "encoding_format": "float", "dimensions": 3}
    )

    assert chat.messages == (("system", "Extract facts."), ("user", "Hello"))
    assert (chat.max_tokens, chat.json_object) == (1500, True)
    assert (embeddings.inputs, embeddings.dimensions) == (("one", "two"), 3)
    assert read_embeddings({"input": "one"}).inputs == ("one",)


@pytest.mark.parametrize(
    ("asked", "given"),
    [
        ({}, 2000),
        ({"max_tokens": 10}, 10),
        ({"max_completion_tokens": 10}, 10),
        ({"max_tokens": 10**9}, MAX_OUTPUT_TOKENS),
    ],
)
def test_the_output_is_bounded_whatever_a_request_asks_for(
    asked: dict[str, object], given: int
) -> None:
    assert read_chat({"messages": _ASKED, **asked}).max_tokens == given


@pytest.mark.parametrize(
    "change",
    [
        {"tools": []},
        {"stream": True},
        {"n": 2},
        {"messages": []},
        {"messages": "Hello"},
        {"messages": [{"role": "tool", "content": "x"}]},
        {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
        {"messages": [{"role": "user", "content": "x", "name": "y"}]},
        {"messages": _ASKED * 101},
        {"max_tokens": 0},
        {"max_tokens": True},
        {"temperature": "hot"},
        {"temperature": 3},
        {"response_format": {"type": "json_schema"}},
    ],
)
def test_any_other_chat_field_or_value_is_refused(change: dict[str, object]) -> None:
    with pytest.raises(_Refused) as refused:
        read_chat({"messages": _ASKED, **change})
    assert refused.value.status == 400


@pytest.mark.parametrize(
    "change",
    [
        {"user": "someone"},
        {"input": []},
        {"input": [""]},
        {"input": [1, 2]},
        {"input": ["x"] * (MAX_INPUTS + 1)},
        {"encoding_format": "base64"},
        {"dimensions": -1},
    ],
)
def test_any_other_embedding_field_or_value_is_refused(change: dict[str, object]) -> None:
    with pytest.raises(_Refused) as refused:
        read_embeddings({"input": "x", **change})
    assert refused.value.status == 400


def _load(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], policy: Policy) -> object:
    for name in (SECRET_SETTING, SECRET_SETTING + "File"):
        monkeypatch.delenv(name, raising=False)
        if name in env:
            monkeypatch.setenv(name, env[name])
    return RelaySettings.load(env, policy)


def test_the_relay_listens_only_where_a_port_is_set_and_the_deployment_allows_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    value = secrets.token_hex(24)
    file = tmp_path / "secret"
    file.write_text(value + "\n")
    file.chmod(0o400)
    env = {PORT_SETTING: "8082", SECRET_SETTING + "File": str(file), "DROVER_BIND": "0.0.0.0"}  # noqa: S104

    loaded = _load(monkeypatch, env, Policy.resolve())

    assert loaded == RelaySettings("0.0.0.0", 8082, value)  # noqa: S104
    assert value not in repr(loaded)
    assert _load(monkeypatch, {}, Policy.resolve()) is None
    # The hosted preset forbids a memory service, so its relay stays shut whatever is set.
    assert _load(monkeypatch, env, Policy.resolve("hosted", protected_keys=True)) is None
    assert (
        _load(monkeypatch, env, Policy.resolve(overrides={"AllowMemoryService": "false"})) is None
    )


@pytest.mark.parametrize(
    "change",
    [
        # The public port, the sandbox proxy's port, and no port at all.
        {PORT_SETTING: "8080"},
        {PORT_SETTING: "9000", "DROVER_PORT": "9000"},
        {PORT_SETTING: "8081", "DROVER_EGRESS_PORT": "8081"},
        {PORT_SETTING: "eight"},
        {PORT_SETTING: "70000"},
        {SECRET_SETTING: "short"},
        {SECRET_SETTING: ""},
        {SECRET_SETTING + "File": "/nonexistent/secret"},
    ],
)
def test_a_port_in_use_or_a_missing_secret_stops_the_start_without_repeating_a_value(
    change: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    value = secrets.token_hex(24)
    with pytest.raises(SettingError) as refused:
        _load(
            monkeypatch, {PORT_SETTING: "8082", SECRET_SETTING: value, **change}, Policy.resolve()
        )
    assert PORT_SETTING in str(refused.value)
    assert value not in str(refused.value)
