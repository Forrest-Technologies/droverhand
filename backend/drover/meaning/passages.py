"""Cut a text into the passages that are searched and quoted one at a time."""

PASSAGE_CHARACTERS = 1500
MAX_PASSAGES = 32
# Only this much of one message or note is ever read for the index.
MAX_CHARACTERS = PASSAGE_CHARACTERS * MAX_PASSAGES
_BREAKS = ("\n\n", "\n", ". ", " ")


def passages(text: str) -> list[tuple[int, int]]:
    """The start and length of each passage, in order. A passage ends at a paragraph, a line, a
    sentence or a word when one ends in its second half. Blank passages are left out."""
    found: list[tuple[int, int]] = []
    text = text[:MAX_CHARACTERS]
    start = 0
    while start < len(text) and len(found) < MAX_PASSAGES:
        end = _end(text, start)
        if text[start:end].strip():
            found.append((start, end - start))
        start = end
    return found


def _end(text: str, start: int) -> int:
    limit = start + PASSAGE_CHARACTERS
    if limit >= len(text):
        return len(text)
    for mark in _BREAKS:
        at = text.rfind(mark, start + PASSAGE_CHARACTERS // 2, limit)
        if at >= 0:
            return at + len(mark)
    return limit
