"""Notification shaping and secret-looking notification detection.

Port of Drover.Connector/ScreenNotifications.cs and
Drover.Contracts/Connectors/NotificationSecrets.cs.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any, Final

from drover.connectors.clipboard_text import looks_secret as clipboard_looks_secret
from drover.desktop_screen.constants import MAX_NOTIFICATION_CHARACTERS, MAX_NOTIFICATIONS
from drover.desktop_screen.models import ScreenNotification
from drover.desktop_screen.sentences import (
    NOTIFICATION_HIDDEN_SENTENCE,
    NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE,
)

NOT_ON_THIS_COMPUTER_SENTENCE: Final = NOTIFICATIONS_NOT_ON_THIS_COMPUTER_SENTENCE

_CODE_WORDING: Final = re.compile(
    r"\b(code|codes|otp|passcode|pin|verification|verify|one[- ]time|2fa|authentication"
    r"|authenticate|security|login|log[- ]in|sign[- ]in|password|confirm|confirmation)\b",
    re.IGNORECASE,
)
_CODE: Final = re.compile(
    r"(?<![\d])(?:[A-Za-z]{1,3}-)?\d{4,8}(?![\d])|(?<![\d])\d{3}[- ]\d{3}(?![\d])"
)
_TOKEN_LINK: Final = re.compile(
    r"https?://\S*[?&;](access_token|token|code|otp|key|sig|signature|ticket)=\S{6,}",
    re.IGNORECASE,
)
_SIGN_IN_LINK: Final = re.compile(
    r"https?://\S*(reset|recover|verify|confirm|magic|log-?in|sign-?in|activate|invite|password)"
    r"\S*/[A-Za-z0-9_-]{20,}",
    re.IGNORECASE,
)

_IGNORED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def notification_looks_secret(title: str | None, text: str | None) -> bool:
    parts = [part for part in (title, text) if part and not part.isspace()]
    written = "\n".join(parts)
    if not written:
        return False
    return bool(
        clipboard_looks_secret(written)
        or (_CODE_WORDING.search(written) and _CODE.search(written))
        or _TOKEN_LINK.search(written)
        or _SIGN_IN_LINK.search(written)
    )


def clean_notification_text(written: str | None) -> str | None:
    if not written or written.isspace():
        return None
    cleaned: list[str] = []
    units = 0
    gap = False
    for character in written:
        if character.isspace():
            gap = bool(cleaned)
            continue
        if unicodedata.category(character) in _IGNORED_CATEGORIES:
            continue
        width = len(character.encode("utf-16-le")) // 2
        if units + (1 if gap else 0) + width > MAX_NOTIFICATION_CHARACTERS:
            return f"{''.join(cleaned)}..."
        if gap:
            cleaned.append(" ")
            units += 1
            gap = False
        cleaned.append(character)
        units += width
    return "".join(cleaned) if cleaned else None


def shape_notifications(
    showing: Iterable[ScreenNotification],
    refused: Callable[[ScreenNotification], bool],
) -> dict[str, Any]:
    allowed = sorted(
        (item for item in showing if item is not None and not refused(item)),
        key=lambda item: item.time,
        reverse=True,
    )
    sent = [_sent(item) for item in allowed[:MAX_NOTIFICATIONS]]
    return {
        "notifications": sent,
        "truncated": len(allowed) > MAX_NOTIFICATIONS,
    }


def _sent(item: ScreenNotification) -> dict[str, Any]:
    app = _shown(item.app, "An app")
    if notification_looks_secret(item.title, item.text):
        return {
            "app": app,
            "title": NOTIFICATION_HIDDEN_SENTENCE,
            "text": None,
            "time": _iso(item.time),
        }
    return {
        "app": app,
        "title": clean_notification_text(item.title),
        "text": clean_notification_text(item.text),
        "time": _iso(item.time),
    }


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _shown(sent: str, unnamed: str) -> str:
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
        if units + (1 if gap else 0) + width > 80:
            return f"{''.join(cleaned)}..."
        if gap:
            cleaned.append(" ")
            units += 1
            gap = False
        cleaned.append(character)
        units += width
    return "".join(cleaned) if cleaned else unnamed
