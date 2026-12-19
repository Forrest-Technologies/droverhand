"""The words a failed run keeps: the reference's codes, and the Claude runner's failures."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from drover.providers.failures import ProviderError, ProviderFailure
from drover.signins.runner import (
    PLAN_LIMIT,
    RUNNER_REFUSED,
    SIGNED_OUT,
    _Stream,
    _turn_failure,
)
from drover.worker.execute import _refusal


def _line(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode() + b"\n"


def test_an_unexpected_failure_is_internal_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, logger="drover.worker.execute"):
        refused = _refusal(ValueError("a bug in this server"))
    assert (str(refused), refused.status_reason) == ("internal", None)
    assert refused.error == {
        "code": "internal",
        "message": "The run failed unexpectedly. The server log has the details.",
    }
    assert "Run failed unexpectedly" in caplog.text
    assert "a bug in this server" in caplog.text


def test_a_connection_that_cannot_be_set_up_keeps_its_own_sentence() -> None:
    refused = _refusal(ProviderError("Missing provider key."))
    assert refused.error == {"code": "model_unavailable", "message": "Missing provider key."}


def test_an_empty_connection_error_falls_back_to_the_reference_sentence() -> None:
    refused = _refusal(ProviderError())
    assert refused.error == {
        "code": "model_unavailable",
        "message": "The bot's model connection is missing or this server has no adapter for it.",
    }


def test_a_provider_failure_inside_another_error_keeps_its_code() -> None:
    try:
        try:
            raise ProviderFailure("retry_later", "Claude is overloaded right now.")
        except ProviderFailure as failure:
            raise RuntimeError("wrapped") from failure
    except RuntimeError as error:
        refused = _refusal(error)
    assert refused.error == {
        "code": "retry_later",
        "message": "Claude is overloaded right now.",
    }


def test_a_turn_that_ends_without_a_reply_is_unreachable() -> None:
    stream = _Stream("sonnet", {})
    assert (
        stream.read(
            _line(
                {
                    "type": "stream_event",
                    "event": {
                        "type": "message_delta",
                        "delta": {"stop_reason": None},
                        "usage": {"input_tokens": 676, "output_tokens": 0},
                    },
                }
            )
        )
        == []
    )
    with pytest.raises(ProviderFailure) as caught:
        stream.end()
    assert (caught.value.kind, caught.value.code) == ("unreachable", "unreachable")
    assert caught.value.message == (
        "The Claude runner ended the turn before Claude replied. Try again."
    )


def test_a_plan_limit_waits_until_it_resets() -> None:
    stream = _Stream("sonnet", {})
    resets = int((datetime.now(UTC) + timedelta(minutes=10)).timestamp())
    with pytest.raises(ProviderFailure) as caught:
        stream.read(
            _line(
                {
                    "type": "rate_limit_event",
                    "rate_limit_info": {"status": "rejected", "resetsAt": resets},
                }
            )
        )
    assert caught.value.kind == "retry_later"
    assert caught.value.message == PLAN_LIMIT
    assert caught.value.retry_after is not None
    assert 500 < caught.value.retry_after <= 600


def test_a_failed_reply_is_signed_out() -> None:
    stream = _Stream("sonnet", {})
    with pytest.raises(ProviderFailure) as caught:
        stream.read(_line({"type": "assistant", "error": "authentication_failed"}))
    assert (caught.value.kind, caught.value.status) == ("invalid_key", 401)
    assert caught.value.message == SIGNED_OUT


def test_a_result_names_the_provider_status() -> None:
    stream = _Stream("sonnet", {})
    with pytest.raises(ProviderFailure) as caught:
        stream.read(_line({"type": "result", "is_error": True, "api_error_status": 529}))
    assert caught.value.kind == "unreachable"
    assert caught.value.message == "The provider failed on its side (HTTP 529). Try again shortly."


def test_a_result_with_no_reply_and_no_status_is_rejected() -> None:
    stream = _Stream("sonnet", {})
    with pytest.raises(ProviderFailure) as caught:
        stream.read(_line({"type": "result", "is_error": True}))
    assert caught.value.kind == "rejected"
    assert caught.value.message == "Claude ended the turn without a reply."


def test_a_line_that_is_not_json_is_malformed() -> None:
    with pytest.raises(ProviderFailure) as caught:
        _Stream("sonnet", {}).read(b"not json\n")
    assert caught.value.kind == "rejected"
    assert caught.value.message == (
        "The provider answered in a form DroverHand does not understand."
    )


def test_a_second_reply_in_one_turn_is_refused() -> None:
    stream = _Stream("sonnet", {})
    started = {"type": "stream_event", "event": {"type": "message_start", "message": {}}}
    stream.read(_line(started))
    with pytest.raises(ProviderFailure) as caught:
        stream.read(_line(started))
    assert caught.value.kind == "unreachable"
    assert caught.value.message == ("The Claude runner sent a second reply in one turn. Try again.")


def test_a_turn_that_stops_keeps_its_usage_and_finish() -> None:
    stream = _Stream("sonnet", {})
    updates = []
    for value in (
        {
            "type": "stream_event",
            "event": {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 12, "cache_read_input_tokens": 3}},
            },
        },
        {
            "type": "stream_event",
            "event": {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hello"},
            },
        },
        {
            "type": "stream_event",
            "event": {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 1},
            },
        },
        {"type": "stream_event", "event": {"type": "message_stop"}},
    ):
        updates.extend(stream.read(_line(value)))
    assert stream.finished
    assert "".join(update.text for update in updates) == "Hello"
    usage = updates[-1].contents[0]
    assert usage.type == "usage"
    assert usage.usage_details == {
        "input_token_count": 15,
        "output_token_count": 1,
        "cache_read_input_token_count": 3,
        "cache_creation_input_token_count": 0,
    }
    assert updates[-1].finish_reason == "stop"


@pytest.mark.parametrize(
    ("status", "kind", "message"),
    [
        (400, "rejected", "The Claude runner refused the turn as malformed."),
        (401, "unreachable", RUNNER_REFUSED),
        (404, "invalid_key", SIGNED_OUT),
        (503, "retry_later", "The Claude runner is busy with other turns. Try again shortly."),
    ],
)
def test_the_runner_status_is_a_failure_in_our_words(status: int, kind: str, message: str) -> None:
    failure = _turn_failure(status)
    assert (failure.kind, failure.message) == (kind, message)
