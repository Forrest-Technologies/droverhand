"""Read bounded user documents off the event loop without database leases."""

import asyncio
import base64
import binascii
from dataclasses import dataclass
from pathlib import Path

from drover.files.documents import isolated
from drover.files.inspection import _OFFICE_TYPES

_FORMATS = {mime: suffix[1:] for suffix, mime in _OFFICE_TYPES.items()}
_FORMATS["application/pdf"] = "pdf"
_READERS = asyncio.Semaphore(2)
_READ_SECONDS = 7
_DAMAGED = "it is damaged, or not the kind of file its name says"
_EXPANDED = "it unpacks to more than the server will read"
_MAX_IMAGES = 20
_MAX_IMAGE_EDGE = 1_568
_MAX_IMAGE_BYTES = 3_750_000
_MAX_IMAGE_BYTES_TOTAL = 10 << 20


@dataclass(frozen=True, slots=True)
class Reading:
    text: str = ""
    unit: str | None = None
    read: int = 0
    total: int = 0
    cut: bool = False
    reason: str | None = None
    pictures: tuple[tuple[bytes, int, int], ...] = ()

    def note(self, vision: bool) -> str | None:
        if self.reason:
            return f"A bot cannot read it: {self.reason}."
        if self.cut:
            return "A bot reads only its first 100,000 characters."
        if self.text:
            if self.read < self.total:
                return f"A bot reads only its first {self.read} of its {self.total} {self.unit}."
            return None
        if vision and self.unit == "pages":
            return "It has no text, so a bot sees its first pages as pictures."
        return "It has no text a bot can read."

    def for_model(self, name: str) -> str:
        label = {
            "pages": "a PDF document",
            "sheets": "an Excel workbook",
            "slides": "a PowerPoint presentation",
            None: "a Word document",
        }[self.unit]
        if self.reason:
            return f"[The person attached {name}, but {self.reason}.]"
        if self.unit:
            label += f" of {self.total} {self.unit[:-1] if self.total == 1 else self.unit}"
        if not self.text:
            if self.pictures:
                first = "It has no text, so pictures of its pages follow, from the first."
                shown = len(self.pictures)
                ending = (
                    f" Only {shown} of its {self.total} pages "
                    f"{'is' if shown == 1 else 'are'} shown."
                    if shown < self.total
                    else ""
                )
                return f"[The person attached {name}, {label}. {first}{ending}]"
            return f"[The person attached {name}, {label}, but it has no text, and no picture of its pages could be given to you.]"
        end = f"[End of {name}.]"
        if self.cut:
            end = f"[{name} continues. Only its first 100000 characters are shown.]"
        elif self.read < self.total:
            end = f"[{name} continues. Only its first {self.read} of its {self.total} {self.unit} {'is' if self.read == 1 else 'are'} shown.]"
        return f"[The person attached {name}, {label}. Its text follows.]\n{self.text}\n{end}"


def _load(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def _pictures(value: object, maximum: int) -> tuple[tuple[bytes, int, int], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError
    found: list[tuple[bytes, int, int]] = []
    total = 0
    for item in value:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("data"), str)
            or type(item.get("width")) is not int
            or type(item.get("height")) is not int
        ):
            raise TypeError
        width, height = item["width"], item["height"]
        if not 0 < width <= _MAX_IMAGE_EDGE or not 0 < height <= _MAX_IMAGE_EDGE:
            raise ValueError
        try:
            content = base64.b64decode(item["data"], validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError from error
        total += len(content)
        if (
            not content.startswith(b"\xff\xd8\xff")
            or len(content) > _MAX_IMAGE_BYTES
            or total > _MAX_IMAGE_BYTES_TOTAL
        ):
            raise ValueError
        found.append((content, width, height))
    return tuple(found)


async def extract(
    path: Path,
    media_type: str,
    max_bytes: int,
    pages: int,
    *,
    max_images: int = 0,
) -> Reading:
    kind = _FORMATS[media_type]
    limit = min(max_bytes, 64 << 20)
    image_limit = min(_MAX_IMAGES, max(0, max_images)) if kind == "pdf" else 0
    try:
        async with _READERS, asyncio.timeout(_READ_SECONDS):
            content = await asyncio.to_thread(_load, path, limit)
            if len(content) > limit:
                return Reading(reason=_EXPANDED)
            result = await isolated(content, kind, str(pages), str(image_limit))
        if result.get("error") == "password":
            return Reading(reason="it is protected by a password")
        if result.get("error") == "expanded":
            return Reading(reason=_EXPANDED)
        match result:
            case {
                "text": str(text),
                "unit": unit,
                "read": int(read),
                "total": int(total),
                "cut": bool(cut),
            } if unit in ("pages", "slides", "sheets", None) and isinstance(unit, str | None):
                return Reading(
                    text,
                    unit,
                    read,
                    total,
                    cut,
                    pictures=_pictures(result.get("pictures"), image_limit),
                )
    except (OSError, TimeoutError, TypeError, ValueError):
        pass
    return Reading(reason=_DAMAGED)
