"""Bounded four-connected masks and pose alignment for decoded image buffers."""

import itertools
from array import array
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass

type Box = tuple[int, int, int, int]


def _check(mask: bytes, width: int, height: int) -> None:
    if (
        min(width, height) < 1
        or max(width, height) > 8192
        or width * height != len(mask)
        or len(mask) > 16_777_216
    ):
        raise ValueError("Invalid image mask")


def _neighbors(at: int, width: int, size: int) -> Iterator[int]:
    if at % width:
        yield at - 1
    if (at + 1) % width:
        yield at + 1
    if at >= width:
        yield at - width
    if at + width < size:
        yield at + width


# Rust candidate: benchmark peak memory and traversal on large noisy and uniform masks.
# Keep four-connected borders, enclosed detail and transparency for both keying modes.
# Measured on one core: 0.43 to 0.53 s of CPU at 1024x1024 and 1.7 to 1.9 s at 2048x2048.
def flood(matches: bytes, width: int, height: int) -> bytes:
    _check(matches, width, height)
    mask = bytearray(len(matches))
    queue: deque[int] = deque()

    def visit(i: int) -> None:
        if matches[i] and not mask[i]:
            mask[i] = 1
            queue.append(i)

    for x in range(width):
        visit(x)
        visit(len(mask) - width + x)
    for start in range(0, len(mask), width):
        visit(start)
        visit(start + width - 1)
    while queue:
        for i in _neighbors(queue.popleft(), width, len(mask)):
            visit(i)
    return bytes(mask)


def _cuts(profile: list[int]) -> list[int]:
    size = len(profile)
    window = max(1, size // 10)
    cuts = [0]
    for center in (size // 3, 2 * size // 3):
        candidates = range(max(1, center - window), min(size, center + window + 1))
        cuts.append(min(candidates, key=lambda at: (profile[at], abs(at - center))))
    cuts.append(size)
    return cuts


@dataclass(frozen=True, slots=True)
class Cell:
    bounds: Box
    size: int
    footing: float
    kept: bytes


def _measure(mask: bytes, width: int, x0: int, y0: int) -> Cell:
    labels = array("I", [0]) * len(mask)
    sizes = array("I", [0])
    for start, active in enumerate(mask):
        if not active or labels[start]:
            continue
        label = len(sizes)
        labels[start] = label
        sizes.append(0)
        queue = deque([start])
        while queue:
            sizes[label] += 1
            for i in _neighbors(queue.popleft(), width, len(mask)):
                if mask[i] and not labels[i]:
                    labels[i] = label
                    queue.append(i)
    largest = max(sizes)
    left, top, right, bottom = width, len(mask), 0, 0
    kept = bytearray(len(mask))
    count = 0
    for i, label in enumerate(labels):
        if label and sizes[label] * 20 >= largest:
            kept[i] = 1
            count += 1
            y, x = divmod(i, width)
            left, top = min(left, x), min(top, y)
            right, bottom = max(right, x + 1), max(bottom, y + 1)
    if not count:
        return Cell((0, 0, 0, 0), 0, 0, bytes(kept))
    total = n = 0
    for y in range(bottom - max(1, (bottom - top) * 3 // 10), bottom):
        for x in range(left, right):
            if kept[y * width + x]:
                total += x + x0
                n += 1
    return Cell((left + x0, top + y0, right + x0, bottom + y0), count, total / n + 0.5, bytes(kept))


# Rust candidate: measure scans and allocation per sparse and crowded sheet.
# Preserve row-major cell order, component bounds and lower-body alignment.
# Measured on one core: 0.18 s of CPU for a crowded 768x768 sheet and 0.72 s at 1536x1536.
def poses(filled: bytes, width: int, height: int) -> list[Cell]:
    _check(filled, width, height)
    if min(width, height) < 6:
        raise ValueError("Pose sheet too small")
    rows = _cuts([sum(map(bool, filled[i : i + width])) for i in range(0, len(filled), width)])
    cols = _cuts([sum(map(bool, filled[i::width])) for i in range(width)])
    cells = []
    for top, bottom in itertools.pairwise(rows):
        for left, right in itertools.pairwise(cols):
            mask = b"".join(
                filled[y * width + left : y * width + right] for y in range(top, bottom)
            )
            cells.append(_measure(mask, right - left, left, top))
    return cells
