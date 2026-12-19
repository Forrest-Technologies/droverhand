"""Remove revealed values and recognizable provider credentials before publication.

A seatbelt, not a guarantee: a secret returned in another form (encoded, split) is not
caught. The primary control is that secrets do not enter tool arguments at all.

The shapes are the reference server's ``Redactor.TokenShapes``, matched with the same result
as its one alternation: the leftmost match wins, and at one position the earlier shape. That
alternation is not run as one pattern here. Two of its shapes make a backtracking matcher
read the rest of the text again from every place they could start, so a tool result of a few
hundred kilobytes that repeats ``eyJ`` or a key's first line held the event loop for minutes.
The reference bounds a match at two seconds; this reads the text once instead.
"""

import re
from collections.abc import Iterable, Mapping

MARK = "[redacted]"
_SHORTEST_SECRET = 8

# Provider keys, GitHub and Slack tokens and AWS access key ids. Each reads forward only: a
# place it cannot match costs no more than the run of characters it read.
_PLAIN = re.compile(
    r"sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}"
)
# A bearer header's value. The reference looks behind for the word; reading the word as part
# of the pattern lets the search skip to it, and the group is what is replaced.
_BEARER = re.compile(r"[Bb]earer ([A-Za-z0-9._~+/-]{20,}=*)")
_BEARER_WORD = len("Bearer ")
# A JSON web token, and the run of characters its first part is made of.
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")
_JWT_RUN = re.compile(r"[A-Za-z0-9_-]*")
# A PEM private key, from its first line to the first last line after it.
_PEM_FIRST = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PEM_LAST = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
# Text with none of these has no shape in it, which is nearly all text.
_HINT = re.compile(r"sk-|gh[pousr]_|github_pat_|xox[abprs]-|AKIA|eyJ|earer |-----BEGIN ")
_NOWHERE = (-1, -1)


def redact(text: str, secrets: Iterable[str | None] = ()) -> str:
    """The text without the revealed values and without anything shaped like a credential."""
    for value in sorted({s for s in secrets if s and len(s) >= _SHORTEST_SECRET}, key=len)[::-1]:
        text = text.replace(value, MARK)
    return _shapes(text) if _HINT.search(text) else text


def redact_json(value: object, secrets: Iterable[str | None] = ()) -> object:
    """The same JSON with every string in it, keys included, redacted.

    Keys are assigned, not added: two keys can redact to the same text, and the last one
    wins, as it does for most readers of JSON.
    """
    known = tuple(secrets)

    def walk(item: object) -> object:
        if isinstance(item, str):
            return redact(item, known)
        if isinstance(item, Mapping):
            return {redact(str(key), known): walk(inner) for key, inner in item.items()}
        if isinstance(item, list | tuple):
            return [walk(inner) for inner in item]
        return item

    return walk(value)


# Rust candidate: this is a single forward scan over text that can be a megabyte of tool
# output on the run's hot path. A Rust regex set (linear by construction) over the bytes
# would do all eight shapes in one pass without the bookkeeping below.
def _shapes(text: str) -> str:
    size = len(text)
    kept: list[str] = []
    copied = position = 0
    plain: tuple[int, int] | None = _NOWHERE
    bearer: tuple[int, int] | None = _NOWHERE
    key: tuple[int, int] | None = _NOWHERE
    last = _NOWHERE
    dead = 0
    while position < size:
        # The next of each shape, found again only once it is behind the place reached.
        if plain is not None and plain[0] < position:
            found = _PLAIN.search(text, position)
            plain = found.span() if found else None
        if bearer is not None and bearer[0] < position:
            # The word may lie in what was just replaced: only its value has to come after.
            found = _BEARER.search(text, max(0, position - _BEARER_WORD))
            bearer = found.span(1) if found else None
        if key is not None and key[0] < position:
            key, last = _key(text, position, last)
        # A web token is looked for only up to the nearest of those, so one that is found is
        # the leftmost match of all and is never read twice. It comes before a bearer value
        # that starts at the same place, as it does in the reference's alternation. Where one
        # cannot start, nothing later in the same run of its characters can either: ``dead``
        # skips them.
        bound = min(
            plain[0] if plain else size,
            bearer[0] + 1 if bearer else size,
            key[0] if key else size,
        )
        token = None
        at = text.find("eyJ", max(position, dead), min(size, bound + 2))
        while at >= 0:
            matched = _JWT.match(text, at)
            if matched:
                token = matched.span()
                break
            run = _JWT_RUN.match(text, at)
            dead = run.end() if run else at + 3
            at = text.find("eyJ", dead, min(size, bound + 2))
        if token is None:
            # The leftmost of the rest, and at one place the earlier shape of the reference.
            candidates = [found for found in (plain, bearer, key) if found is not None]
            if not candidates:
                break
            token = min(candidates, key=lambda found: found[0])
        start, end = token
        kept.append(text[copied:start])
        kept.append(MARK)
        copied = position = end
    kept.append(text[copied:])
    return "".join(kept)


def _key(
    text: str, position: int, last: tuple[int, int]
) -> tuple[tuple[int, int] | None, tuple[int, int]]:
    """The first private key at or after ``position``, and the last line that ended it.

    A last line already found is used again while a first line still comes before it, and
    once none is left no first line is looked for again: the text is read once for them.
    """
    first = _PEM_FIRST.search(text, position)
    if first is None:
        return None, last
    if last[0] < first.end():
        found = _PEM_LAST.search(text, first.end())
        if found is None:
            return None, last
        last = found.span()
    return (first.start(), last[1]), last
