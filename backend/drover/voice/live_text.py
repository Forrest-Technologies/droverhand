"""LiveText: what a live-protocol session is started with and told, kept inside the provider's limits.

The limits are in tokens, which only the provider can count, so a count that errs high stands in
for it.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

# The provider takes 8,192 tokens of earlier conversation in at most 128 messages.
MAX_HISTORY_TOKENS = 7_000
MAX_HISTORY_MESSAGES = 128
_SENTENCE_ENDS = ".!?\n;:,"


def instructions(model: str, told: str) -> str:
    """Who the model speaks for, then when to hand work over (LiveText.Instructions).

    The first generation of the model is told to hand over in a wording of its own.
    """
    if model.casefold() == "gpt-live-1":
        hand_over, keep = "Generate <|SpawnThinking|>", "Do not generate <|SpawnThinking|>"
    else:
        hand_over, keep = "Delegate to the backend", "Do not delegate"
    return (
        f"{told.strip()}\n"
        "\n"
        "You speak for this bot. Its backend answers substantive questions and does the work.\n"
        f"{keep} for greetings, thanks, simple questions about your name or role, or requests "
        "to repeat, slow down or stop.\n"
        "Answer name and role questions using your configured identity and description.\n"
        f"{hand_over} for all other questions, requests for opinions, or requests to do or "
        "change anything.\n"
        "Each time you hand a request to the backend, first acknowledge it aloud in a few words "
        "of your own, the way\n"
        'a person does when they start on something, such as "Hmm, let me look." or "Okay, one '
        'moment."\n'
        "Fit the words to what was asked and do not use the same phrase twice in a row.\n"
        "While the backend works you stay in the conversation. The person may keep talking: "
        "answer small talk and\n"
        "quick questions yourself, and hand over anything new that needs the backend.\n"
        'The backend may send notes that begin with "Progress, not the answer:". They tell you '
        "the work goes on.\n"
        "When the wait is long, say now and then in a few natural words what is happening. "
        "Never read a note out,\n"
        "do not mention every one, and never treat one as the backend's answer.\n"
        "Speak the backend's answers in the first person. Never claim work is done before the "
        "backend says so.\n"
        "Interruption policy: stop speaking when the person interrupts."
    )


def history(turns: Sequence[tuple[str, str]]) -> list[dict[str, object]]:
    """The earlier conversation as session input: the newest messages the limit takes, oldest first.

    Each turn is ``(role, text)`` with role ``user`` or ``assistant``.
    """
    kept: list[dict[str, object]] = []
    used = 0
    for role, text in reversed(turns):
        if len(kept) >= MAX_HISTORY_MESSAGES:
            break
        used += tokens(text)
        if used > MAX_HISTORY_TOKENS:
            break
        bot = role == "assistant"
        kept.append(
            {
                "type": "message",
                "role": "assistant" if bot else "user",
                "content": [{"type": "output_text" if bot else "input_text", "text": text}],
            }
        )
    kept.reverse()
    return kept


def pieces(text: str, max_tokens: int) -> Iterator[str]:
    """The text in pieces of at most ``max_tokens``, each ending where a sentence does when one
    ends in reach."""
    rest = text.strip()
    while rest:
        length = _fits(rest, max_tokens)
        if length < len(rest):
            end = max(rest.rfind(mark, 0, length) for mark in _SENTENCE_ENDS)
            if end > length // 2:
                length = end + 1
        yield rest[:length].strip()
        rest = rest[length:].lstrip()


def tokens(text: str) -> int:
    """A count that is never under the provider's: a letter of the basic alphabet is a third of a
    token at least, and any other UTF-16 unit can be two."""
    return (sum(_thirds(character) for character in text) + 2) // 3


def _thirds(character: str) -> int:
    code = ord(character)
    if code < 0x80:
        return 1
    # .NET counts UTF-16 units: a character outside the basic plane is two of them.
    return 12 if code > 0xFFFF else 6


def _fits(text: str, max_tokens: int) -> int:
    """How many characters from the start fit in the count. A Python string never splits a pair."""
    budget = max_tokens * 3
    thirds = 0
    length = 0
    for character in text:
        thirds += _thirds(character)
        if thirds > budget:
            break
        length += 1
    return max(length, 1)
