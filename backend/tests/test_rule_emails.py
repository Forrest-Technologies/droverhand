"""The built-in email rule finds what its pattern describes, in time that grows with the text."""

from __future__ import annotations

import random
import re
import time

import pytest

from drover.rules.emails import EmailAddresses

_PATTERN = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
_TEXTS = (
    "",
    "no address here",
    "write to ana@example.com today",
    "ana@example.com,ben@example.org;",
    "a@b.co.uk.",
    "ana@example.c",
    "ana@example.com1",
    "ana@@example.com",
    "ana@ben@example.com",
    "@example.com",
    "%+-@example.com",
    ".ana.@example.com",
    "-a@example.com a-@example.com",
    "\u00e9ana@example.com",
    "ana\u00e9@example.com",
    "ana@ex\u00e9mple.com",
    "ana@example.com\u00e9",
    "\u017fam@example.com",
    "\u212a@example.\u212aom",
    "a@b.cc@d.ee",
    "ANA@EXAMPLE.COM\nben@example.org",
)


def _same(text: str) -> None:
    emails = EmailAddresses()
    assert emails.search(text) == bool(_PATTERN.search(text)), text
    assert emails.sub("[redacted]", text) == _PATTERN.sub("[redacted]", text), text


@pytest.mark.parametrize("text", _TEXTS)
def test_finds_what_the_pattern_describes(text: str) -> None:
    _same(text)


def test_agrees_with_the_pattern_on_mixed_text() -> None:
    pick = random.Random(20)  # noqa: S311 - a fixed sample of texts, not a secret.
    for _ in range(20_000):
        _same("".join(pick.choices("ab1.@-%_ \u00e9\u017f", k=pick.randrange(2, 24))))


@pytest.mark.parametrize("piece", ["a.", "a@", "a.a@", "@a.", "%", "a-@b.", "a@b.c "])
def test_a_long_text_without_an_address_does_not_hold_the_server(piece: str) -> None:
    text = piece * (1_000_000 // len(piece))
    emails = EmailAddresses()
    start = time.process_time()
    assert not emails.search(text)
    assert emails.sub("[redacted]", text) == text
    # Run as one expression, the pattern took 3.8 s on 40,000 characters of the first, and four
    # times as long for each doubling.
    assert time.process_time() - start < 5
