"""What every speech adapter must do, whatever its wire, ported from
tests/Drover.Adapters.Conformance/Voice/SpeechConformance.cs: write a recording down, stream
read-aloud audio, list voices, and report failures in Drover's own terms without the provider's
text.

Differences from the .NET protocol, so a reader can map one to the other:

- A Python speech adapter is made for one connection (``ProviderConfig``, or the operator's
  configuration), so the rig builds one per scenario where .NET passes the endpoint and key to
  each call. ``SpeechProvider`` is both the listener and the speaker.
- ``ModelProviderException.Failure`` is ``VoiceProviderError.failure``, a
  ``drover.providers.failures.Kind``.
- ``Refuses_a_recording_past_the_bound_before_asking_the_provider`` is not here: it cannot be
  ported without an API change. ``SpeechProvider.transcribe`` takes the recording as bytes
  already read and has no bound (.NET's ``TranscriptionRequest.MaxBytes`` over a stream); the
  bound is enforced before any adapter is reached, by the transcribe route reading at most
  ``MaxVoiceRecordingBytes`` and by ``VoiceService.transcribe`` (covered by
  tests/test_voice_postgres.py).
"""

from __future__ import annotations

import traceback
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from drover.providers.failures import Kind
from drover.voice.protocols import SpeechProvider, SpeechRequest
from drover.voice.providers import VoiceProviderError

PROVIDER_TEXT = "PROVIDER-SAID-THIS-7731"


@dataclass(frozen=True, slots=True)
class SpeechUnderTest:
    """A speech adapter wired to a stand-in provider (SpeechUnderTest.cs)."""

    provider: SpeechProvider
    api_key: str
    model: str
    request_count: Callable[[], int]


class SpeechRig:
    """An adapter whose provider answers normally (``start``) or fails every request
    (``start_failing``)."""

    async def start(self, transcript: str, audio: bytes, voices: list[str]) -> SpeechUnderTest:
        raise NotImplementedError

    async def start_failing(self, status: int, provider_text: str) -> SpeechUnderTest:
        raise NotImplementedError


async def writes_down_a_recording(rig: SpeechRig) -> None:
    subject = await rig.start("Remind me at nine.", bytes([1, 2, 3]), [])

    transcript = await subject.provider.transcribe(
        bytes([82, 73, 70, 70, 1, 2, 3, 4]), "audio/wav", subject.model
    )

    assert transcript == "Remind me at nine."


async def streams_every_byte_of_the_audio_in_order(rig: SpeechRig) -> None:
    expected = bytes(index % 251 for index in range(70_000))
    subject = await rig.start("unused", expected, [])
    heard = bytearray()

    async for chunk in subject.provider.speak(
        SpeechRequest(subject.model, "af_heart", "mp3", "Good morning.")
    ):
        assert len(chunk) > 0
        heard += chunk

    assert bytes(heard) == expected


async def lists_the_voices_the_provider_names(rig: SpeechRig) -> None:
    subject = await rig.start("unused", bytes([1]), ["af_heart", "am_michael"])

    voices = await subject.provider.voices(subject.model)

    assert [voice.id for voice in voices] == ["af_heart", "am_michael"]


FAILURES: dict[int, Kind] = {
    401: "invalid_key",
    429: "retry_later",
    402: "out_of_credit",
    500: "unreachable",
    400: "rejected",
}


def _maps_failures(status: int, expected: Kind) -> Callable[[SpeechRig], Awaitable[None]]:
    async def check(rig: SpeechRig) -> None:
        subject = await rig.start_failing(status, PROVIDER_TEXT)

        async def listening() -> None:
            await subject.provider.transcribe(bytes([1, 2, 3]), "audio/wav", subject.model)

        async def speaking() -> None:
            async for chunk in subject.provider.speak(
                SpeechRequest(subject.model, "af_heart", "mp3", "Hello.")
            ):
                assert len(chunk) > 0

        for call in (listening, speaking):
            try:
                await call()
            except VoiceProviderError as failure:
                assert failure.failure == expected, (call.__name__, failure.failure)
                assert PROVIDER_TEXT not in str(failure)
                shown = "".join(traceback.format_exception(failure)) + repr(failure)
                assert subject.api_key not in shown
            else:
                raise AssertionError(f"{call.__name__} did not fail on HTTP {status}")

    return check


CHECKS: dict[str, Callable[[SpeechRig], Awaitable[None]]] = {
    "writes_down_a_recording": writes_down_a_recording,
    "streams_every_byte_of_the_audio_in_order": streams_every_byte_of_the_audio_in_order,
    "lists_the_voices_the_provider_names": lists_the_voices_the_provider_names,
    **{
        f"maps_provider_failures_and_never_repeats_the_providers_text[{status}-{kind}]": (
            _maps_failures(status, kind)
        )
        for status, kind in FAILURES.items()
    },
}
