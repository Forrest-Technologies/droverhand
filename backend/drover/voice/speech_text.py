"""SpeechText.Plain: a reply as it should be heard.

A reply is written by a model and can be long, so every step here takes time in proportion to the
reply. The patterns that can fail after reading far (a fence never closed, a ``[`` with no ``](``, an
emphasis mark with no partner) are found by scanning forward from where the last search stopped:
each part of a line is read a fixed number of times, never once for every place a match could start.
The reference does this with a regex and a timeout; these give the same text without either.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable

_FENCES = ("```", "~~~")
_FENCE_OPENS = re.compile(r"[ \t]*(```|~~~)")
_FENCE_CLOSES = {fence: re.compile(rf"[ \t]*{re.escape(fence)}[ \t]*") for fence in _FENCES}
_BARE_ADDRESS = re.compile(r"https?://[^\s)>\]]+")
_LINE_MARK = re.compile(
    r"^[ \t]*(#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+(\[[ xX]\][ \t]+)?)", re.MULTILINE
)
# Possessive, so a long run of spaces or dashes that is not a rule is given up at once.
_TABLE_RULE = re.compile(r"^[ \t]*+(?:\|[ \t]*+)?:?-{3,}+[-:| \t]*+$", re.MULTILINE)
# The emphasis marks in the order the reference tries them.
_EMPHASIS = ("***", "**", "*", "___", "__", "~~")
_EMPHASIS_CLOSES = {mark: re.compile(rf"(?<=\S){re.escape(mark)}") for mark in _EMPHASIS}
_BLANK_LINES = re.compile(r"\n{3,}")


def text_of(parts: str) -> str:
    """The words of a stored message: its text parts only, never reasoning, tool calls, tool
    results or files."""
    try:
        values = json.loads(parts or "[]")
    except ValueError:
        return ""
    return "\n\n".join(
        part["text"].strip()
        for part in values
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
        and part["text"].strip()
    )


def plain(markdown: str) -> str:
    """The marks that format a reply on a screen are taken out, a link is read by its words, a bare
    address is not read out letter by letter, and a block of code is named instead of recited."""
    text = _without_code_blocks(markdown)
    text = _by_line(text, lambda line: _links(line, picture=True))
    text = _by_line(text, lambda line: _links(line, picture=False))
    text = _BARE_ADDRESS.sub("(a link)", text)
    text = _LINE_MARK.sub("", text)
    text = _TABLE_RULE.sub("", text)
    text = text.replace("|", ",")
    text = _by_line(text, _without_emphasis)
    text = text.replace("`", "")
    return _BLANK_LINES.sub("\n\n", text).strip()


def _by_line(text: str, change: Callable[[str], str]) -> str:
    """None of these marks reaches past the end of its line."""
    return "\n".join(change(line) for line in text.split("\n"))


class _Next:
    """The first place at or after a point where a pattern matches, or -1. Asked only about points
    that move forward, it searches each stretch of the line once: what it found stays the answer
    until the point passes it, and once nothing is found nothing will be."""

    __slots__ = ("_found", "_line", "_pattern")

    def __init__(self, line: str, pattern: re.Pattern[str]) -> None:
        self._line, self._pattern = line, pattern
        self._found: int | None = None

    def at_or_after(self, start: int) -> int:
        if self._found is None or -1 < self._found < start:
            found = self._pattern.search(self._line, start)
            self._found = -1 if found is None else found.start()
        return self._found


def _without_code_blocks(text: str) -> str:
    """``^[ \\t]*(```|~~~).*?^[ \\t]*\\1[ \\t]*$`` (DOTALL, MULTILINE): from a line that opens a
    fence to the next line that is only the same fence, named instead of recited."""
    lines = text.split("\n")
    closes = {fence: -1 for fence in _FENCES}
    kept: list[str] = []
    index = 0
    while index < len(lines):
        opened = _FENCE_OPENS.match(lines[index])
        if opened is None:
            kept.append(lines[index])
            index += 1
            continue
        fence = opened.group(1)
        # The next closing line after this one; a later opening line only looks further on.
        close = closes[fence]
        if close <= index:
            close = next(
                (
                    at
                    for at in range(max(index, close) + 1, len(lines))
                    if _FENCE_CLOSES[fence].fullmatch(lines[at])
                ),
                len(lines),
            )
            closes[fence] = close
        if close == len(lines):
            kept.append(lines[index])
            index += 1
            continue
        kept.append("\n(a block of code)\n")
        index = close + 1
    return "\n".join(kept)


_CLOSE_BRACKET = re.compile(r"\]")
_CLOSE_PAREN = re.compile(r"\)")


def _links(line: str, *, picture: bool) -> str:
    """``!\\[([^\\]\\n]*)\\]\\([^)\\n]*\\)`` for a picture and ``\\[([^\\]\\n]+)\\]\\([^)\\n]*\\)``
    for a link: read by their words."""
    if "[" not in line:
        return line
    brackets, parens = _Next(line, _CLOSE_BRACKET), _Next(line, _CLOSE_PAREN)
    words: list[str] = []
    copied = start = 0
    lead = 2 if picture else 1
    while (start := line.find("![" if picture else "[", start)) != -1:
        close = brackets.at_or_after(start + lead)
        if close != -1 and (picture or close > start + lead) and line.startswith("](", close):
            end = parens.at_or_after(close + 2)
            if end != -1:
                words.append(line[copied:start])
                words.append(line[start + lead : close])
                copied = start = end + 1
                continue
        start += 1
    words.append(line[copied:])
    return "".join(words)


def _without_emphasis(line: str) -> str:
    """``(\\*\\*\\*|\\*\\*|\\*|___|__|~~)(?=\\S)(.+?)(?<=\\S)\\1``: the words without the marks."""
    if not any(mark in line for mark in ("*", "__", "~~")):
        return line
    closes = {mark: _Next(line, pattern) for mark, pattern in _EMPHASIS_CLOSES.items()}
    words: list[str] = []
    copied = at = 0
    length = len(line)
    while at < length:
        if line[at] not in "*_~":
            at += 1
            continue
        for mark in _EMPHASIS:
            inner = at + len(mark)
            if not line.startswith(mark, at) or inner >= length or line[inner].isspace():
                continue
            # At least one character between, and the closing mark right after one that is not space.
            close = closes[mark].at_or_after(inner + 1)
            if close != -1:
                words.append(line[copied:at])
                words.append(line[inner:close])
                copied = at = close + len(mark)
                break
        else:
            at += 1
    words.append(line[copied:])
    return "".join(words)
