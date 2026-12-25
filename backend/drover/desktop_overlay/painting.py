"""Draws a bot's pointer and marks. The screen and the picture in the conversation use the same.

Everything here is in pixels. ``unit`` is how many pixels one design pixel takes, which is 2 on a
sharp display.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from drover.desktop_overlay.marks import ARROW, CIRCLE, LABEL
from drover.desktop_overlay.place import Box

type Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
type Point = tuple[float, float]

BLUE = (0x28, 0x58, 0xCD, 255)
WHITE = (255, 255, 255, 255)
CLEAR = (0, 0, 0, 0)
_SHADOW = (0, 0, 0, 70)
_ROOM = 6
_POINT_ACROSS = 56
_STROKE = 3.0
_EDGE = 1.5
_ARROW_LENGTH = 64
_TEXT_SIZE = 13
_MAX_FINE_PIXELS = 12_000_000
# The tip of the pointer is at 0, 0.
_POINTER: tuple[Point, ...] = (
    (0, 0),
    (0, 19),
    (4.6, 15),
    (7.6, 22),
    (11, 20.6),
    (8, 13.8),
    (14, 13.4),
)
_PILL_AT = (13.0, 20.0)

_LATIN_FONTS = {
    "darwin": (
        "/System/Library/Fonts/HelveticaNeue.ttc:10",
        "/System/Library/Fonts/Helvetica.ttc:1",
    ),
    "win32": ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"),
}
_OTHER_FONTS = {
    "darwin": ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf",),
    "win32": ("msyhbd.ttc", "msyh.ttc", "malgunbd.ttf", "meiryob.ttc", "segoeuib.ttf"),
}
_LINUX_LATIN = ("NotoSans-SemiBold.ttf", "NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf", "Ubuntu-B.ttf")
_LINUX_OTHER = ("NotoSansCJK-Bold.ttc", "NotoSansCJK-Regular.ttc", "DejaVuSans-Bold.ttf")


@dataclass(frozen=True, slots=True)
class Drawn:
    """A mark with its place: the area around something, or a point when it has no size."""

    shape: str
    area: Box
    text: str | None = None
    # The element's own area. Without it the mark is about a point.
    is_area: bool = True


@dataclass(frozen=True, slots=True)
class Pointer:
    at: Point
    text: str


@dataclass(frozen=True, slots=True)
class Sprite:
    image: Image.Image
    x: float
    y: float


def pointer_sprite(pointer: Pointer, within: Box, unit: float) -> Sprite:
    """The pointer with its label, which turns to the side that has room."""
    x, y = pointer.at
    label = _pill(pointer.text, unit, within.width - 24 * unit)
    dx, dy = _PILL_AT[0] * unit, _PILL_AT[1] * unit
    if x + dx + label.width > within.x + within.width:
        dx = max(within.x - x, -label.width - 4 * unit)
    if y + dy + label.height > within.y + within.height:
        dy = -label.height - 6 * unit
    edge = 4 * unit
    left, top = min(-edge, dx), min(-edge, dy)
    right = max(16 * unit + edge, dx + label.width)
    bottom = max(23 * unit + edge, dy + label.height)
    image = Image.new("RGBA", (math.ceil(right - left), math.ceil(bottom - top)), CLEAR)
    arrow = _pointer(unit)
    image.alpha_composite(arrow, (round(-edge - left), round(-edge - top)))
    image.alpha_composite(label, (round(dx - left), round(dy - top)))
    return Sprite(image, x + left, y + top)


def ring_sprite(at: Point, unit: float) -> Sprite:
    across = 44 * unit
    area = Box(at[0] - across / 2, at[1] - across / 2, across, across)
    return _outlined(area, unit, rounded=True)


def mark_sprites(mark: Drawn, within: Box, unit: float) -> list[Sprite]:
    """One mark: its shape, and its text beside it."""
    if mark.shape == LABEL:
        return [_beside(mark.text or "", mark.area, within, unit)]
    if mark.shape == ARROW:
        return _arrow(mark, within, unit)
    area = _around(mark, unit)
    sprites = [_outlined(area, unit, rounded=mark.shape == CIRCLE)]
    if mark.text:
        sprites.append(_beside(mark.text, area, within, unit))
    return sprites


def paint_frame(
    picture: bytes,
    seen: Box,
    pointer: Pointer | None,
    marks: Sequence[Drawn],
    *,
    side: int,
    limit: int,
) -> bytes | None:
    """The picture of a window for the conversation, with what the person sees over the window.

    ``seen`` is the part of the screen that the picture shows. The places are on that screen.
    """
    try:
        with Image.open(BytesIO(picture)) as opened:
            opened.thumbnail((side, side))
            canvas = opened.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    across, down = canvas.width / seen.width, canvas.height / seen.height
    whole = Box(0, 0, canvas.width, canvas.height)

    def there(box: Box) -> Box:
        return Box(
            (box.x - seen.x) * across,
            (box.y - seen.y) * down,
            box.width * across,
            box.height * down,
        )

    sprites = [
        sprite
        for mark in marks
        for sprite in mark_sprites(
            Drawn(mark.shape, there(mark.area), mark.text, mark.is_area), whole, 1
        )
    ]
    if pointer is not None and seen.holds(pointer.at):
        x, y = (pointer.at[0] - seen.x) * across, (pointer.at[1] - seen.y) * down
        sprites.append(pointer_sprite(Pointer((x, y), pointer.text), whole, 1))
    for sprite in sprites:
        # Unlike alpha_composite, a layer may lie partly outside the picture.
        layer = Image.new("RGBA", canvas.size, CLEAR)
        layer.paste(sprite.image, (round(sprite.x), round(sprite.y)))
        canvas = Image.alpha_composite(canvas, layer)
    flat = Image.new("RGB", canvas.size, WHITE[:3])
    flat.paste(canvas, mask=canvas.getchannel("A"))
    for quality in (70, 45):
        output = BytesIO()
        flat.save(output, "JPEG", quality=quality)
        if output.tell() <= limit:
            return output.getvalue()
    return None


def _around(mark: Drawn, unit: float) -> Box:
    area, room = mark.area, _ROOM * unit
    if not mark.is_area:
        x, y = area.middle
        half = _POINT_ACROSS * unit / 2
        return Box(x - half, y - half, half * 2, half * 2)
    wide, high = room, room
    if mark.shape == CIRCLE:
        # A round line would cross the corners of what it goes around.
        wide, high = room + area.width * 0.1, room + area.height * 0.2
    return Box(area.x - wide, area.y - high, area.width + 2 * wide, area.height + 2 * high)


def _fine(width: float, height: float) -> int:
    """How much larger to draw, so that a round edge comes out smooth."""
    return 3 if width * height * 9 <= _MAX_FINE_PIXELS else 1


def _outlined(area: Box, unit: float, *, rounded: bool) -> Sprite:
    edge = (_STROKE / 2 + _EDGE + 1) * unit
    width, height = math.ceil(area.width + 2 * edge), math.ceil(area.height + 2 * edge)
    fine = _fine(width, height)
    image = Image.new("RGBA", (width * fine, height * fine), CLEAR)
    draw = ImageDraw.Draw(image)

    def outline(stroke: float, fill: tuple[int, int, int, int]) -> None:
        inset = (edge - stroke / 2) * fine
        box = (inset, inset, width * fine - inset, height * fine - inset)
        line = max(1, round(stroke * fine))
        if rounded:
            draw.ellipse(box, outline=fill, width=line)
        else:
            draw.rounded_rectangle(box, 8 * unit * fine, outline=fill, width=line)

    outline((_STROKE + 2 * _EDGE) * unit, WHITE)
    outline(_STROKE * unit, BLUE)
    return Sprite(_smaller(image, width, height), area.x - edge, area.y - edge)


def _arrow(mark: Drawn, within: Box, unit: float) -> list[Sprite]:
    """An arrow to the nearest edge of the area, from the side that has the most room."""
    area = mark.area
    x, y = area.middle
    wide, high = (area.width / 2, area.height / 2) if mark.is_area else (0.0, 0.0)
    room = {
        (-1, 0): x - wide - within.x,
        (1, 0): within.x + within.width - x - wide,
        (0, -1): y - high - within.y,
        (0, 1): within.y + within.height - y - high,
    }
    length = _ARROW_LENGTH * unit
    # From below first, where a label under the arrow reads well, then wherever it fits.
    sides = ((0, 1), (0, -1), (1, 0), (-1, 0))
    side = next(
        (s for s in sides if room[s] >= length + 40 * unit), max(sides, key=room.__getitem__)
    )
    gap = 4 * unit
    tip = (x + side[0] * (wide + gap), y + side[1] * (high + gap))
    tail = (tip[0] + side[0] * length, tip[1] + side[1] * length)
    edge = 14 * unit
    left, top = min(tip[0], tail[0]) - edge, min(tip[1], tail[1]) - edge
    width = math.ceil(abs(tip[0] - tail[0]) + 2 * edge)
    height = math.ceil(abs(tip[1] - tail[1]) + 2 * edge)
    fine = _fine(width, height)
    image = Image.new("RGBA", (width * fine, height * fine), CLEAR)
    draw = ImageDraw.Draw(image)

    def at(point: Point) -> Point:
        return (point[0] - left) * fine, (point[1] - top) * fine

    across = (side[1], side[0])
    wings = [
        (
            tip[0] + (side[0] * 13 + across[0] * turn) * unit,
            tip[1] + (side[1] * 13 + across[1] * turn) * unit,
        )
        for turn in (-9, 9)
    ]
    for stroke, fill in (((_STROKE + 2 * _EDGE) * unit, WHITE), (_STROKE * unit, BLUE)):
        thick = max(1, round(stroke * fine))
        for start, stop in ((tail, tip), (wings[0], tip), (wings[1], tip)):
            draw.line([at(start), at(stop)], fill=fill, width=thick)
            for end in (start, stop):
                cx, cy = at(end)
                draw.ellipse(
                    (cx - thick / 2, cy - thick / 2, cx + thick / 2, cy + thick / 2), fill=fill
                )
    sprites = [Sprite(_smaller(image, width, height), left, top)]
    if mark.text:
        sprites.append(_beside(mark.text, Box(tail[0] - 1, tail[1] - 1, 2, 2), within, unit))
    return sprites


def _beside(text: str, area: Box, within: Box, unit: float) -> Sprite:
    """A label below the area, or above it near the bottom, and never beyond the edge."""
    label = _pill(text, unit, within.width)
    gap = 6 * unit
    x = area.middle[0] - label.width / 2
    y = area.y + area.height + gap
    if y + label.height > within.y + within.height:
        y = area.y - gap - label.height
    x = max(within.x, min(x, within.x + within.width - label.width))
    y = max(within.y, min(y, within.y + within.height - label.height))
    return Sprite(label, x, y)


def _smaller(image: Image.Image, width: int, height: int) -> Image.Image:
    if image.size == (width, height):
        return image
    # Colors of clear pixels must not bleed into the edge, so they are weighed by their alpha.
    small = image.convert("RGBa").resize((width, height), Image.Resampling.BOX)
    return small.convert("RGBA")


@lru_cache(maxsize=8)
def _pointer(unit: float) -> Image.Image:
    fine, edge = 4, 4 * unit
    width, height = math.ceil(16 * unit + 2 * edge), math.ceil(23 * unit + 2 * edge)
    image = Image.new("RGBA", (width * fine, height * fine), CLEAR)
    draw = ImageDraw.Draw(image)

    def outline(down: float) -> list[Point]:
        return [((x * unit + edge) * fine, ((y + down) * unit + edge) * fine) for x, y in _POINTER]

    draw.polygon(outline(1.5), fill=_SHADOW)
    closed = [*outline(0), outline(0)[0], outline(0)[1]]
    draw.line(closed, fill=WHITE, width=round(2 * _EDGE * unit * fine), joint="curve")
    draw.polygon(outline(0), fill=BLUE)
    return _smaller(image, width, height)


def _pill(text: str, unit: float, most: float) -> Image.Image:
    font = _font(text, round(_TEXT_SIZE * unit))
    side, above = 9 * unit, 5 * unit
    shown = _fitted(text, font, max(most - 2 * side, 24 * unit))
    ascent, descent = _heights(font)
    width = math.ceil(font.getlength(shown) + 2 * side)
    height = math.ceil(ascent + descent + 2 * above)
    fine = 3
    back = Image.new("RGBA", (width * fine, height * fine), CLEAR)
    ImageDraw.Draw(back).rounded_rectangle(
        (0, 0, width * fine - 1, height * fine - 1),
        8 * unit * fine,
        fill=BLUE,
        outline=WHITE,
        width=max(1, round(unit * fine)),
    )
    image = _smaller(back, width, height)
    ImageDraw.Draw(image).text((side, above), shown, font=font, fill=WHITE)
    return image


def _fitted(text: str, font: Font, most: float) -> str:
    if font.getlength(text) <= most:
        return text
    kept = text
    while kept and font.getlength(f"{kept}…") > most:
        kept = kept[:-1]
    return f"{kept.rstrip()}…"


def _heights(font: Font) -> tuple[int, int]:
    if isinstance(font, ImageFont.FreeTypeFont):
        return font.getmetrics()
    return 11, 3


@lru_cache(maxsize=32)
def _font_file(names: tuple[str, ...], size: int) -> Font | None:
    for name in names:
        file, _, index = name.partition(".ttc:")
        try:
            if index:
                return ImageFont.truetype(f"{file}.ttc", size, index=int(index))
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return None


def _font(text: str, size: int) -> Font:
    latin = _LATIN_FONTS.get(sys.platform, _LINUX_LATIN)
    other = _OTHER_FONTS.get(sys.platform, _LINUX_OTHER)
    names = latin if all(ord(c) < 0x250 or 0x2010 <= ord(c) <= 0x2026 for c in text) else other
    return _font_file(names, size) or _font_file(latin, size) or ImageFont.load_default(size)
