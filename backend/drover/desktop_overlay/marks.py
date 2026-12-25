"""What a bot may draw on a person's screen, read from a job and checked."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

MAX_MARKS: Final = 8
MAX_MARK_CHARACTERS: Final = 80
MAX_MARK_SECONDS: Final = 60
MARK_SECONDS: Final = 10

CIRCLE: Final = "circle"
BOX: Final = "box"
ARROW: Final = "arrow"
LABEL: Final = "label"
_SHAPES: Final = frozenset({CIRCLE, BOX, ARROW, LABEL})

COUNT_SENTENCE: Final = f"Give at most {MAX_MARKS} marks."
SHAPE_SENTENCE: Final = "A mark is a circle, a box, an arrow or a label."
SECONDS_SENTENCE: Final = f"Marks stay for 1 to {MAX_MARK_SECONDS} seconds."
TEXT_SENTENCE: Final = f"The text of a mark is 1 to {MAX_MARK_CHARACTERS} characters on one line, and a label needs it."
CORNER_SENTENCE: Final = (
    "Only a circle or a box takes toX and toY, together with x and y, for its other corner."
)
ASKS_FOR_A_CODE_SENTENCE: Final = "A mark cannot ask for a password or a code."

# A mark looks as if the computer itself said it. So a page that steers a bot must not get a
# person to give away what protects their accounts. The add-on and the phone app have the same
# rules, and `contracts/connectors/marks.json` holds what all three are tested with.
_ASKS_FOR_A_SECRET = re.compile(
    r"\b(?:enter|type|give|send|share|tell|provide|confirm|paste)\b"
    r"(?:.{0,30}?\b(?:passwords?|passcodes?|passphrases?|pins?|otps?|cvv|cvc"
    r"|seed\W+phrases?|recovery\W+(?:keys?|phrases?|codes?)|backup\W+codes?"
    r"|(?:verification|security|one\W*time|log\W*in|sign\W*in|access|authentication|confirmation"
    r"|2fa|sms)\W*codes?)"
    r"|(?:\W+in)?(?:\W+(?:the|your|a|this|that|my|our))?(?:\W+\w+\W*digits?)?\W+codes?)\b",
    re.IGNORECASE,
)


# For texts that lie next to each other: a word of the first list with all of one of the second.
_ASKING: Final = ("enter", "type", "give", "send", "share", "tell", "provide", "confirm", "paste")
_SECRETS: Final = (
    *((word,) for word in ("password", "passcode", "passphrase", "pin", "otp", "cvv", "cvc")),
    ("seed", "phrase"),
    ("recovery", "key"),
    ("recovery", "phrase"),
)
# A postal code is nothing secret. These before "code" say that it is one, or nothing about it.
_CODE_KINDS: Final = frozenset(
    [
        "verification",
        "security",
        "time",
        "onetime",
        "login",
        "in",
        "signin",
        "access",
        "authentication",
        "confirmation",
        "2fa",
        "sms",
        "backup",
        "recovery",
    ]
)
_JOINED_CODE = re.compile(rf"\b({'|'.join(sorted(_CODE_KINDS - {'in', 'time'}))})(codes?)\b")
_SMALL_WORDS: Final = frozenset(
    [
        "the",
        "your",
        "a",
        "this",
        "that",
        "my",
        "our",
        "in",
        "me",
        "us",
        "it",
        "here",
        "please",
        "digit",
        "digits",
    ]
)


class MarkRefusedError(Exception):
    """The marks cannot be drawn. The message is the sentence for the bot."""


@dataclass(frozen=True, slots=True)
class Mark:
    shape: str
    element: str | None = None
    x: int | None = None
    y: int | None = None
    to_x: int | None = None
    to_y: int | None = None
    text: str | None = None


def read_marks(raw: object) -> tuple[Mark, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_MARKS:
        raise MarkRefusedError(COUNT_SENTENCE)
    marks = tuple(_read(item) for item in raw)
    said = [mark.text for mark in marks if mark.text is not None]
    if any(map(_asks_for_a_secret, said)) or _ask_together(said):
        raise MarkRefusedError(ASKS_FOR_A_CODE_SENTENCE)
    return marks


def _ask_together(said: list[str]) -> bool:
    """Marks lie next to each other on the screen, so together they can say what none says alone.
    A person reads them as they lie there, so their order in the request means nothing."""
    if any(_asks_for_a_secret(" ".join(texts)) for texts in (said, said[::-1])):
        return True
    plain = (re.sub("[^a-z0-9]+", " ", _plain(item).lower()).strip() for item in said)
    texts = [_JOINED_CODE.sub(r"\1 \2", text) for text in plain if text]
    asking = [(word, used) for word in _ASKING for used in _spelled(word, texts)]
    for words in _SECRETS:
        secrets = {frozenset[int]()}
        for word in words:
            secrets = {one | other for one in secrets for other in _spelled_any(word, texts)}
        # What one text says alone has been looked at.
        if any(len(ask | secret) > 1 for _, ask in asking for secret in secrets):
            return True
    named = any(kind in text.split() for text in texts for kind in _CODE_KINDS - {"in", "time"})
    return any(
        len(ask | code) > 1
        and _is_no_other_code(texts, code)
        and (named or _asks_for_nothing_else(word, texts, ask))
        for word, ask in asking
        for code in _spelled_any("code", texts)
    )


def _is_no_other_code(texts: list[str], used: frozenset[int]) -> bool:
    if len(used) > 1:
        return True
    before = re.split(r"\bcodes?\b", texts[min(used)])[0].split()
    return not before or before[-1] in _CODE_KINDS | _SMALL_WORDS | frozenset(_ASKING)


def _asks_for_nothing_else(word: str, texts: list[str], used: frozenset[int]) -> bool:
    if len(used) > 1:
        return True
    after = re.split(rf"\b{word}\b", texts[min(used)])[-1].split()
    return all(other in _SMALL_WORDS or other.isdigit() for other in after)


def _spelled_any(word: str, texts: list[str]) -> set[frozenset[int]]:
    return {used for end in ("", "s") for used in _spelled(word + end, texts)}


def _spelled(
    word: str, texts: list[str], used: frozenset[int] = frozenset()
) -> Iterator[frozenset[int]]:
    """The texts that have this word: one text, or some that have a part of it each."""
    for index, text in enumerate(texts):
        if index in used:
            continue
        now = used | {index}
        if not used:
            if f" {word} " in f" {text} ":
                yield now
            for cut in range(1, len(word)):
                if f" {text}".endswith(f" {word[:cut]}"):
                    yield from _spelled(word[cut:], texts, now)
        elif f"{text} ".startswith(f"{word} "):
            yield now
        elif word.startswith(text):
            yield from _spelled(word[len(text) :], texts, now)


def read_seconds(raw: object) -> int:
    if raw is None:
        return MARK_SECONDS
    if type(raw) is not int or not 1 <= raw <= MAX_MARK_SECONDS:
        raise MarkRefusedError(SECONDS_SENTENCE)
    return raw


def _read(raw: object) -> Mark:
    if not isinstance(raw, Mapping) or raw.get("shape") not in _SHAPES:
        raise MarkRefusedError(SHAPE_SENTENCE)
    shape = str(raw["shape"])
    element = raw.get("element")
    if element is not None and not isinstance(element, str):
        raise MarkRefusedError(SHAPE_SENTENCE)
    x, y, to_x, to_y = (_number(raw.get(name)) for name in ("x", "y", "toX", "toY"))
    if (to_x is None) != (to_y is None) or (
        to_x is not None and (x is None or shape not in (CIRCLE, BOX))
    ):
        raise MarkRefusedError(CORNER_SENTENCE)
    return Mark(shape, element, x, y, to_x, to_y, _text(raw.get("text"), shape))


def _number(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 0 <= value < 2**31:
        raise MarkRefusedError("The points of a mark are whole numbers.")
    return value


def _text(value: object, shape: str) -> str | None:
    if value is None and shape != LABEL:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > MAX_MARK_CHARACTERS
        # Control and format characters can hide or turn around what the text says.
        or any(
            unicodedata.category(character) in _HIDDEN and character not in _JOINERS
            for character in value
        )
    ):
        raise MarkRefusedError(TEXT_SENTENCE)
    return value.strip()


def _plain(text: str) -> str:
    # Accents, full-width letters and joiners must not hide a word.
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", text)
        if unicodedata.category(character) not in _UNSEEN
    )


def _asks_for_a_secret(text: str) -> bool:
    return _ASKS_FOR_A_SECRET.search(_plain(text)) is not None


_HIDDEN: Final = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
# They are a part of some scripts and of joined emoji.
_JOINERS: Final = frozenset("\u200c\u200d")
_UNSEEN: Final = frozenset({"Cf", "Mn", "Mc", "Me"})
