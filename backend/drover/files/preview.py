"""Single-use preview grants and fail-closed native previews."""

import base64
import hashlib
import html
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from html.parser import HTMLParser
from uuid import UUID

from drover.files.diagram import diagram
from drover.files.filters import strip_png_metadata
from drover.files.inspection import image_size

MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 1024 * 1024
MAX_IMAGE_PIXELS = 4_000_000
MAX_TEXT_BYTES = 16 * 1024
_TOKEN = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
_IMAGE_DATA = re.compile(r"^data:image/(?:gif|jpeg|png|webp);base64,", re.IGNORECASE)
_DROP_CONTENT = {"script", "noscript", "iframe", "object", "svg", "math", "template"}
_TAGS = {
    "html",
    "head",
    "body",
    "title",
    "main",
    "header",
    "footer",
    "section",
    "article",
    "aside",
    "nav",
    "div",
    "span",
    "p",
    "br",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "strong",
    "em",
    "b",
    "i",
    "u",
    "s",
    "small",
    "sub",
    "sup",
    "blockquote",
    "pre",
    "code",
    "ol",
    "ul",
    "li",
    "dl",
    "dt",
    "dd",
    "table",
    "caption",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "colgroup",
    "col",
    "figure",
    "figcaption",
    "img",
}
_ATTRIBUTES = {"alt", "colspan", "height", "rowspan", "span", "src", "style", "title", "width"}
_CSS = {
    "background-color",
    "border",
    "border-bottom",
    "border-collapse",
    "border-color",
    "border-left",
    "border-radius",
    "border-right",
    "border-style",
    "border-top",
    "border-width",
    "color",
    "display",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "height",
    "letter-spacing",
    "line-height",
    "list-style-type",
    "margin",
    "margin-bottom",
    "margin-left",
    "margin-right",
    "margin-top",
    "max-height",
    "max-width",
    "min-height",
    "min-width",
    "overflow",
    "padding",
    "padding-bottom",
    "padding-left",
    "padding-right",
    "padding-top",
    "text-align",
    "text-decoration",
    "text-indent",
    "text-transform",
    "vertical-align",
    "white-space",
    "width",
    "word-break",
    "word-spacing",
}
_VOID = {"br", "hr", "img", "col"}
# Integer values from the frozen NativePreviewRefusal enum on the ASP.NET wire.
_REFUSAL_WIRE = {"unsupported": 0, "tooLarge": 1, "malformed": 2, "tooComplex": 3}


@dataclass(frozen=True, slots=True)
class PreviewGrant:
    space: UUID
    user: UUID
    file: UUID
    sha256: str
    expires_at: float


class PreviewGrants:
    def __init__(self, *, lifetime_seconds: float = 60, maximum: int = 10_000) -> None:
        self._lifetime = lifetime_seconds
        self._maximum = maximum
        self._grants: dict[str, PreviewGrant] = {}

    def add(self, space: UUID, user: UUID, file: UUID, sha256: str) -> str | None:
        now = time.monotonic()
        self._grants = {key: grant for key, grant in self._grants.items() if grant.expires_at > now}
        if len(self._grants) >= self._maximum:
            return None
        token = secrets.token_hex(32)
        self._grants[_hash(token)] = PreviewGrant(space, user, file, sha256, now + self._lifetime)
        return token

    def take(self, token: str) -> PreviewGrant | None:
        if _TOKEN.fullmatch(token) is None:
            return None
        grant = self._grants.pop(_hash(token), None)
        return grant if grant is not None and grant.expires_at > time.monotonic() else None

    def revoke(self, token: str | None, space: UUID, user: UUID, file: UUID) -> None:
        if token is None or _TOKEN.fullmatch(token) is None:
            return
        key = _hash(token)
        grant = self._grants.get(key)
        if grant is not None and (grant.space, grant.user, grant.file) == (space, user, file):
            self._grants.pop(key, None)


def native_preview(content: bytes, content_type: str) -> dict[str, object | None]:
    empty: dict[str, object | None] = {
        "markdown": None,
        "refusal": None,
        "image": None,
        "pages": None,
        "diagram": None,
    }
    if content_type.startswith("image/"):
        if len(content) > MAX_IMAGE_BYTES:
            return {**empty, "refusal": "tooLarge"}
        size = image_size(content)
        if size is None or size[0] != content_type:
            return {**empty, "refusal": "malformed"}
        if size[1] * size[2] > MAX_IMAGE_PIXELS:
            return {**empty, "refusal": "tooLarge"}
        if content_type == "image/png":
            try:
                content = strip_png_metadata(content)
            except ValueError:
                return {**empty, "refusal": "malformed"}
        return {**empty, "image": base64.b64encode(content).decode("ascii")}
    if content_type.startswith("text/") or content_type in {
        "application/json",
        "application/xml",
        "application/yaml",
    }:
        if len(content) > MAX_TEXT_BYTES:
            return {**empty, "refusal": "tooLarge"}
        if b"\x00" in content:
            return {**empty, "refusal": "unsupported"}
        try:
            text = content.decode("utf-8-sig", "strict")
        except UnicodeDecodeError:
            return {**empty, "refusal": "malformed"}
        if any(
            (ord(char) < 32 or 127 <= ord(char) <= 159) and char not in "\r\n\t" for char in text
        ):
            return {**empty, "refusal": "unsupported"}
        return {**empty, **(diagram(text) or {"markdown": text})}
    if content_type == "application/pdf" and len(content) > 1024 * 1024:
        return {**empty, "refusal": "tooLarge"}
    return {**empty, "refusal": "unsupported"}


def native_preview_wire(preview: Mapping[str, object | None]) -> dict[str, object | None]:
    """Map an internal preview refusal onto the frozen integer HTTP contract."""
    refusal = preview["refusal"]
    if refusal is None:
        return dict(preview)
    if not isinstance(refusal, str) or refusal not in _REFUSAL_WIRE:
        raise ValueError("Unknown native preview refusal")
    return {**preview, "refusal": _REFUSAL_WIRE[refusal]}


# Rust candidate: tokenizing and re-serializing HTML in html.parser costs about 75 ms of CPU
# for 256 KiB and 380 to 470 ms for the 2 MiB limit (table-heavy input, one core). Benchmark
# preview latency and event-loop delay under concurrent previews. Preserve the tag, attribute
# and style allowlists, dropped-subtree depth, entity escaping and output for malformed markup.
def sanitize_html(source: str) -> str:
    parser = _Sanitizer()
    parser.feed(source)
    parser.close()
    return "".join(parser.output)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self._drop_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in _DROP_CONTENT:
            self._drop_depth += 1
            return
        if self._drop_depth or tag not in _TAGS:
            return
        kept: list[str] = []
        for name, value in attrs:
            name = name.lower()
            if name not in _ATTRIBUTES or value is None:
                continue
            if name == "src" and not _IMAGE_DATA.match(value):
                continue
            if name == "style":
                value = _clean_style(value)
                if not value:
                    continue
            kept.append(f' {name}="{html.escape(value, quote=True)}"')
        self.output.append(f"<{tag}{''.join(kept)}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Only these two may close themselves; a browser ignores the slash of any other tag.
        if tag.lower() not in {"svg", "math"}:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _DROP_CONTENT:
            self._drop_depth = max(0, self._drop_depth - 1)
            return
        if not self._drop_depth and tag in _TAGS and tag not in _VOID:
            self.output.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self._drop_depth:
            self.output.append(html.escape(data))


def _clean_style(style: str) -> str:
    lowered = style.lower()
    if any(value in lowered for value in ("url(", "expression", "@import", "\\")):
        return ""
    clean: list[str] = []
    for declaration in style.split(";"):
        name, separator, value = declaration.partition(":")
        if separator and name.strip().lower() in _CSS:
            clean.append(f"{name.strip().lower()}:{value.strip()}")
    return ";".join(clean)
