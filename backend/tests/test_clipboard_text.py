"""Port of tests/Drover.Connector.Tests/ClipboardTextTests.cs, and its use by pilot plans."""

import pytest

from drover.connectors.clipboard_text import looks_secret
from drover.connectors.pilot_plan import PilotPlan, PilotPlanError

# Built from parts, as the .NET test does, so no scanner reads a whole token here.
SECRETS = [
    f"-----BEGIN {'RSA'} PRIVATE KEY-----\nsample\n-----END {'RSA'} PRIVATE KEY-----",
    f"{'sk'}-{'a' * 24}",
    f"{'ghp'}_{'b' * 30}",
    f"{'github_pat'}_{'c' * 30}",
    f"{'xoxb'}-{'1' * 12}-sample",
    f"{'AKIA'}{'A' * 16}",
    f"{'eyJ'}{'a' * 10}.{'b' * 10}.{'c' * 10}",
    "password: sample-value-1",
    "API_KEY=sample-value-1",
    "Authorization: Bearer sample-value-1",
    'export CLIENT_SECRET="sample-value-1"',
    "Tr0ub4dor&3xample",
    f"{'a' * 20}{'7' * 20}",
]
ORDINARY = [
    "",
    "   ",
    "Milk, eggs and bread (sample)",
    "Meet at 10:30 in room 4B",
    "https://example.com/a/b?c=d&e=f",
    "C:\\Users\\sample\\Documents\\notes.txt",
    "password",
    "Remember to change your password next week.",
    "The token of our appreciation",
    "Hello1!",
    "sample@example.com",
]
REFUSAL = (
    "An input looks like a password or a key. Never type a password. Ask the person in the "
    "conversation to type it on their own screen, then continue."
)


@pytest.mark.parametrize("text", SECRETS)
def test_text_with_the_shape_of_a_secret_is_one(text: str) -> None:
    assert looks_secret(text)


def test_a_secret_inside_longer_text_is_found() -> None:
    assert looks_secret("Here is the line:\npassword = sample-value-1\nThanks")


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_not_a_secret(text: str) -> None:
    assert not looks_secret(text)


def _plan(text: str) -> PilotPlan:
    step = {"id": "s1", "intent": "type", "do": "type", "on": "field", "input": "value"}
    step["inputs"] = {"value": text}  # type: ignore[assignment]
    return PilotPlan.read({"window": "w", "goal": "g", "steps": [step]})


@pytest.mark.parametrize("text", [secret for secret in SECRETS if "\n" not in secret])
def test_a_plan_input_with_the_shape_of_a_secret_is_refused(text: str) -> None:
    # PilotPlan.InputText: ClipboardText.LooksSecret, then SecretInputSentence.
    with pytest.raises(PilotPlanError) as refused:
        _plan(text)
    assert str(refused.value) == REFUSAL


@pytest.mark.parametrize("text", [text for text in ORDINARY if text.strip()])
def test_a_plan_input_of_ordinary_text_is_typed(text: str) -> None:
    assert _plan(text).steps[0].inputs == {"value": text}
