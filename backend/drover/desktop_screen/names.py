"""Safe display text for bot and app names."""

from __future__ import annotations

import unicodedata

_IGNORED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def shown(sent: str | None, unnamed: str, limit: int = 80) -> str:
    """Control and format characters go, white space collapses, a long name ends ..."""
    if not sent or sent.isspace():
        return unnamed
    cleaned: list[str] = []
    units = 0
    gap = False
    for character in sent:
        if character.isspace():
            gap = bool(cleaned)
            continue
        if unicodedata.category(character) in _IGNORED_CATEGORIES:
            continue
        width = len(character.encode("utf-16-le")) // 2
        if units + (1 if gap else 0) + width > limit:
            return f"{''.join(cleaned)}..."
        if gap:
            cleaned.append(" ")
            units += 1
            gap = False
        cleaned.append(character)
        units += width
    return "".join(cleaned) if cleaned else unnamed


def bot_name(sent: str | None) -> str:
    from drover.desktop_screen.sentences import UNNAMED_BOT

    return shown(sent, UNNAMED_BOT)
