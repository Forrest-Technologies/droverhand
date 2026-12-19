"""Whether text has the shape of a secret. Port of Drover.Contracts/Connectors/ClipboardText.cs.

Used wherever text could pass to or from a bot on a person's screen: a pilot plan's typed inputs,
and the watcher's corrections. A shape check, not a guarantee: it errs toward refusing.
"""

import re
from typing import Final

_MIN_PASSWORD_CHARACTERS: Final = 10
_MAX_PASSWORD_CHARACTERS: Final = 128
_MIN_KEY_CHARACTERS: Final = 32
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----")
_ISSUED_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(sk-[A-Za-z0-9_-]{16,}|sk_(live|test)_[A-Za-z0-9]{12,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{16,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|(AKIA|ASIA)[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}"
    r"|npm_[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,})"
)
_NAMED_VALUE = re.compile(
    r"\b(password|passwd|pwd|passphrase|secret|token|api[_ -]?key|apikey|access[_ -]?key"
    r"|private[_ -]?key|client[_ -]?secret|authorization|bearer)\b\"?\s*[:=]\s*\"?\S{6,}"
    r"|\bbearer\s+[A-Za-z0-9._~+/=-]{16,}",
    re.IGNORECASE,
)
_KEY_SHAPE = re.compile(r"[A-Za-z0-9+/_=-]+")


def looks_secret(text: str) -> bool:
    if not text or text.isspace():
        return False
    return bool(
        _PRIVATE_KEY.search(text)
        or _ISSUED_TOKEN.search(text)
        or _NAMED_VALUE.search(text)
        or _lone_string(text.strip())
    )


def _lone_string(text: str) -> bool:
    if (
        len(text) < _MIN_PASSWORD_CHARACTERS
        or any(character.isspace() for character in text)
        or "://" in text
    ):
        return False
    lower = any(character.islower() for character in text)
    upper = any(character.isupper() for character in text)
    digit = any(character.isdigit() for character in text)
    sign = any(not character.isalnum() for character in text)
    if len(text) <= _MAX_PASSWORD_CHARACTERS and lower and upper and digit and sign:
        return True
    return (
        len(text) >= _MIN_KEY_CHARACTERS
        and _KEY_SHAPE.fullmatch(text) is not None
        and digit
        and (lower or upper)
    )
